package es.secre.signals

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log
import com.google.android.gms.common.api.CommonStatusCodes
import com.google.android.gms.location.Geofence as PlayGeofence
import com.google.android.gms.location.GeofencingEvent
import com.google.android.gms.location.GeofencingRequest
import com.google.android.gms.location.LocationServices
import com.google.android.gms.tasks.Task
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** `GeofenceStatusCodes.GEOFENCE_NOT_AVAILABLE`: system location is off. */
private const val GEOFENCE_NOT_AVAILABLE_CODE = 1000

private suspend fun <T> Task<T>.await(): T = suspendCancellableCoroutine { cont ->
    addOnSuccessListener { cont.resume(it) }
    addOnFailureListener { cont.resumeWithException(it) }
    addOnCanceledListener { cont.cancel() }
}

/** `GeofencingClient` over the app's single PendingIntent (prd5 section 3). */
class PlayGeofenceRegistrar(private val context: Context) : GeofenceRegistrar {
    private val client by lazy { LocationServices.getGeofencingClient(context) }

    private val pendingIntent: PendingIntent
        get() = PendingIntent.getBroadcast(
            context, 3, Intent(context, GeofenceReceiver::class.java).setPackage(context.packageName),
            PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )

    @SuppressLint("MissingPermission")
    override suspend fun replaceAll(plan: GeofencePlan): GeofenceRegistration = try {
        client.removeGeofences(pendingIntent).await()
        if (plan.fences.isNotEmpty()) {
            val request = GeofencingRequest.Builder()
                .setInitialTrigger(if (plan.initialTriggerEnter) GeofencingRequest.INITIAL_TRIGGER_ENTER else 0)
                .addGeofences(plan.fences.map(::toPlay))
                .build()
            client.addGeofences(request, pendingIntent).await()
        }
        GeofenceRegistration.Ok
    } catch (e: com.google.android.gms.common.api.ApiException) {
        Log.w(TAG, "geofence registration failed: ${CommonStatusCodes.getStatusCodeString(e.statusCode)}")
        if (e.statusCode == GEOFENCE_NOT_AVAILABLE_CODE) GeofenceRegistration.NotAvailable else GeofenceRegistration.Failed
    } catch (e: SecurityException) {
        Log.w(TAG, "geofence registration without permission", e)
        GeofenceRegistration.Failed
    }

    private fun toPlay(spec: GeofenceSpec): PlayGeofence {
        var types = 0
        if (GeofenceTransition.ENTER in spec.transitions) types = types or PlayGeofence.GEOFENCE_TRANSITION_ENTER
        if (GeofenceTransition.EXIT in spec.transitions) types = types or PlayGeofence.GEOFENCE_TRANSITION_EXIT
        return PlayGeofence.Builder()
            .setRequestId(spec.requestId)
            .setCircularRegion(spec.lat, spec.lng, spec.radiusM)
            .setExpirationDuration(PlayGeofence.NEVER_EXPIRE)
            .setTransitionTypes(types)
            .setNotificationResponsiveness(spec.responsivenessMs)
            .build()
    }

    private companion object {
        const val TAG = "SecreGeofence"
    }
}

/** One event per triggering geofence: `requestId` is the Pi place id. */
class GeofenceReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val event = GeofencingEvent.fromIntent(intent) ?: return
        if (event.hasError()) {
            val code = event.errorCode
            Log.w("SecreGeofence", "geofence event error $code")
            runAsync(context) { p ->
                if (code == GEOFENCE_NOT_AVAILABLE_CODE) p.store.setLastError(SignalErrors.GEOFENCE_NOT_AVAILABLE)
            }
            return
        }
        val enter = when (event.geofenceTransition) {
            PlayGeofence.GEOFENCE_TRANSITION_ENTER -> true
            PlayGeofence.GEOFENCE_TRANSITION_EXIT -> false
            else -> return
        }
        val places = event.triggeringGeofences.orEmpty().map { it.requestId }
        runAsync(context) { p -> places.forEach { p.intake.onGeofence(it, enter) } }
    }
}
