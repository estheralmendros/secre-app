package es.secre.ui.today

import es.secre.core.api.CalendarEvent
import es.secre.core.api.CalendarNext
import es.secre.core.api.CalendarToday
import es.secre.core.api.ContextDto
import es.secre.core.api.ContextMode
import es.secre.core.api.ContextRow
import es.secre.core.api.EmailItem
import es.secre.core.api.FreeSlot
import es.secre.core.api.ModeDef
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TodayPresenterTest {
    private val now = Instant.parse("2026-12-17T09:00:00Z") // 10:00 Madrid
    private val presenter = TodayPresenter(Clock.fixed(now, ZoneOffset.UTC))

    private fun event(
        id: String = "e1",
        start: String = "2026-12-17T09:30:00Z",
        end: String = "2026-12-17T10:30:00Z",
        title: String = "Revisión",
        location: String? = null,
        attendees: List<String> = emptyList(),
        link: String? = null,
        transparent: Boolean = false,
    ) = CalendarEvent(
        eventId = id, title = title, start = Instant.parse(start), end = Instant.parse(end),
        location = location, attendees = attendees, htmlLink = link, transparent = transparent,
    )

    private fun email(id: Long, ago: Long, name: String? = "Ana Ruiz", addr: String = "ana@x.com") = EmailItem(
        id = id, fromAddr = addr, fromName = name, subject = "Asunto $id",
        level = "vip", receivedAt = now.minusSeconds(ago),
    )

    // --- hero ---

    @Test fun heroIsNullWithoutEvent() {
        assertNull(presenter.hero(CalendarNext()))
        assertNull(presenter.hero(null))
    }

    @Test fun heroDetailJoinsLocationAndLocalParts() {
        val hero = presenter.hero(
            CalendarNext(event(location = "Sala 2", attendees = listOf("ana@x.com", "luis@y.org", "marta@z.es"))),
        )!!
        assertEquals("10:30", hero.time)
        assertEquals("Revisión", hero.title)
        assertEquals("Sala 2 · ana, luis, marta", hero.detail)
    }

    @Test fun heroAttendeesCappedAtThreeWithRemainder() {
        val hero = presenter.hero(
            CalendarNext(event(attendees = listOf("a@x", "b@x", "c@x", "d@x", "e@x"))),
        )!!
        assertEquals("a, b, c y 2 más", hero.detail)
    }

    @Test fun heroDropsMissingPartsWithTheirSeparator() {
        assertEquals("Sala 2", presenter.hero(CalendarNext(event(location = "Sala 2")))!!.detail)
        assertEquals("ana", presenter.hero(CalendarNext(event(attendees = listOf("ana@x.com"))))!!.detail)
        assertNull(presenter.hero(CalendarNext(event()))!!.detail)
        assertNull(presenter.hero(CalendarNext(event(location = "  ")))!!.detail)
    }

    @Test fun heroRelatedCountAndLink() {
        val related = listOf(
            es.secre.core.api.RelatedEmail(1), es.secre.core.api.RelatedEmail(2),
        )
        val hero = presenter.hero(CalendarNext(event(link = "https://g/e"), related))!!
        assertEquals(2, hero.relatedCount)
        assertEquals("https://g/e", hero.htmlLink)
        assertEquals(0, presenter.hero(CalendarNext(event()))!!.relatedCount)
    }

    // --- mini cards ---

    private fun slot(start: String, end: String, minutes: Int) =
        FreeSlot(Instant.parse(start), Instant.parse(end), minutes = minutes)

    @Test fun freeSlotIsTheFirstOne() {
        val today = CalendarToday(
            freeSlots = listOf(
                slot("2026-12-17T10:00:00Z", "2026-12-17T11:30:00Z", 90),
                slot("2026-12-17T13:00:00Z", "2026-12-17T14:00:00Z", 60),
            ),
        )
        val s = presenter.freeSlot(today)!!
        assertEquals("1 h 30", s.duration)
        assertEquals("11:00 – 12:30", s.interval)
    }

    @Test fun noFreeSlotIsNull() {
        assertNull(presenter.freeSlot(CalendarToday()))
        assertNull(presenter.freeSlot(null))
    }

    @Test fun nextEventSkipsPastAndTheHeroEvent() {
        val today = CalendarToday(
            events = listOf(
                event("past", "2026-12-17T07:00:00Z", "2026-12-17T08:00:00Z", "Pasado"),
                event("hero", "2026-12-17T09:30:00Z", "2026-12-17T10:00:00Z", "Hero"),
                event("lunch", "2026-12-17T13:00:00Z", "2026-12-17T14:00:00Z", "Comida con Laura", location = "Bar"),
                event("later", "2026-12-17T16:00:00Z", "2026-12-17T17:00:00Z", "Tarde"),
            ),
        )
        val e = presenter.nextEvent(today, heroEventId = "hero")!!
        assertEquals("14:00", e.time)
        assertEquals("Comida con Laura", e.title)
        assertEquals("Bar", e.location)
    }

    @Test fun nextEventWithoutHeroAndTransparentIncluded() {
        val today = CalendarToday(events = listOf(event("t", "2026-12-17T09:30:00Z", "2026-12-17T10:00:00Z", transparent = true)))
        assertEquals("10:30", presenter.nextEvent(today, null)!!.time)
    }

    @Test fun nextEventEqualToNowIsNotAfterNow() {
        val today = CalendarToday(events = listOf(event("n", "2026-12-17T09:00:00Z", "2026-12-17T10:00:00Z")))
        assertNull(presenter.nextEvent(today, null))
    }

    @Test fun nextEventNoneIsNull() {
        assertNull(presenter.nextEvent(CalendarToday(), null))
        assertNull(presenter.nextEvent(null, null))
    }

    // --- VIP ---

    @Test fun vipCountsOnlyLast24Hours() {
        val items = listOf(email(1, 3600), email(2, 86_400), email(3, 86_401), email(4, 200_000))
        val vip = presenter.vip(items)
        assertEquals(2, vip.recent)
        assertFalse(vip.capped)
    }

    @Test fun vipCappedWhenAllTwentyQualify() {
        val items = (1L..20L).map { email(it, it * 60) }
        val vip = presenter.vip(items)
        assertEquals(20, vip.recent)
        assertTrue(vip.capped)
        assertFalse(presenter.vip(items.take(19)).capped)
        assertFalse(presenter.vip(items.dropLast(1) + email(99, 999_999)).capped)
    }

    @Test fun vipRowsAreTwoNewestRecent() {
        val items = listOf(email(1, 7200), email(2, 60), email(3, 3600), email(4, 500_000))
        val rows = presenter.vip(items).rows
        assertEquals(listOf(2L, 3L), rows.map { it.id })
        assertEquals("Ana Ruiz", rows[0].sender)
        assertEquals("AR", rows[0].initials)
        assertEquals("Asunto 2", rows[0].subject)
        assertEquals("9:59", rows[0].time) // 08:59 UTC = 09:59 Madrid, same day
    }

    @Test fun vipSenderFallsBackToAddress() {
        val rows = presenter.vip(listOf(email(1, 60, name = null, addr = "bob@x.com"))).rows
        assertEquals("bob@x.com", rows[0].sender)
    }

    @Test fun vipEmptyHasNoRows() {
        val vip = presenter.vip(emptyList())
        assertEquals(0, vip.recent)
        assertTrue(vip.rows.isEmpty())
    }

    // --- mode chip ---

    private val modes = listOf(ModeDef("work", aliases = listOf("trabajo")), ModeDef("home", aliases = listOf("casa")), ModeDef("dnd"))

    private fun ctx(value: String?, source: String?, until: String? = null) = ContextDto(
        mode = ContextMode(
            value = value, source = source,
            override = until?.let { ContextRow(value ?: "", until = Instant.parse(it)) },
        ),
        modes = modes,
    )

    @Test fun chipHiddenWithoutModes() {
        assertNull(presenter.modeChip(ContextDto()))
        assertNull(presenter.modeChip(null))
    }

    @Test fun chipAuto() {
        assertEquals(ModeChipUi(ModeChipKind.AUTO, "trabajo"), presenter.modeChip(ctx("work", "auto")))
    }

    @Test fun chipManualWithUntil() {
        assertEquals(
            ModeChipUi(ModeChipKind.MANUAL_UNTIL, "dnd", "8:00"),
            presenter.modeChip(ctx("dnd", "manual", "2026-12-17T07:00:00Z")),
        )
    }

    @Test fun chipManualWithoutUntil() {
        assertEquals(ModeChipUi(ModeChipKind.MANUAL, "casa"), presenter.modeChip(ctx("home", "manual")))
    }

    @Test fun chipNoMode() {
        assertEquals(ModeChipUi(ModeChipKind.NONE), presenter.modeChip(ctx(null, null)))
    }
}
