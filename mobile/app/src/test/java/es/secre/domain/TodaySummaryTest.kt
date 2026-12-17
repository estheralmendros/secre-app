package es.secre.domain

import androidx.compose.ui.text.AnnotatedString
import es.secre.core.api.CalendarEvent
import es.secre.core.api.CalendarNext
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Test

class TodaySummaryTest {
    private fun event(start: String, minutes: Int?) = CalendarNext(
        event = CalendarEvent(
            eventId = "e1", title = "Revisión", start = Instant.parse(start),
            end = Instant.parse(start).plusSeconds(3600), startsInMinutes = minutes,
        ),
    )

    // 08:00 Madrid (07:00Z)
    private val morning = Instant.parse("2026-12-17T07:00:00Z")
    private val afternoon = Instant.parse("2026-12-17T13:30:00Z") // 14:30 Madrid
    private val night = Instant.parse("2026-12-17T21:30:00Z") // 22:30 Madrid

    private fun plain(
        now: Instant, next: CalendarNext?, enabled: Boolean = true, vip: Int = 0, capped: Boolean = false,
    ) = TodaySummary.segments(now, next, enabled, vip, capped)

    private fun text(s: List<TextSegment>) = s.joinToString("") { it.text }
    private fun bold(s: List<TextSegment>) = s.filter { it.bold }.map { it.text }

    @Test fun meetingAndVip() {
        val s = plain(morning, event("2026-12-17T07:25:00Z", 25), vip = 2)
        assertEquals("Buenos días. Tienes una reunión en 25 min y 2 correos VIP en las últimas 24 horas.", text(s))
        assertEquals(listOf("en 25 min", "2 correos VIP"), bold(s))
    }

    @Test fun meetingNoVip() {
        val s = plain(afternoon, event("2026-12-17T19:30:00Z", 360), vip = 0)
        assertEquals("Buenas tardes. Tienes una reunión a las 20:30. No hay correos VIP nuevos.", text(s))
        assertEquals(listOf("a las 20:30"), bold(s))
    }

    @Test fun noMeetingWithVipSingular() {
        val s = plain(night, CalendarNext(), vip = 1)
        assertEquals("Buenas noches. No te quedan reuniones hoy y tienes 1 correo VIP en las últimas 24 horas.", text(s))
        assertEquals(listOf("1 correo VIP"), bold(s))
    }

    @Test fun nothing() {
        val s = plain(morning, null)
        assertEquals("Buenos días. No te quedan reuniones hoy y no hay correos VIP nuevos.", text(s))
        assertEquals(emptyList<String>(), bold(s))
    }

    @Test fun calendarDisabledOmitsMeetingPart() {
        assertEquals(
            "Buenos días. Tienes 2 correos VIP en las últimas 24 horas.",
            text(plain(morning, event("2026-12-17T07:25:00Z", 25), enabled = false, vip = 2)),
        )
        assertEquals("Buenos días. No hay correos VIP nuevos.", text(plain(morning, null, enabled = false)))
    }

    @Test fun vipCapped() {
        val s = plain(morning, null, vip = 20, capped = true)
        assertEquals(
            "Buenos días. No te quedan reuniones hoy y tienes 20 o más correos VIP en las últimas 24 horas.",
            text(s),
        )
        assertEquals(listOf("20 o más correos VIP"), bold(s))
    }

    @Test fun missingStartsInMinutesIsDerivedFromStart() {
        val s = plain(morning, event("2026-12-17T07:25:00Z", null), vip = 0)
        assertEquals("Buenos días. Tienes una reunión en 25 min. No hay correos VIP nuevos.", text(s))
    }

    @Test fun composeConvertsBoldSegmentsToSpans() {
        val a: AnnotatedString = TodaySummary.compose(morning, event("2026-12-17T07:25:00Z", 25), true, 2, false)
        assertEquals("Buenos días. Tienes una reunión en 25 min y 2 correos VIP en las últimas 24 horas.", a.text)
        val spans = a.spanStyles.map { a.text.substring(it.start, it.end) }
        assertEquals(listOf("en 25 min", "2 correos VIP"), spans)
    }
}
