package es.secre.core.auth

import java.time.Instant
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.StateFlow

/** Everything the app remembers about its pairing; [token] is only ever persisted encrypted. */
data class Pairing(
    val serverUrl: String,
    val token: String,
    val deviceId: Long,
    val deviceName: String,
    val pairedAt: Instant,
) {
    // The token must never reach logs.
    override fun toString(): String = "Pairing(serverUrl=$serverUrl, deviceId=$deviceId, deviceName=$deviceName)"
}

enum class UnpairReason { REVOKED, UNAUTHORIZED, USER }

interface TokenStore {
    /** `null` = not paired. */
    val paired: StateFlow<Pairing?>
    suspend fun save(p: Pairing)
    suspend fun clear(reason: UnpairReason)

    /** For the OkHttp interceptor and the WebSocket handshake: an in-memory copy, never blocks on I/O. */
    fun tokenBlocking(): String?
}

/** The server URL typed on the last pairing attempt; survives [TokenStore.clear]. */
interface ServerUrlMemory {
    val lastServerUrl: Flow<String?>
    suspend fun rememberServerUrl(url: String)
}
