package es.secre.signals

import java.time.Instant
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/*
 * Seams between Ajustes (prd4) and the background signal pipeline (prd5). The pipeline implements them
 * (`RegisteringGeofenceManager`, `StoreSignalQueue`); the no-op versions stay as defaults and test fakes.
 */

/** Local geofences (phone only, never sent to the Pi). */
interface GeofenceStore {
    val geofences: Flow<List<Geofence>>

    /** Inserts or replaces by place; [replacing] is the place being edited (its old entry is dropped). */
    suspend fun save(geofence: Geofence, replacing: String? = null)

    suspend fun delete(place: String)
}

/** prd5 section 3: re-registers every local geofence with Play services (`requestId = place`). */
interface GeofenceManager {
    suspend fun sync()
}

object NoopGeofenceManager : GeofenceManager {
    override suspend fun sync() = Unit
}

/** Why the send worker is not sending. */
enum class SignalPause { NOT_PAIRED, WAITING_FOR_PI }

/** `LastSent` of prd5 section 5 (`key` = ssid for Wi-Fi, place for geofences). */
@kotlinx.serialization.Serializable
data class LastSentSignal(
    val type: String,
    val key: String?,
    @kotlinx.serialization.Serializable(with = es.secre.core.api.InstantSerializer::class) val at: Instant,
)

data class SignalQueueStatus(
    val pending: Int = 0,
    val oldest: Instant? = null,
    val lastSent: LastSentSignal? = null,
    val pause: SignalPause? = null,
    /** `SignalState.lastError` code (see [SignalErrors]); Ajustes maps the actionable ones to a Spanish line. */
    val error: String? = null,
)

/** prd5 `SignalStore` (read side) and `SendScheduler.kick()` as seen by Ajustes. */
interface SignalQueue {
    val status: Flow<SignalQueueStatus>

    /** "Enviar ahora": enqueues the send worker expedited. */
    fun sendNow()

    /** Pairing or the master switch came back on: forget a 401 pause and replay the queue. */
    suspend fun onSessionRestored() {}
}

object EmptySignalQueue : SignalQueue {
    override val status: Flow<SignalQueueStatus> = MutableStateFlow(SignalQueueStatus())
    override fun sendNow() = Unit
}

/** The master switch "Enviar señales de contexto" (default on): off drops every background signal (prd5 section 1). */
interface SignalSettings {
    val enabled: Flow<Boolean>

    suspend fun setEnabled(enabled: Boolean)
}

/** Process-local implementations: defaults of [es.secre.AppGraph] and test fakes. */
class InMemoryGeofenceStore(initial: List<Geofence> = emptyList()) : GeofenceStore {
    private val state = MutableStateFlow(initial)
    val current: StateFlow<List<Geofence>> = state.asStateFlow()
    override val geofences: Flow<List<Geofence>> = state

    override suspend fun save(geofence: Geofence, replacing: String?) {
        state.update { list -> list.filter { it.place != geofence.place && it.place != replacing } + geofence }
    }

    override suspend fun delete(place: String) {
        state.update { list -> list.filter { it.place != place } }
    }
}

class InMemorySignalSettings(initial: Boolean = true) : SignalSettings {
    private val state = MutableStateFlow(initial)
    override val enabled: Flow<Boolean> = state
    override suspend fun setEnabled(enabled: Boolean) {
        state.value = enabled
    }
}
