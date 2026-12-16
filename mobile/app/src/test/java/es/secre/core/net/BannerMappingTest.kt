package es.secre.core.net

import es.secre.core.api.ApiError
import es.secre.core.api.ApiOutcome
import es.secre.ui.components.BannerKind
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class BannerMappingTest {
    private val retry = {}
    private fun banner(conn: Conn, forbidden: String? = null, tailscale: (() -> Unit)? = {}) =
        bannerFor(conn, forbidden, tailscale, retry)

    @Test fun noBannerWhenOkOrChecking() {
        assertNull(banner(Conn.OK))
        assertNull(banner(Conn.CHECKING))
    }

    @Test fun eachStateMapsToItsKind() {
        assertEquals(BannerKind.NoNetwork, banner(Conn.NO_NETWORK)?.kind)
        assertEquals(BannerKind.TailscaleOff, banner(Conn.TAILSCALE_OFF)?.kind)
        assertEquals(BannerKind.PiUnreachable, banner(Conn.PI_UNREACHABLE)?.kind)
        assertEquals(BannerKind.PiError, banner(Conn.PI_ERROR)?.kind)
    }

    @Test fun noActionOnNoNetwork() = assertNull(banner(Conn.NO_NETWORK)?.onAction)

    @Test fun tailscaleActionOnlyWhenInstalled() {
        assertNotNull(banner(Conn.TAILSCALE_OFF, tailscale = {})?.onAction)
        assertNull(banner(Conn.TAILSCALE_OFF, tailscale = null)?.onAction)
    }

    @Test fun retryActionRuns() {
        var n = 0
        bannerFor(Conn.PI_ERROR, null, null) { n++ }!!.onAction!!.invoke()
        assertEquals(1, n)
    }

    @Test fun forbiddenIdentityWinsAndCarriesServerMessage() {
        val b = banner(Conn.OK, forbidden = "Cuenta no permitida")!!
        assertEquals(BannerKind.ForbiddenIdentity, b.kind)
        assertEquals("Cuenta no permitida", b.detail)
    }

    @Test fun blankForbiddenMessageHasNoDetail() {
        assertNull(banner(Conn.OK, forbidden = "")!!.detail)
    }

    @Test fun requestFailedOnlyForAuthenticatedTransportFailures() {
        fun f(e: ApiError, auth: Boolean = true) = ApiOutcome.Failure(e, auth, "/api/v1/x")
        assertTrue(isRequestFailure(f(ApiError.Unreachable)))
        assertTrue(isRequestFailure(f(ApiError.NoNetwork)))
        assertFalse(isRequestFailure(f(ApiError.Unreachable, auth = false)))
        assertFalse(isRequestFailure(f(ApiError.Server(500, null))))
        assertFalse(isRequestFailure(ApiOutcome.Success("/x")))
    }
}
