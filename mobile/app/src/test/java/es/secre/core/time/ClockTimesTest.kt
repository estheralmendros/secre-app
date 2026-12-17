package es.secre.core.time

import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Test
import org.junit.Assert.assertEquals

class ClockTimesTest {
    // Thursday 2026-12-17 12:00 Madrid (CET, UTC+1)
    private fun times(now: String = "2026-12-17T11:00:00Z") = ClockTimes(Clock.fixed(Instant.parse(now), ZoneOffset.UTC))
    private fun at(s: String) = Instant.parse(s)

    @Test fun todayIsHourMinuteWithoutLeadingZero() {
        assertEquals("8:12", times().cardTime(at("2026-12-17T07:12:00Z")))
        assertEquals("0:05", times().cardTime(at("2026-12-16T23:05:00Z")))
    }

    @Test fun yesterdayIsAyer() {
        assertEquals("Ayer", times().cardTime(at("2026-12-16T10:00:00Z")))
        assertEquals("Ayer", times().cardTime(at("2026-12-15T23:30:00Z"))) // 00:30 Madrid on the 16th
    }

    @Test fun lastSixDaysAreWeekdays() {
        assertEquals("mar", times().cardTime(at("2026-12-15T10:00:00Z")))
        assertEquals("lun", times().cardTime(at("2026-12-14T10:00:00Z")))
        assertEquals("dom", times().cardTime(at("2026-12-13T10:00:00Z")))
        assertEquals("sáb", times().cardTime(at("2026-12-12T10:00:00Z")))
        assertEquals("vie", times().cardTime(at("2026-12-11T10:00:00Z")))
        assertEquals("10 dic", times().cardTime(at("2026-12-10T10:00:00Z")))
    }

    @Test fun wednesdayAndThursdayAbbreviations() {
        val t = times("2026-12-19T11:00:00Z") // Saturday
        assertEquals("mié", t.cardTime(at("2026-12-16T10:00:00Z")))
        assertEquals("jue", t.cardTime(at("2026-12-17T10:00:00Z")))
    }

    @Test fun sameYearShowsDayAndMonth() {
        assertEquals("12 mar", times().cardTime(at("2026-03-12T10:00:00Z")))
        assertEquals("1 ene", times().cardTime(at("2026-01-01T10:00:00Z")))
    }

    @Test fun otherYearAddsYear() {
        assertEquals("12 mar 2025", times().cardTime(at("2025-03-12T10:00:00Z")))
    }

    @Test fun everyMonthAbbreviation() {
        val expected = listOf("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic")
        val got = (1..12).map { m -> times("2027-12-31T11:00:00Z").cardTime(at("2027-%02d-05T10:00:00Z".format(m))) }
        assertEquals(expected.map { "5 $it" }, got)
    }

    @Test fun dstSpringForwardDay() {
        // 2026-03-29 10:00 CEST = 08:00Z. 23:30Z on the 28th is 00:30 CET on the 29th: today.
        val t = times("2026-03-29T08:00:00Z")
        assertEquals("0:30", t.cardTime(at("2026-03-28T23:30:00Z")))
        assertEquals("Ayer", t.cardTime(at("2026-03-28T22:30:00Z"))) // 23:30 CET on the 28th
        assertEquals("11:15", t.cardTime(at("2026-03-29T09:15:00Z"))) // CEST
    }

    @Test fun dstFallBackDay() {
        // 2026-10-25 ends DST at 03:00 CEST -> 02:00 CET. Now 12:00 CET = 11:00Z.
        val t = times("2026-10-25T11:00:00Z")
        assertEquals("2:30", t.cardTime(at("2026-10-25T01:30:00Z"))) // 02:30 CET (second pass)
        assertEquals("Ayer", t.cardTime(at("2026-10-24T21:30:00Z"))) // 23:30 CEST on the 24th
    }

    @Test fun dayLabelTodayTomorrowOrDate() {
        val t = times()
        assertEquals("Hoy", t.dayLabel(at("2026-12-17T20:00:00Z")))
        assertEquals("Mañana", t.dayLabel(at("2026-12-18T09:00:00Z")))
        assertEquals("21 dic", t.dayLabel(at("2026-12-21T09:00:00Z")))
        assertEquals("3 ene 2027", t.dayLabel(at("2027-01-03T09:00:00Z")))
    }

    @Test fun hourMinuteFormat() {
        assertEquals("16:30", times().hm(at("2026-12-17T15:30:00Z")))
        assertEquals("8:05", times().hm(at("2026-12-17T07:05:00Z")))
    }

    @Test fun dayHeaderIsHoyAyerOrLongWeekday() {
        val t = times()
        assertEquals("Hoy", t.dayHeader(at("2026-12-17T07:12:00Z")))
        assertEquals("Ayer", t.dayHeader(at("2026-12-16T10:00:00Z")))
        assertEquals("lunes 14 dic", t.dayHeader(at("2026-12-14T10:00:00Z")))
        assertEquals("miércoles 2 sept", t.dayHeader(at("2026-09-02T10:00:00Z")))
        assertEquals("martes 30 dic 2025", t.dayHeader(at("2025-12-30T10:00:00Z")))
    }

    @Test fun dayHeaderUsesTheMadridDate() {
        // 23:30 UTC on the 16th is 00:30 on the 17th in Madrid
        assertEquals("Hoy", times().dayHeader(at("2026-12-16T23:30:00Z")))
    }

    @Test fun fullDateAlwaysShowsTheYear() {
        assertEquals("12 dic 2026", times().fullDate(at("2026-12-12T09:00:00Z")))
        assertEquals("1 ene 2025", times().fullDate(at("2024-12-31T23:30:00Z"))) // 00:30 Madrid on Jan 1st
    }
}
