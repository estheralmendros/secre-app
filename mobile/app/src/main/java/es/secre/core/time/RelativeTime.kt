package es.secre.core.time

import java.time.Clock
import java.time.Duration
import java.time.Instant

/** "hace 12 min", "en 25 min" and friends (prd3 §1.1). */
class RelativeTime(private val clock: Clock) {
    private val times = ClockTimes(clock)

    fun relative(instant: Instant): String {
        val minutes = Duration.between(instant, clock.instant()).toMinutes()
        if (minutes < 1) return "hace un momento" // also future instants (clock skew)
        if (minutes < 60) return "hace $minutes min"
        return when (times.daysAgo(instant)) {
            0L -> "hace ${minutes / 60} h"
            1L -> "ayer a las ${times.hm(instant)}"
            else -> "el ${times.dateLabel(times.dateOf(instant))} a las ${times.hm(instant)}"
        }
    }

    fun startsIn(minutes: Int): String = when {
        minutes <= 0 -> "ahora"
        minutes < 60 -> "en $minutes min"
        minutes < 180 -> {
            val rest = minutes % 60
            if (rest == 0) "en ${minutes / 60} h" else "en ${minutes / 60} h $rest min"
        }
        else -> "a las ${times.hm(clock.instant().plusSeconds(minutes * 60L))}"
    }

    /** Free-slot length: `45 min`, `1 h`, `1 h 30`. */
    fun duration(minutes: Int): String {
        if (minutes < 60) return "$minutes min"
        val rest = minutes % 60
        return if (rest == 0) "${minutes / 60} h" else "${minutes / 60} h %02d".format(rest)
    }
}
