package es.secre.signals

import java.time.Instant
import kotlinx.coroutines.CancellationException

/** One system registration that must be redone at app start, boot, app update and permission grants. */
fun interface Registration {
    fun register()
}

/** `AlarmManager.getNextAlarmClock()?.triggerTime`. */
fun interface NextAlarmSource {
    fun next(): Instant?
}

/** Like [runCatching] but never swallows coroutine cancellation. */
inline fun <T> runCatchingCancellable(block: () -> T): Result<T> = try {
    Result.success(block())
} catch (e: CancellationException) {
    throw e
} catch (e: Exception) {
    Result.failure(e)
}

/** What `MainActivity` (user app start), [es.secre.signals.SignalBootReceiver] and permission grants call (prd5 sections 2, 3, 6). */
class SignalLifecycle(
    private val registrations: List<Registration>,
    private val geofences: GeofenceManager,
    private val alarm: NextAlarmSource,
    private val intake: SignalIntake,
    private val store: SignalStore,
    private val kicker: SendKicker,
    private val vpn: VpnCheck,
) {
    /** Re-registers everything; a failing piece (missing permission, Play services) never blocks the rest. */
    suspend fun registerAll() {
        for (r in registrations) runCatchingCancellable { r.register() }
        runCatchingCancellable { geofences.sync() }
        runCatchingCancellable { intake.onAlarmRefresh(alarm.next()) }
        runCatchingCancellable { if (store.snapshot().queue.isNotEmpty()) kicker.kick() }
    }

    /** `VpnReceiver`: Tailscale came up (or changed); replay a pending queue. */
    suspend fun onVpnChanged() {
        if (vpn.isUp() && store.snapshot().queue.isNotEmpty()) kicker.kick()
    }
}
