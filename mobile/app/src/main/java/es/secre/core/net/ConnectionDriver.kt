package es.secre.core.net

import es.secre.core.api.ApiError
import es.secre.core.api.ApiOutcome
import es.secre.ui.components.BannerKind
import es.secre.ui.components.BannerUi
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** An authenticated API call that failed at the transport level means the Pi may be gone (prd2 section 9). */
fun isRequestFailure(outcome: ApiOutcome): Boolean =
    outcome is ApiOutcome.Failure && outcome.authenticated &&
        (outcome.error is ApiError.Unreachable || outcome.error is ApiError.NoNetwork)

/** Conn -> banner. The Tailscale-account banner (403 FORBIDDEN_IDENTITY, token kept) wins over everything. */
fun bannerFor(conn: Conn, forbiddenIdentity: String?, openTailscale: (() -> Unit)?, retry: () -> Unit): BannerUi? {
    if (forbiddenIdentity != null) return BannerUi(BannerKind.ForbiddenIdentity, null, forbiddenIdentity.ifBlank { null })
    return when (conn) {
        Conn.OK, Conn.CHECKING -> null
        Conn.NO_NETWORK -> BannerUi(BannerKind.NoNetwork)
        Conn.TAILSCALE_OFF -> BannerUi(BannerKind.TailscaleOff, openTailscale)
        Conn.PI_UNREACHABLE -> BannerUi(BannerKind.PiUnreachable, retry)
        Conn.PI_ERROR -> BannerUi(BannerKind.PiError, retry)
    }
}

/**
 * Executes the [ConnectionMonitor]'s decisions: serialises every input through one channel, runs the probe,
 * schedules the next one. Probing only happens in the foreground (the monitor returns no schedule otherwise).
 */
class ConnectionDriver(
    private val scope: CoroutineScope,
    private val monitor: ConnectionMonitor,
    private val probe: suspend () -> HealthResult,
    private val network: Flow<ConnInput.Network>,
    private val foreground: Flow<Boolean>,
    private val requestFailures: Flow<Unit>,
) {
    private val inputs = Channel<ConnInput>(Channel.UNLIMITED)
    private val _state = MutableStateFlow(monitor.state)
    val state: StateFlow<Conn> = _state.asStateFlow()

    fun start() {
        scope.launch { foreground.collect { inputs.trySend(if (it) ConnInput.Foreground else ConnInput.Background) } }
        scope.launch { network.collect { inputs.trySend(it) } }
        scope.launch { requestFailures.collect { inputs.trySend(ConnInput.RequestFailed) } }
        scope.launch { process() }
    }

    /** The WebSocket upgrade was answered with an error status (not 403): same signal as a failed API call. */
    fun reportRequestFailed() {
        inputs.trySend(ConnInput.RequestFailed)
    }

    /** "Reintentar": probe now. */
    fun retryNow() {
        inputs.trySend(ConnInput.Retry)
    }

    private suspend fun process() {
        var timer: Job? = null
        var probing: Job? = null
        for (input in inputs) {
            val d = monitor.on(input)
            _state.value = d.state
            timer?.cancel()
            timer = null
            if (input is ConnInput.Health) probing = null
            if (input == ConnInput.Background) {
                probing?.cancel()
                probing = null
            }
            if (d.probeNow && probing?.isActive != true) {
                probing = scope.launch { inputs.trySend(ConnInput.Health(probe())) }
            } else if (d.nextProbeInMs != null && probing?.isActive != true) {
                val wait = d.nextProbeInMs
                timer = scope.launch {
                    delay(wait)
                    inputs.trySend(ConnInput.Tick)
                }
            }
        }
    }
}
