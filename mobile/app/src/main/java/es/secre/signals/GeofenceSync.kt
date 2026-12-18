package es.secre.signals

import java.time.Clock
import kotlinx.coroutines.flow.first

enum class GeofenceTransition { ENTER, EXIT }

/** One Play services fence as plain data (the registrar maps it to `com.google.android.gms.location.Geofence`). */
data class GeofenceSpec(
    val requestId: String,
    val lat: Double,
    val lng: Double,
    val radiusM: Float,
    val transitions: Set<GeofenceTransition>,
    val responsivenessMs: Int,
    val neverExpires: Boolean = true,
)

data class GeofencePlan(val fences: List<GeofenceSpec>, val initialTriggerEnter: Boolean = true)

object GeofenceRequests {
    const val RESPONSIVENESS_MS = 120_000

    fun build(geofences: List<Geofence>): GeofencePlan = GeofencePlan(
        geofences.map {
            GeofenceSpec(
                requestId = it.place,
                lat = it.lat,
                lng = it.lng,
                radiusM = it.radiusM.toFloat(),
                transitions = setOf(GeofenceTransition.ENTER, GeofenceTransition.EXIT),
                responsivenessMs = RESPONSIVENESS_MS,
            )
        },
    )
}

enum class GeofenceRegistration { Ok, NotAvailable, Failed }

/** Seam over `GeofencingClient`: removes all fences of the app's PendingIntent, then adds the plan (slice 2). */
interface GeofenceRegistrar {
    suspend fun replaceAll(plan: GeofencePlan): GeofenceRegistration
}

class RegisteringGeofenceManager(
    private val fences: GeofenceStore,
    private val signals: SignalStore,
    private val registrar: GeofenceRegistrar,
    private val hasPermission: () -> Boolean,
    private val clock: Clock,
) : GeofenceManager {
    override suspend fun sync() {
        if (!hasPermission()) return
        // Recorded before registering: INITIAL_TRIGGER_ENTER replays arrive right after.
        signals.recordGeofenceSync(clock.instant())
        when (registrar.replaceAll(GeofenceRequests.build(fences.geofences.first()))) {
            GeofenceRegistration.Ok ->
                signals.mutate { st ->
                    val keep = st.lastError != SignalErrors.GEOFENCE_NOT_AVAILABLE
                    Mutation(if (keep) st else st.copy(lastError = null), Unit)
                }
            GeofenceRegistration.NotAvailable -> signals.setLastError(SignalErrors.GEOFENCE_NOT_AVAILABLE)
            GeofenceRegistration.Failed -> Unit
        }
    }
}

/** A new, edited, renamed or deleted fence forgets its last transition, so its first enter is always sent. */
class ClearingGeofenceStore(private val inner: GeofenceStore, private val signals: SignalStore) : GeofenceStore {
    override val geofences = inner.geofences

    override suspend fun save(geofence: Geofence, replacing: String?) {
        inner.save(geofence, replacing)
        signals.clearGeofence(geofence.place)
        replacing?.let { signals.clearGeofence(it) }
    }

    override suspend fun delete(place: String) {
        inner.delete(place)
        signals.clearGeofence(place)
    }
}
