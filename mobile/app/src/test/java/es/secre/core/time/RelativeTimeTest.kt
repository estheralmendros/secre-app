package es.secre.core.time

import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Test
import org.junit.Assert.assertEquals

class RelativeTimeTest {
    private fun rt(now: String = "2026-12-17T11:00:00Z") = RelativeTime(Clock.fixed(Instant.parse(now), ZoneOffset.UTC))
    private fun at(s: String) = Instant.parse(s)

    @Test fun lessThanOneMinute() {
        assertEquals("hace un momento", rt().relative(at("2026-12-17T10:59:30Z")))
        assertEquals("hace un momento", rt().relative(at("2026-12-17T11:00:00Z")))
    }

    @Test fun futureInstantsAreJustNow() {
        assertEquals("hace un momento", rt().relative(at("2026-12-17T11:05:00Z")))
    }

    @Test fun minutes() {
        assertEquals("hace 1 min", rt().relative(at("2026-12-17T10:59:00Z")))
        assertEquals("hace 12 min", rt().relative(at("2026-12-17T10:48:00Z")))
        assertEquals("hace 59 min", rt().relative(at("2026-12-17T10:01:00Z")))
    }

    @Test fun hoursWhenStillToday() {
        assertEquals("hace 1 h", rt().relative(at("2026-12-17T10:00:00Z")))
        assertEquals("hace 3 h", rt().relative(at("2026-12-17T08:00:00Z")))
        assertEquals("hace 11 h", rt().relative(at("2026-12-16T23:30:00Z"))) // 00:30 Madrid today
    }

    @Test fun yesterdayEvenWhenUnder24h() {
        // now 12:00 Madrid; 23:30 Madrid yesterday is 12.5 h ago
        assertEquals("ayer a las 23:30", rt().relative(at("2026-12-16T22:30:00Z")))
        assertEquals("ayer a las 8:12", rt().relative(at("2026-12-16T07:12:00Z")))
    }

    @Test fun olderUsesDate() {
        assertEquals("el 12 mar a las 8:12", rt().relative(at("2026-03-12T07:12:00Z")))
        assertEquals("el 12 mar 2025 a las 8:12", rt().relative(at("2025-03-12T07:12:00Z")))
    }

    @Test fun dstDay() {
        val r = rt("2026-03-29T08:00:00Z") // 10:00 CEST
        assertEquals("hace 8 h", r.relative(at("2026-03-28T23:30:00Z"))) // 00:30 CET today
        assertEquals("ayer a las 23:30", r.relative(at("2026-03-28T22:30:00Z")))
    }

    @Test fun startsInMinutesAndHours() {
        assertEquals("en 25 min", rt().startsIn(25))
        assertEquals("en 59 min", rt().startsIn(59))
        assertEquals("en 1 h", rt().startsIn(60))
        assertEquals("en 1 h 30 min", rt().startsIn(90))
        assertEquals("en 2 h 59 min", rt().startsIn(179))
    }

    @Test fun startsInFarAwayShowsClockTime() {
        assertEquals("a las 16:30", rt().startsIn(270)) // 12:00 + 4.5 h
        assertEquals("a las 15:00", rt().startsIn(180))
    }

    @Test fun startsInZeroOrNegativeIsNow() {
        assertEquals("ahora", rt().startsIn(0))
        assertEquals("ahora", rt().startsIn(-3))
    }

    @Test fun duration() {
        assertEquals("45 min", rt().duration(45))
        assertEquals("1 h", rt().duration(60))
        assertEquals("1 h 30", rt().duration(90))
        assertEquals("2 h", rt().duration(120))
        assertEquals("1 h 05", rt().duration(65))
    }
}
