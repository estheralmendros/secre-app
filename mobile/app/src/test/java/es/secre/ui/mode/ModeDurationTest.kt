package es.secre.ui.mode

import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ModeDurationTest {
    private fun at(s: String) = Instant.parse(s)

    @Test fun fixedHours() {
        val now = at("2026-12-17T09:00:00Z")
        assertEquals(at("2026-12-17T10:00:00Z"), ModeDuration.HOUR_1.until(now))
        assertEquals(at("2026-12-17T11:00:00Z"), ModeDuration.HOURS_2.until(now))
    }

    @Test fun maxOmitsUntil() {
        assertNull(ModeDuration.MAX.until(at("2026-12-17T09:00:00Z")))
    }

    @Test fun tomorrowAfter0800IsNextDayAt0800Madrid() {
        // 10:00 Madrid (CET) -> next day 08:00 CET = 07:00Z
        val now = at("2026-12-17T09:00:00Z")
        assertEquals(at("2026-12-18T07:00:00Z"), ModeDuration.TOMORROW.until(now))
        assertFalse(ModeDuration.tomorrowIsToday(now))
    }

    @Test fun tomorrowBefore0800IsTodayAt0800() {
        // 06:30 Madrid
        val now = at("2026-12-17T05:30:00Z")
        assertEquals(at("2026-12-17T07:00:00Z"), ModeDuration.TOMORROW.until(now))
        assertTrue(ModeDuration.tomorrowIsToday(now))
    }

    @Test fun tomorrowAtExactly0800IsNextDay() {
        val now = at("2026-12-17T07:00:00Z")
        assertEquals(at("2026-12-18T07:00:00Z"), ModeDuration.TOMORROW.until(now))
    }

    @Test fun tomorrowSummerUsesCest() {
        // 2026-07-10 10:00 CEST = 08:00Z -> next day 08:00 CEST = 06:00Z
        assertEquals(at("2026-07-11T06:00:00Z"), ModeDuration.TOMORROW.until(at("2026-07-10T08:00:00Z")))
    }

    @Test fun tomorrowOnClocksBackDay() {
        // Fri 2026-10-23 23:00 CEST (21:00Z) -> Sat 24 08:00 CEST = 06:00Z
        assertEquals(at("2026-10-24T06:00:00Z"), ModeDuration.TOMORROW.until(at("2026-10-23T21:00:00Z")))
        // Sat 24 23:00 CEST (21:00Z) -> Sun 25 (clocks back at 03:00) 08:00 CET = 07:00Z: 10 h later
        assertEquals(at("2026-10-25T07:00:00Z"), ModeDuration.TOMORROW.until(at("2026-10-24T21:00:00Z")))
    }

    @Test fun tomorrowOnClocksForwardDay() {
        // Sat 2027-03-27 23:00 CET (22:00Z) -> Sun 28 08:00 CEST = 06:00Z: 8 h later
        assertEquals(at("2027-03-28T06:00:00Z"), ModeDuration.TOMORROW.until(at("2027-03-27T22:00:00Z")))
    }
}
