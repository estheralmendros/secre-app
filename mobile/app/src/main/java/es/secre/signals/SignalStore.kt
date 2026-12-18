package es.secre.signals

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.stringPreferencesKey
import es.secre.core.api.InstantSerializer
import es.secre.core.api.SecreJson
import java.time.Duration
import java.time.Instant
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.SerializationException
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

@Serializable
data class WifiLast(val ssid: String, val handle: Long)

/** Last geofence transition enqueued for a place (replay filter, prd5 section 3). */
@Serializable
data class GeofenceLast(val enter: Boolean)

/** Everything the background pipeline persists (one JSON value, so every mutation is atomic). */
@Serializable
data class SignalState(
    val queue: List<QueuedSignal> = emptyList(),
    val lastSent: LastSentSignal? = null,
    val lastError: String? = null,
    val alarm: AlarmMemory = AlarmMemory(),
    val geofences: Map<String, GeofenceLast> = emptyMap(),
    @Serializable(with = InstantSerializer::class) val geofenceSyncedAt: Instant? = null,
    val lastWifi: WifiLast? = null,
    /** Hash of the last fence plan registered successfully (local only; lets an unchanged plan skip re-registration). */
    val geofencePlanHash: Int? = null,
)

data class Mutation<R>(val state: SignalState, val result: R)

/** prd5 `SignalStore`: [mutate] is the single atomic read-modify-write primitive (receivers and the worker share it). */
interface SignalStore {
    val state: Flow<SignalState>
    suspend fun <R> mutate(block: (SignalState) -> Mutation<R>): R
}

suspend fun SignalStore.snapshot(): SignalState = state.first()

val GEOFENCE_REPLAY_WINDOW: Duration = Duration.ofMinutes(5)

/** Wi-Fi: same SSID and same network handle as the last enqueued one is a registration replay and is dropped. */
suspend fun SignalStore.enqueueWifi(ssid: String, handle: Long, id: String, now: Instant): Boolean = mutate { st ->
    if (st.lastWifi == WifiLast(ssid, handle)) return@mutate Mutation(st, false)
    val signal = QueuedSignal(id, SignalTypes.WIFI, now, buildJsonObject { put("ssid", ssid) })
    val queue = SignalQueuePolicy.enqueue(st.queue, signal, st.lastSent, now)
    Mutation(st.copy(queue = queue, lastWifi = WifiLast(ssid, handle)), queue.any { it.id == id })
}

/** Geofence: the same transition as the last for its place within 5 min of `syncedAt` is a replay and is dropped. */
suspend fun SignalStore.enqueueGeofence(place: String, enter: Boolean, id: String, now: Instant): Boolean = mutate { st ->
    val synced = st.geofenceSyncedAt
    val replay = st.geofences[place]?.enter == enter && synced != null && now < synced + GEOFENCE_REPLAY_WINDOW
    if (replay) return@mutate Mutation(st, false)
    val type = if (enter) SignalTypes.GEOFENCE_ENTER else SignalTypes.GEOFENCE_EXIT
    val signal = QueuedSignal(id, type, now, buildJsonObject { put("place", place) })
    val queue = SignalQueuePolicy.enqueue(st.queue, signal, st.lastSent, now)
    Mutation(st.copy(queue = queue, geofences = st.geofences + (place to GeofenceLast(enter))), true)
}

/** Runs the heuristic and, when it reports a wake-up, enqueues `context.alarm_dismissed` in the same update. */
suspend fun SignalStore.alarmChanged(next: Instant?, now: Instant, heuristic: AlarmDismissHeuristic, id: String): Boolean =
    mutate { st ->
        val r = heuristic.onChange(st.alarm, now, next)
        val send = r.send ?: return@mutate Mutation(st.copy(alarm = r.memory), false)
        val signal = QueuedSignal(id, SignalTypes.ALARM_DISMISSED, now, buildJsonObject { put("alarm_at", send.toString()) })
        Mutation(st.copy(alarm = r.memory, queue = SignalQueuePolicy.enqueue(st.queue, signal, st.lastSent, now)), true)
    }

suspend fun SignalStore.alarmRefresh(next: Instant?, now: Instant, heuristic: AlarmDismissHeuristic) {
    mutate { st -> Mutation(st.copy(alarm = heuristic.onRefresh(st.alarm, now, next)), Unit) }
}

suspend fun SignalStore.recordSent(signal: QueuedSignal, now: Instant) {
    mutate { st ->
        Mutation(
            st.copy(
                queue = st.queue.filter { it.id != signal.id },
                lastSent = LastSentSignal(signal.type, signal.key, now),
                lastError = null,
            ),
            Unit,
        )
    }
}

suspend fun SignalStore.remove(id: String) {
    mutate { st -> Mutation(st.copy(queue = st.queue.filter { it.id != id }), Unit) }
}

suspend fun SignalStore.prune(now: Instant) {
    mutate { st -> Mutation(st.copy(queue = SignalQueuePolicy.prune(st.queue, now)), Unit) }
}

suspend fun SignalStore.setLastError(error: String?) {
    mutate { st -> Mutation(st.copy(lastError = error), Unit) }
}

suspend fun SignalStore.clearGeofence(place: String) {
    mutate { st -> Mutation(st.copy(geofences = st.geofences - place), Unit) }
}

suspend fun SignalStore.recordGeofenceSync(now: Instant) {
    mutate { st -> Mutation(st.copy(geofenceSyncedAt = now, geofencePlanHash = null), Unit) }
}

/** Process-local implementation: test fake and default. */
class InMemorySignalStore(initial: SignalState = SignalState()) : SignalStore {
    private val flow = MutableStateFlow(initial)
    private val mutex = Mutex()
    override val state: Flow<SignalState> = flow

    override suspend fun <R> mutate(block: (SignalState) -> Mutation<R>): R = mutex.withLock {
        val m = block(flow.value)
        flow.value = m.state
        m.result
    }
}

/** Preferences DataStore holding [SignalState] as one JSON value; mutations run inside `updateData`. */
class DataStoreSignalStore(private val store: DataStore<Preferences>) : SignalStore {
    override val state: Flow<SignalState> = store.data.map { decode(it[KEY]) }

    override suspend fun <R> mutate(block: (SignalState) -> Mutation<R>): R {
        var result: R? = null
        store.updateData { prefs ->
            val m = block(decode(prefs[KEY]))
            result = m.result
            prefs.toMutablePreferences().also { it[KEY] = SecreJson.encodeToString(SignalState.serializer(), m.state) }
        }
        @Suppress("UNCHECKED_CAST")
        return result as R
    }

    // A damaged value reads as an empty state rather than crashing a receiver.
    private fun decode(raw: String?): SignalState =
        if (raw == null) SignalState() else try {
            SecreJson.decodeFromString(SignalState.serializer(), raw)
        } catch (_: SerializationException) {
            SignalState()
        } catch (_: IllegalArgumentException) {
            SignalState()
        } catch (_: java.time.DateTimeException) {
            SignalState()
        }

    private companion object {
        val KEY = stringPreferencesKey("signal_state")
    }
}
