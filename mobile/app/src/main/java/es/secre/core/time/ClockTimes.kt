package es.secre.core.time

import java.time.Clock
import java.time.Instant
import java.time.LocalDate
import java.time.temporal.ChronoUnit

private val WEEKDAYS = arrayOf("lun", "mar", "mié", "jue", "vie", "sáb", "dom") // index = DayOfWeek.value - 1
private val WEEKDAYS_LONG = arrayOf("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
private val MONTHS = arrayOf("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sept", "oct", "nov", "dic")

/** Card/list time labels (prd3 §1.1). Pure: the clock is injected, the zone is Madrid. */
class ClockTimes(private val clock: Clock) {
    private fun today(): LocalDate = LocalDate.now(clock.withZone(MADRID))

    fun dateOf(instant: Instant): LocalDate = instant.atZone(MADRID).toLocalDate()

    /** `12 dic 2026`: the year is always shown (Madrid date). */
    fun fullDate(instant: Instant): String {
        val d = dateOf(instant)
        return "${d.dayOfMonth} ${MONTHS[d.monthValue - 1]} ${d.year}"
    }

    /** `H:mm` without leading zero, e.g. `8:12`. */
    fun hm(instant: Instant): String {
        val t = instant.atZone(MADRID)
        return "%d:%02d".format(t.hour, t.minute)
    }

    /** Whole calendar days between [instant]'s Madrid date and today (positive = past). */
    fun daysAgo(instant: Instant): Long = ChronoUnit.DAYS.between(dateOf(instant), today())

    /** `12 mar`, or `12 mar 2025` when not the current year. */
    fun dateLabel(date: LocalDate): String {
        val base = "${date.dayOfMonth} ${MONTHS[date.monthValue - 1]}"
        return if (date.year == today().year) base else "$base ${date.year}"
    }

    /** `miércoles 16 dic 2026, 8:12` (Madrid; the year is always shown). */
    fun longLabel(instant: Instant): String {
        val date = dateOf(instant)
        return "${WEEKDAYS_LONG[date.dayOfWeek.value - 1]} ${date.dayOfMonth} ${MONTHS[date.monthValue - 1]} ${date.year}, ${hm(instant)}"
    }

    fun cardTime(instant: Instant): String {
        val days = daysAgo(instant)
        return when {
            days == 0L -> hm(instant)
            days == 1L -> "Ayer"
            days in 2..6 -> WEEKDAYS[dateOf(instant).dayOfWeek.value - 1]
            else -> dateLabel(dateOf(instant))
        }
    }

    /** Day part of a future-looking label: `Hoy`, `Mañana`, else `21 dic`. */
    fun dayLabel(instant: Instant): String = dayLabel(dateOf(instant))

    /** Run-history day header: `Hoy`, `Ayer`, else `lunes 14 dic` (year only when not the current one). */
    fun dayHeader(instant: Instant): String {
        val date = dateOf(instant)
        return when (daysAgo(instant)) {
            0L -> "Hoy"
            1L -> "Ayer"
            else -> {
                val base = "${WEEKDAYS_LONG[date.dayOfWeek.value - 1]} ${date.dayOfMonth} ${MONTHS[date.monthValue - 1]}"
                if (date.year == today().year) base else "$base ${date.year}"
            }
        }
    }

    fun dayLabel(date: LocalDate): String = when (ChronoUnit.DAYS.between(today(), date)) {
        0L -> "Hoy"
        1L -> "Mañana"
        else -> dateLabel(date)
    }
}
