package es.secre.ui.inbox

import es.secre.core.api.ListChangeResult
import es.secre.core.api.ListMatch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class QuickActionsTest {
    private fun kinds(m: QuickModel) = m.rows.map { it.kind }

    @Test fun cleanSenderOffersVipAndBothMutes() {
        val m = QuickActions.model(" Ofertas@Super.ES ", "newsletter", ListMatch())
        assertEquals("ofertas@super.es", m.address)
        assertEquals("super.es", m.domain)
        assertEquals(listOf(QuickKind.VIP_ADD, QuickKind.MUTE_ADDRESS, QuickKind.MUTE_DOMAIN), kinds(m))
        assertEquals("ofertas@super.es", m.rows[1].subtitle)
        assertFalse(m.mutedGone)
        assertFalse(m.patternInfo)
    }

    @Test fun vipMatchOffersRemove() {
        val m = QuickActions.model("ana@ruiz.es", "vip", ListMatch(vip = listOf("Ana@ruiz.es")))
        assertEquals(listOf(QuickKind.VIP_REMOVE, QuickKind.MUTE_ADDRESS, QuickKind.MUTE_DOMAIN), kinds(m))
        assertEquals(QuickActions.ListChange("vip", emptyList(), listOf("Ana@ruiz.es")), QuickActions.request(QuickKind.VIP_REMOVE, m))
    }

    @Test fun mutedMatchOffersUnmuteWithStoredValues() {
        val m = QuickActions.model("x@news.example.com", "muted", ListMatch(muted = listOf("Example.com", "x@news.example.com")))
        assertEquals(listOf(QuickKind.VIP_ADD, QuickKind.UNMUTE), kinds(m))
        assertEquals("Example.com, x@news.example.com", m.rows[1].subtitle)
        assertEquals(
            QuickActions.ListChange("muted", emptyList(), listOf("Example.com", "x@news.example.com")),
            QuickActions.request(QuickKind.UNMUTE, m),
        )
        assertFalse(m.mutedGone)
    }

    @Test fun mutedReasonButListChangedShowsGoneText() {
        val m = QuickActions.model("x@a.es", "muted", ListMatch())
        assertTrue(m.mutedGone)
        assertEquals(listOf(QuickKind.VIP_ADD, QuickKind.MUTE_ADDRESS, QuickKind.MUTE_DOMAIN), kinds(m))
    }

    @Test fun patternReasonShowsInfoRow() {
        assertTrue(QuickActions.model("x@a.es", "pattern", ListMatch()).patternInfo)
    }

    @Test fun publicDomainNeedsConfirmation() {
        val m = QuickActions.model("pepe@gmail.com", "", ListMatch())
        assertTrue(m.rows.first { it.kind == QuickKind.MUTE_DOMAIN }.confirmPublicDomain)
        assertFalse(QuickActions.model("pepe@empresa.es", "", ListMatch()).rows.first { it.kind == QuickKind.MUTE_DOMAIN }.confirmPublicDomain)
    }

    @Test fun requestBodies() {
        val m = QuickActions.model("Ana@Gmail.com", "", ListMatch())
        assertEquals(QuickActions.ListChange("vip", listOf("ana@gmail.com"), emptyList()), QuickActions.request(QuickKind.VIP_ADD, m))
        assertEquals(QuickActions.ListChange("muted", listOf("ana@gmail.com"), emptyList()), QuickActions.request(QuickKind.MUTE_ADDRESS, m))
        assertEquals(QuickActions.ListChange("muted", listOf("gmail.com"), emptyList()), QuickActions.request(QuickKind.MUTE_DOMAIN, m))
    }

    @Test fun addressWithoutAtHidesDomainRow() {
        val m = QuickActions.model("weird", "", ListMatch())
        assertNull(m.domain)
        assertEquals(listOf(QuickKind.VIP_ADD, QuickKind.MUTE_ADDRESS), kinds(m))
    }

    @Test fun blankAddressOffersNothingToAdd() {
        val m = QuickActions.model("  ", "", ListMatch())
        assertTrue(m.rows.isEmpty())
    }

    @Test fun inverseSwapsAddedAndRemoved() {
        val r = ListChangeResult("muted", listOf("a"), added = listOf("a"), removed = listOf("b"))
        assertEquals(QuickActions.ListChange("muted", listOf("b"), listOf("a")), QuickActions.inverse(r))
    }

    @Test fun inverseIsNullWhenNothingChanged() {
        assertNull(QuickActions.inverse(ListChangeResult("vip", listOf("a"))))
    }
}
