package es.secre.core.net

import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ConnectionDriverTest {
    private val results = ArrayDeque<HealthResult>()
    private var probes = 0
    private val foreground = MutableStateFlow(false)
    private val network = MutableStateFlow(ConnInput.Network(true, true))
    private val failures = MutableSharedFlow<Unit>(extraBufferCapacity = 4)

    private fun TestScopeDriver(scope: kotlinx.coroutines.CoroutineScope) = ConnectionDriver(
        scope,
        ConnectionMonitor(Clock.fixed(Instant.EPOCH, ZoneOffset.UTC)),
        probe = { probes++; results.removeFirstOrNull() ?: HealthResult.Ok },
        network = network,
        foreground = foreground,
        requestFailures = failures,
    )

    @Test fun noProbeInBackground() = runTest {
        val d = TestScopeDriver(backgroundScope).also { it.start() }
        runCurrent()
        assertEquals(0, probes)
        assertEquals(Conn.CHECKING, d.state.value)
    }

    @Test fun foregroundProbesAndTurnsOk() = runTest {
        val d = TestScopeDriver(backgroundScope).also { it.start() }
        foreground.value = true
        runCurrent()
        assertEquals(1, probes)
        assertEquals(Conn.OK, d.state.value)
    }

    @Test fun retriesEvery10sWhileFailingThenReportsUnreachable() = runTest {
        repeat(3) { results += HealthResult.Failed("x") }
        val d = TestScopeDriver(backgroundScope).also { it.start() }
        foreground.value = true
        runCurrent()
        assertEquals(Conn.CHECKING, d.state.value)
        advanceTimeBy(10_001)
        assertEquals(Conn.PI_UNREACHABLE, d.state.value)
        advanceTimeBy(10_000)
        assertEquals(3, probes)
        advanceTimeBy(10_000)
        assertEquals(Conn.OK, d.state.value)
        val after = probes
        advanceTimeBy(60_000)
        assertEquals(after, probes) // OK: no more probing
    }

    @Test fun backgroundStopsTheRetryLoop() = runTest {
        repeat(10) { results += HealthResult.Failed("x") }
        TestScopeDriver(backgroundScope).also { it.start() }
        foreground.value = true
        runCurrent()
        foreground.value = false
        runCurrent()
        val n = probes
        advanceTimeBy(120_000)
        assertEquals(n, probes)
    }

    @Test fun requestFailureProbesAndOneFailedProbeIsUnreachable() = runTest {
        val d = TestScopeDriver(backgroundScope).also { it.start() }
        foreground.value = true
        runCurrent()
        results += HealthResult.Failed("x")
        failures.tryEmit(Unit)
        runCurrent()
        assertEquals(Conn.PI_UNREACHABLE, d.state.value)
    }

    @Test fun retryNowProbesImmediately() = runTest {
        repeat(2) { results += HealthResult.Failed("x") }
        val d = TestScopeDriver(backgroundScope).also { it.start() }
        foreground.value = true
        runCurrent()
        val before = probes
        d.retryNow()
        runCurrent()
        assertEquals(before + 1, probes)
    }

    @Test fun networkLossShowsNoNetworkWithoutProbing() = runTest {
        val d = TestScopeDriver(backgroundScope).also { it.start() }
        foreground.value = true
        runCurrent()
        val before = probes
        network.value = ConnInput.Network(false, false)
        runCurrent()
        assertEquals(Conn.NO_NETWORK, d.state.value)
        assertEquals(before, probes)
    }
}
