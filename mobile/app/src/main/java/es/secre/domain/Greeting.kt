package es.secre.domain

import es.secre.core.time.MADRID
import java.time.Instant

object Greeting {
    fun forHour(hour: Int): String = when (hour) {
        in 6..13 -> "Buenos días"
        in 14..20 -> "Buenas tardes"
        else -> "Buenas noches"
    }

    fun at(now: Instant): String = forHour(now.atZone(MADRID).hour)
}
