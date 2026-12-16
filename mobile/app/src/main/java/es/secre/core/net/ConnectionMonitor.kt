package es.secre.core.net

import java.time.Clock
import java.time.Instant

/**
 * Pure state machine behind the connection banner (prd2 section 9). Not thread-safe: the driver feeds it from
 * one coroutine. It never probes by itself; each [on] returns a [Decision] the driver executes.
 */
class ConnectionMonitor(private val clock: Clock) {
    var state: Conn = Conn.CHECKING
        private set

    /** When [state] last changed (injected clock). */
    var since: Instant = clock.instant()
        private set

    private var internet = true
    private var vpn = true
    private var foreground = false
    private var failures = 0
    private var requestFailed = false

    private val networkUsable get() = internet && vpn

    fun on(input: ConnInput): Decision {
        when (input) {
            is ConnInput.Network -> {
                onNetwork(input)
                // A usable network (new or changed) warrants a fresh probe, but never in the background.
                return if (networkUsable && foreground) probe() else decision()
            }
            ConnInput.Foreground -> {
                foreground = true
                return probeNowIfUsable()
            }
            ConnInput.Background -> foreground = false
            ConnInput.Tick, ConnInput.Retry -> {
                if (input == ConnInput.Retry) foreground = true
                return if (shouldProbeOnTick(input)) probe() else decision()
            }
            ConnInput.RequestFailed -> {
                if (!networkUsable) return decision()
                requestFailed = true
                return if (state == Conn.OK || state == Conn.CHECKING) probe() else decision()
            }
            is ConnInput.Health -> onHealth(input.result)
        }
        return decision()
    }

    private fun shouldProbeOnTick(input: ConnInput): Boolean =
        networkUsable && foreground && (input == ConnInput.Retry || state != Conn.OK || failures > 0)

    private fun onNetwork(n: ConnInput.Network) {
        internet = n.hasInternetNetwork
        vpn = n.hasVpn
        when {
            !internet -> set(Conn.NO_NETWORK)
            !vpn -> set(Conn.TAILSCALE_OFF)
            state == Conn.NO_NETWORK || state == Conn.TAILSCALE_OFF -> {
                failures = 0
                set(Conn.CHECKING)
            }
        }
    }

    private fun onHealth(result: HealthResult) {
        when (result) {
            HealthResult.Ok -> {
                failures = 0
                requestFailed = false
                set(Conn.OK)
            }
            is HealthResult.Degraded -> {
                failures++
                requestFailed = false
                set(Conn.PI_ERROR)
            }
            is HealthResult.Failed -> {
                failures++
                if (failures >= 2 || requestFailed) set(Conn.PI_UNREACHABLE)
                requestFailed = false
            }
        }
    }

    private fun probeNowIfUsable(): Decision = if (networkUsable) probe() else decision()

    private fun probe() = Decision(state, probeNow = true, nextProbeInMs = null)

    private fun decision(): Decision {
        val probeNow = false
        return Decision(state, probeNow, nextProbe())
    }

    private fun nextProbe(): Long? {
        if (!foreground || !networkUsable) return null
        val unhealthy = state == Conn.PI_UNREACHABLE || state == Conn.PI_ERROR || failures > 0
        if (!unhealthy) return null
        return if (failures >= FAILURES_BEFORE_SLOW) SLOW_INTERVAL_MS else INTERVAL_MS
    }

    private fun set(next: Conn) {
        if (next != state) {
            state = next
            since = clock.instant()
        }
    }

    companion object {
        const val INTERVAL_MS = 10_000L
        const val SLOW_INTERVAL_MS = 30_000L
        const val FAILURES_BEFORE_SLOW = 5
    }
}
