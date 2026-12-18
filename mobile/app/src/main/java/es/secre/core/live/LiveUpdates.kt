package es.secre.core.live

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.auth.SessionGate
import es.secre.core.auth.TokenStore
import es.secre.core.auth.UnpairReason
import java.time.Clock
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener

/**
 * The `/ws` connection (prd2 section 10): only while [start]'s `active` flow is true (foreground and paired).
 * Auth is the first message; `changed` goes to [refresh]; close codes and handshake failures decide between
 * backoff, unpairing and the Tailscale-account banner.
 *
 * @param confirmUnauthorized one authenticated REST call (`GET /api/v1/context`); used to double-check a 4401.
 * @param onRequestFailed tells the `ConnectionMonitor` the Pi answered the upgrade with a non-403 error status.
 * @param sleeper waits [ms] between attempts; the default is interrupted by [kick]. Tests replace it.
 */
class LiveUpdates(
    private val scope: CoroutineScope,
    http: OkHttpClient,
    private val tokens: TokenStore,
    private val baseUrl: () -> HttpUrl?,
    private val session: SessionGate,
    private val refresh: RefreshSink,
    private val confirmUnauthorized: suspend () -> Unit,
    private val onRequestFailed: () -> Unit = {},
    private val clock: Clock = Clock.systemUTC(),
    private val backoff: Backoff = Backoff(),
    private val authTimeoutMs: Long = AUTH_TIMEOUT_MS,
    sleeper: (suspend (Long) -> Unit)? = null,
) {
    private val wsHttp = http.newBuilder()
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(PING_INTERVAL_S, TimeUnit.SECONDS)
        .build()
    private val kicks = Channel<Unit>(Channel.CONFLATED)
    private val sleep: suspend (Long) -> Unit = sleeper ?: { ms -> withTimeoutOrNull(ms) { kicks.receive() } }
    private var job: Job? = null

    /** How the last connection ended. */
    private sealed interface Ended {
        data object NotPaired : Ended
        data class Closed(val code: Int, val connectedMs: Long, val token: String) : Ended {
            // The token must never reach logs.
            override fun toString(): String = "Closed(code=$code, connectedMs=$connectedMs)"
        }
        data class Handshake(val status: Int) : Ended
        data object Failure : Ended
    }

    fun start(active: Flow<Boolean>) {
        job?.cancel()
        job = scope.launch {
            active.distinctUntilChanged().collectLatest { if (it) runLoop() }
        }
    }

    /** The `ConnectionMonitor` went back to OK: retry now instead of waiting out the backoff. */
    fun kick() {
        kicks.trySend(Unit)
    }

    private suspend fun runLoop() {
        var attempt = 0
        while (true) {
            val wait: Long = when (val ended = connectOnce()) {
                Ended.NotPaired -> return
                is Ended.Closed -> {
                    if (ended.connectedMs >= Backoff.RESET_AFTER_MS) attempt = 0
                    when (ended.code) {
                        CLOSE_TOO_MANY -> Backoff.TOO_MANY_SOCKETS_MS
                        CLOSE_UNAUTHORIZED -> {
                            if (unauthorizedConfirmed()) return
                            backoff.delayMs(attempt++)
                        }
                        CLOSE_REVOKED ->
                            // After a re-pairing the old socket is closed because its device was revoked: not us.
                            if (tokens.tokenBlocking() != ended.token) {
                                0L
                            } else {
                                session.unpair(UnpairReason.REVOKED)
                                return
                            }
                        CLOSE_POLICY -> forbidden()
                        else -> backoff.delayMs(attempt++)
                    }
                }
                is Ended.Handshake -> if (ended.status == 403) {
                    forbidden()
                } else {
                    onRequestFailed()
                    backoff.delayMs(attempt++)
                }
                Ended.Failure -> backoff.delayMs(attempt++)
            }
            if (wait > 0) sleep(wait)
        }
    }

    private fun forbidden(): Long {
        session.markForbidden("")
        return Backoff.FORBIDDEN_RETRY_MS
    }

    /** 4401 also means "auth timed out": only a REST 401 proves the token is dead. */
    private suspend fun unauthorizedConfirmed(): Boolean {
        try {
            confirmUnauthorized()
        } catch (e: ApiException) {
            if (e.error is ApiError.Unauthorized) {
                session.unpair(UnpairReason.UNAUTHORIZED)
                return true
            }
        }
        return false
    }

    private suspend fun connectOnce(): Ended {
        val token = tokens.tokenBlocking() ?: return Ended.NotPaired
        val base = baseUrl() ?: return Ended.NotPaired
        val request = Request.Builder().url(base.newBuilder().encodedPath("/ws").query(null).build()).build()
        val done = CompletableDeferred<Ended>()
        val authed = AtomicBoolean(false)
        val connectedAt = AtomicLong(0)
        fun connectedFor() = connectedAt.get().let { if (it == 0L) 0L else clock.millis() - it }

        val listener = object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                webSocket.send(buildJsonObject { put("type", "auth"); put("token", token) }.toString())
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                when (val m = WsMessage.parse(text)) {
                    WsMessage.AuthOk -> if (authed.compareAndSet(false, true)) {
                        connectedAt.set(clock.millis())
                        kicks.tryReceive()
                        session.clearForbidden()
                        refresh.refreshAll()
                    }
                    WsMessage.Notification -> refresh.invalidate(setOf(Topic.RUNS))
                    is WsMessage.Changed -> refresh.invalidate(m.topics)
                    WsMessage.Ignored -> Unit
                }
            }

            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(if (code == 1005) 1000 else code, null)
                done.complete(Ended.Closed(code, connectedFor(), token))
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                done.complete(Ended.Closed(code, connectedFor(), token))
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                val status = response?.code
                response?.close()
                done.complete(if (status != null) Ended.Handshake(status) else Ended.Failure)
            }
        }

        return coroutineScope {
            val ws = wsHttp.newWebSocket(request, listener)
            val timer = launch {
                delay(authTimeoutMs)
                if (!authed.get()) {
                    ws.cancel()
                    done.complete(Ended.Failure)
                }
            }
            try {
                done.await()
            } catch (e: CancellationException) {
                ws.close(1000, null)
                throw e
            } finally {
                timer.cancel()
            }
        }
    }

    companion object {
        const val AUTH_TIMEOUT_MS = 5_000L
        const val PING_INTERVAL_S = 30L
        const val CLOSE_TOO_MANY = 1013
        const val CLOSE_POLICY = 1008
        const val CLOSE_UNAUTHORIZED = 4401
        const val CLOSE_REVOKED = 4403
    }
}
