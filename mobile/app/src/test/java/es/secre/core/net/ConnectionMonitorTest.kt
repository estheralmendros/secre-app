package es.secre.core.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ConnectionMonitorTest {
    private val m = ConnectionMonitor()
    private val fail = ConnInput.Health(HealthResult.Failed("x"))
    private val ok = ConnInput.Health(HealthResult.Ok)
    private val up = ConnInput.Network(hasInternetNetwork = true, hasVpn = true)

    private fun foregroundOnline() {
        m.on(up)
        m.on(ConnInput.Foreground)
    }

    @Test fun startsChecking() = assertEquals(Conn.CHECKING, m.state)

    @Test fun noInternetIsNoNetworkWithoutProbing() {
        val d = m.on(ConnInput.Network(false, false))
        assertEquals(Conn.NO_NETWORK, d.state)
        assertFalse(d.probeNow)
        assertNull(d.nextProbeInMs)
    }

    @Test fun networkWithoutVpnIsTailscaleOff() {
        val d = m.on(ConnInput.Network(true, false))
        assertEquals(Conn.TAILSCALE_OFF, d.state)
        assertFalse(d.probeNow)
    }

    @Test fun vpnComingBackProbesNowAndChecks() {
        m.on(ConnInput.Network(true, false))
        m.on(ConnInput.Foreground)
        val d = m.on(up)
        assertEquals(Conn.CHECKING, d.state)
        assertTrue(d.probeNow)
    }

    @Test fun foregroundProbesNowWhenNetworkIsUsable() {
        m.on(up)
        assertTrue(m.on(ConnInput.Foreground).probeNow)
    }

    @Test fun foregroundDoesNotProbeWithoutNetwork() {
        m.on(ConnInput.Network(false, false))
        assertFalse(m.on(ConnInput.Foreground).probeNow)
    }

    @Test fun oneSuccessIsOkAndStopsProbing() {
        foregroundOnline()
        val d = m.on(ok)
        assertEquals(Conn.OK, d.state)
        assertNull(d.nextProbeInMs)
        assertFalse(d.probeNow)
    }

    @Test fun twoConsecutiveFailuresMeanPiUnreachable() {
        foregroundOnline()
        val first = m.on(fail)
        assertEquals(Conn.CHECKING, first.state)
        assertEquals(10_000L, first.nextProbeInMs)
        val second = m.on(fail)
        assertEquals(Conn.PI_UNREACHABLE, second.state)
        assertEquals(10_000L, second.nextProbeInMs)
    }

    @Test fun singleFailureWhileOkKeepsOkUntilSecond() {
        foregroundOnline()
        m.on(ok)
        assertEquals(Conn.OK, m.on(fail).state)
        assertEquals(Conn.PI_UNREACHABLE, m.on(fail).state)
    }

    @Test fun requestFailedProbesNowAndOneFailedProbeIsEnough() {
        foregroundOnline()
        m.on(ok)
        val d = m.on(ConnInput.RequestFailed)
        assertTrue(d.probeNow)
        assertEquals(Conn.PI_UNREACHABLE, m.on(fail).state)
    }

    @Test fun requestFailedThenSuccessStaysOk() {
        foregroundOnline()
        m.on(ok)
        m.on(ConnInput.RequestFailed)
        assertEquals(Conn.OK, m.on(ok).state)
        // the flag was consumed: a later single failure does not flip the state
        assertEquals(Conn.OK, m.on(fail).state)
    }

    @Test fun requestFailedWithoutNetworkIsIgnored() {
        m.on(ConnInput.Network(true, false))
        val d = m.on(ConnInput.RequestFailed)
        assertFalse(d.probeNow)
        assertEquals(Conn.TAILSCALE_OFF, d.state)
    }

    @Test fun requestFailedInTheBackgroundNeverProbes() {
        foregroundOnline()
        m.on(ok)
        m.on(ConnInput.Background)
        val d = m.on(ConnInput.RequestFailed)
        assertFalse(d.probeNow)
        assertNull(d.nextProbeInMs)
    }

    @Test fun degradedIsPiError() {
        foregroundOnline()
        val d = m.on(ConnInput.Health(HealthResult.Degraded(db = false, scheduler = true)))
        assertEquals(Conn.PI_ERROR, d.state)
        assertEquals(10_000L, d.nextProbeInMs)
    }

    @Test fun recoversToOkAfterOneSuccess() {
        foregroundOnline()
        m.on(fail); m.on(fail)
        assertEquals(Conn.OK, m.on(ok).state)
    }

    @Test fun intervalBecomes30sAfterFiveFailures() {
        foregroundOnline()
        val delays = (1..6).map { m.on(fail).nextProbeInMs }
        assertEquals(listOf(10_000L, 10_000L, 10_000L, 10_000L, 30_000L, 30_000L), delays)
    }

    @Test fun successResetsFailureCount() {
        foregroundOnline()
        repeat(5) { m.on(fail) }
        m.on(ok)
        assertEquals(10_000L, m.on(fail).nextProbeInMs)
    }

    @Test fun networkChangeInBackgroundDoesNotProbe() {
        assertFalse(m.on(up).probeNow)
    }

    @Test fun backgroundStopsProbing() {
        foregroundOnline()
        m.on(fail); m.on(fail)
        val d = m.on(ConnInput.Background)
        assertNull(d.nextProbeInMs)
        assertFalse(d.probeNow)
        // a late probe result in background still updates the state but schedules nothing
        assertNull(m.on(fail).nextProbeInMs)
    }

    @Test fun networkChangeWhileOkProbesNow() {
        foregroundOnline()
        m.on(ok)
        val d = m.on(up)
        assertTrue(d.probeNow)
        assertEquals(Conn.OK, d.state)
    }

    @Test fun losingNetworkWhileOkIsNoNetwork() {
        foregroundOnline()
        m.on(ok)
        assertEquals(Conn.NO_NETWORK, m.on(ConnInput.Network(false, false)).state)
    }

    @Test fun tickProbesOnlyWhileForegroundAndNotOk() {
        foregroundOnline()
        m.on(fail); m.on(fail)
        assertTrue(m.on(ConnInput.Tick).probeNow)
        m.on(ok)
        assertFalse(m.on(ConnInput.Tick).probeNow)
    }

    @Test fun retryProbesNow() {
        foregroundOnline()
        m.on(fail); m.on(fail)
        assertTrue(m.on(ConnInput.Retry).probeNow)
    }
}
