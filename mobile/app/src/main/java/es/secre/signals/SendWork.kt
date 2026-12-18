package es.secre.signals

import android.util.Log
import es.secre.core.api.ApiClient
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import java.time.Clock
import kotlinx.coroutines.flow.first

/** Result of one POST /api/v1/events, reduced to what [SignalQueuePolicy.outcome] needs. */
sealed interface PostResult {
    data object Accepted : PostResult

    data class Failed(override val httpStatus: Int?, override val errorCode: String?, override val io: Boolean) : PostResult

    val httpStatus: Int? get() = if (this is Accepted) 202 else null
    val errorCode: String? get() = null
    val io: Boolean get() = false

    companion object {
        fun from(e: ApiError): PostResult = when (e) {
            ApiError.NoNetwork, ApiError.Unreachable -> Failed(null, null, io = true)
            is ApiError.Unauthorized -> Failed(401, "UNAUTHORIZED", false)
            is ApiError.ForbiddenIdentity -> Failed(403, "FORBIDDEN_IDENTITY", false)
            is ApiError.NotFound -> Failed(404, null, false)
            is ApiError.Validation -> Failed(422, e.code, false)
            is ApiError.Conflict -> Failed(409, e.code, false)
            is ApiError.RateLimited -> Failed(429, e.code, false)
            is ApiError.Busy -> Failed(503, "BUS_FULL", false)
            is ApiError.ClientError ->
                if (e.code == "NOT_PAIRED") Failed(401, "UNAUTHORIZED", false) else Failed(e.status, e.code, false)
            is ApiError.Server -> Failed(e.status, e.code, false)
        }
    }
}

fun interface SignalPoster {
    suspend fun post(signal: QueuedSignal): PostResult
}

class ApiSignalPoster(private val api: ApiClient) : SignalPoster {
    override suspend fun post(signal: QueuedSignal): PostResult = try {
        api.postEvent(signal.type, signal.ts, signal.data)
        PostResult.Accepted
    } catch (e: ApiException) {
        PostResult.from(e.error)
    }
}

/** True when a `TRANSPORT_VPN` network exists (Tailscale on); `CONNECTED` alone ignores the VPN. */
fun interface VpnCheck {
    fun isUp(): Boolean
}

/** Master switch on and paired: otherwise receivers drop signals and the worker does nothing. */
fun interface SignalGate {
    suspend fun isOpen(): Boolean
}

class SettingsSignalGate(private val settings: SignalSettings, private val paired: () -> Boolean) : SignalGate {
    override suspend fun isOpen(): Boolean = paired() && settings.enabled.first()
}

enum class SendLoopResult { DONE, RETRY }

/** The body of `SendWorker.doWork()` (prd5 section 5): `DONE` is `Result.success()`, `RETRY` is `Result.retry()`. */
class SendLoop(
    private val store: SignalStore,
    private val poster: SignalPoster,
    private val vpn: VpnCheck,
    private val gate: SignalGate,
    private val clock: Clock,
) {
    suspend fun run(): SendLoopResult {
        if (!gate.isOpen()) return SendLoopResult.DONE
        while (true) {
            store.prune(clock.instant())
            val next = store.snapshot().queue.firstOrNull() ?: return SendLoopResult.DONE
            if (!vpn.isUp()) {
                store.setLastError(SignalErrors.NO_VPN) // not a failure: no attempt counted, no backoff
                return SendLoopResult.DONE
            }
            val r = poster.post(next)
            when (SignalQueuePolicy.outcome(r.httpStatus, r.errorCode, r.io)) {
                SendOutcome.Sent -> store.recordSent(next, clock.instant())
                SendOutcome.Drop -> {
                    Log.w("SecreSend", "dropped ${next.type}: HTTP ${r.httpStatus} ${r.errorCode.orEmpty()}")
                    store.remove(next.id)
                }
                SendOutcome.Retry -> {
                    store.setLastError(SignalErrors.RETRY)
                    return SendLoopResult.RETRY
                }
                SendOutcome.Pause -> {
                    store.setLastError(SignalErrors.UNAUTHORIZED)
                    return SendLoopResult.DONE
                }
            }
        }
    }
}

enum class WorkRunState { NONE, ENQUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED, BLOCKED }

enum class KickPolicy { APPEND_OR_REPLACE, REPLACE }

/** RUNNING chains a follow-up run (a wakeup must not be lost); anything else replaces and resets the backoff. */
fun kickPolicy(state: WorkRunState): KickPolicy =
    if (state == WorkRunState.RUNNING) KickPolicy.APPEND_OR_REPLACE else KickPolicy.REPLACE

/** Seam over WorkManager's unique work `signals-send` (slice 2 implements it). */
interface WorkBackend {
    fun state(): WorkRunState
    fun enqueue(policy: KickPolicy)
}

fun interface SendKicker {
    fun kick()
}

class SendScheduler(private val backend: WorkBackend) : SendKicker {
    override fun kick() = backend.enqueue(kickPolicy(backend.state()))
}
