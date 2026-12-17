package es.secre.ui.mode

import es.secre.core.time.MADRID
import java.time.Duration
import java.time.Instant
import java.time.LocalTime

/** The presets of the mode sheet, mapped to the `until` of `PUT /context/mode` (prd4 section 7). */
enum class ModeDuration {
    HOUR_1,
    HOURS_2,

    /** Next 08:00 Madrid: today's when it is still before 08:00, else tomorrow's. */
    TOMORROW,

    /** `until` omitted: the Pi applies its own `override_max_hours`. */
    MAX,
    ;

    /** Null means "omit `until`". */
    fun until(now: Instant): Instant? = when (this) {
        HOUR_1 -> now.plus(Duration.ofHours(1))
        HOURS_2 -> now.plus(Duration.ofHours(2))
        TOMORROW -> nextEight(now)
        MAX -> null
    }

    companion object {
        private val EIGHT = LocalTime.of(8, 0)

        private fun nextEight(now: Instant): Instant {
            val local = now.atZone(MADRID)
            val today = local.toLocalDate().atTime(EIGHT).atZone(MADRID)
            return (if (local.isBefore(today)) today else today.plusDays(1).toLocalDate().atTime(EIGHT).atZone(MADRID)).toInstant()
        }

        /** True when [TOMORROW] lands later today (it is before 08:00 in Madrid): the label then reads "Hasta las 8:00". */
        fun tomorrowIsToday(now: Instant): Boolean = nextEight(now).atZone(MADRID).toLocalDate() == now.atZone(MADRID).toLocalDate()
    }
}
