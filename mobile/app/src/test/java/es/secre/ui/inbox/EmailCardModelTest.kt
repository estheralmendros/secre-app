package es.secre.ui.inbox

import es.secre.core.api.EmailItem
import es.secre.core.time.ClockTimes
import es.secre.domain.Tone
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Test

class EmailCardModelTest {
    private val now = Instant.parse("2026-12-17T12:00:00Z")
    private val times = ClockTimes(Clock.fixed(now, ZoneOffset.UTC))
    private val base = EmailItem(
        id = 1, fromAddr = "ana@ruiz.es", fromName = "Ana Ruiz", subject = "Urgente: cifras para la revisión",
        level = "vip", reason = "vip", receivedAt = Instant.parse("2026-12-17T07:12:00Z"),
    )

    @Test fun descriptionReadsAsOneUnit() {
        val m = EmailCards.of(base, times, "(sin asunto)")
        assertEquals("Ana Ruiz, 8:12, Urgente: cifras para la revisión, Lista VIP", m.description)
        assertEquals("Ana Ruiz", m.sender)
        assertEquals("AR", m.initials)
    }

    @Test fun emptySubjectAndNoNameFallBack() {
        val m = EmailCards.of(base.copy(fromName = " ", subject = ""), times, "(sin asunto)")
        assertEquals("ana@ruiz.es", m.sender)
        assertEquals("(sin asunto)", m.subject)
    }

    @Test fun noiseUsesChipTone() {
        assertEquals(Tone.CHIP, EmailCards.of(base.copy(level = "noise"), times, "x").tone)
    }

    @Test fun visibleChipsAreCapped() {
        val m = EmailCards.of(base.copy(labels = listOf("a", "b", "c")), times, "x")
        assertEquals(listOf("Lista VIP", "a", "b", "+1"), m.chips)
        // the spoken description keeps every chip, not the "+N" summary
        assertEquals("Ana Ruiz, 8:12, Urgente: cifras para la revisión, Lista VIP, a, b, c", m.description)
    }

    @Test fun missingTimeIsSkipped() {
        val m = EmailCards.of(base.copy(receivedAt = null), times, "x")
        assertEquals("", m.time)
        assertEquals("Ana Ruiz, Urgente: cifras para la revisión, Lista VIP", m.description)
    }
}
