package es.secre.signals

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.app.AlarmManager
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.OutOfQuotaPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.time.Instant
import java.util.concurrent.TimeUnit

private const val SEND_WORK = "signals-send"
private const val GEOFENCE_REFRESH_WORK = "geofence-refresh"

/** The unique work `signals-send` (prd5 section 5): CONNECTED, expedited with a non-expedited fallback, backoff from 30 s. */
class WorkManagerBackend(private val context: Context) : WorkBackend {
    private val work get() = WorkManager.getInstance(context)

    override fun state(): WorkRunState {
        val states = work.getWorkInfosForUniqueWork(SEND_WORK).get().map { it.state }
        return when {
            WorkInfo.State.RUNNING in states -> WorkRunState.RUNNING
            WorkInfo.State.ENQUEUED in states -> WorkRunState.ENQUEUED
            WorkInfo.State.BLOCKED in states -> WorkRunState.BLOCKED
            WorkInfo.State.FAILED in states -> WorkRunState.FAILED
            WorkInfo.State.CANCELLED in states -> WorkRunState.CANCELLED
            WorkInfo.State.SUCCEEDED in states -> WorkRunState.SUCCEEDED
            else -> WorkRunState.NONE
        }
    }

    override fun enqueue(policy: KickPolicy) {
        val request = OneTimeWorkRequestBuilder<SendWorker>()
            .setConstraints(Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
            .setExpedited(OutOfQuotaPolicy.RUN_AS_NON_EXPEDITED_WORK_REQUEST)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        val existing = when (policy) {
            KickPolicy.APPEND_OR_REPLACE -> ExistingWorkPolicy.APPEND_OR_REPLACE
            KickPolicy.REPLACE -> ExistingWorkPolicy.REPLACE
        }
        work.enqueueUniqueWork(SEND_WORK, existing, request)
    }
}

/** Thin shell over [SendLoop]; all decisions live in the pure classes. */
class SendWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val pipeline = applicationContext.signalPipeline ?: return Result.success()
        return when (pipeline.sendLoop.run()) {
            SendLoopResult.DONE -> Result.success()
            SendLoopResult.RETRY -> Result.retry()
        }
    }
}

/** Daily: Play services drops fences when location is turned off or app data is cleared. */
class GeofenceRefreshWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        applicationContext.signalPipeline?.geofences?.sync()
        return Result.success()
    }
}

class GeofenceRefreshScheduler(private val context: Context) : Registration {
    override fun register() {
        val request = PeriodicWorkRequestBuilder<GeofenceRefreshWorker>(24, TimeUnit.HOURS).build()
        WorkManager.getInstance(context).enqueueUniquePeriodicWork(GEOFENCE_REFRESH_WORK, ExistingPeriodicWorkPolicy.KEEP, request)
    }
}

class AndroidNextAlarm(context: Context) : NextAlarmSource {
    private val alarms = context.getSystemService(AlarmManager::class.java)

    override fun next(): Instant? = alarms.nextAlarmClock?.let { Instant.ofEpochMilli(it.triggerTime) }
}

/** `ACTION_NEXT_ALARM_CLOCK_CHANGED`: feeds the wake-up heuristic. */
class AlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != AlarmManager.ACTION_NEXT_ALARM_CLOCK_CHANGED) return
        runAsync(context) { p -> p.intake.onAlarmChanged(p.nextAlarm.next()) }
    }
}

/** `BOOT_COMPLETED` / `MY_PACKAGE_REPLACED`: registrations do not survive a reboot or an update. */
class SignalBootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Intent.ACTION_BOOT_COMPLETED, Intent.ACTION_MY_PACKAGE_REPLACED -> runAsync(context) { p -> p.lifecycle.registerAll() }
        }
    }
}
