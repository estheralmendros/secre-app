package es.secre.core.auth

import es.secre.core.api.ApiError
import es.secre.core.api.ApiOutcome
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * The single entry point that ends a pairing (prd2 section 8). REST outcomes arrive through [onOutcome]; the
 * WebSocket (slice 4) calls [unpair] directly (4403, or 4401 confirmed by a REST 401).
 *
 * - [unpairEvents]: one-shot, buffered; the shell collects it and navigates to `Unpaired(reason)`.
 * - [forbiddenIdentity]: the server's message while the last authenticated call was a 403
 *   `FORBIDDEN_IDENTITY` (a Tailscale account problem; the token is kept), `null` again after any success.
 */
class SessionGate(private val tokens: TokenStore, private val scope: CoroutineScope) {
    private val mutex = Mutex()
    private val events = Channel<UnpairReason>(Channel.BUFFERED)
    val unpairEvents: Flow<UnpairReason> = events.receiveAsFlow()

    private val forbidden = MutableStateFlow<String?>(null)
    val forbiddenIdentity: StateFlow<String?> = forbidden.asStateFlow()

    /** The WebSocket handshake was refused with 403 (wrong Tailscale identity); the server gives no message there. */
    fun markForbidden(message: String) {
        forbidden.value = message
    }

    fun clearForbidden() {
        forbidden.value = null
    }

    /** Clears the token and announces [reason]; a second call while already unpaired is a no-op. */
    suspend fun unpair(reason: UnpairReason) {
        mutex.withLock {
            if (tokens.paired.value == null) return
            tokens.clear(reason)
            forbidden.value = null
            events.send(reason)
        }
    }

    /** Non-suspending variant for callbacks (OkHttp listeners). */
    fun requestUnpair(reason: UnpairReason) {
        scope.launch { unpair(reason) }
    }

    suspend fun onOutcome(outcome: ApiOutcome) {
        when (outcome) {
            is ApiOutcome.Success -> forbidden.value = null
            is ApiOutcome.Failure -> {
                if (!outcome.authenticated) return
                when (val e = outcome.error) {
                    is ApiError.Unauthorized -> if (isCurrentToken(outcome.bearer)) unpair(UnpairReason.UNAUTHORIZED)
                    is ApiError.ForbiddenIdentity -> forbidden.value = e.message
                    else -> Unit
                }
            }
        }
    }

    /** A 401 for a token that has since been replaced (re-paired meanwhile) must not unpair the new one. */
    private fun isCurrentToken(bearer: String?): Boolean =
        bearer == null || bearer == "Bearer ${tokens.tokenBlocking()}"
}
