package es.secre.domain

import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import es.secre.core.api.CalendarNext
import es.secre.core.time.RelativeTime
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneOffset

/** A run of text, [bold] for key data. */
data class TextSegment(val text: String, val bold: Boolean = false)

/** The Secre bubble on Hoy (prd3 §1.2). [segments] is pure; [compose] only converts to an [AnnotatedString]. */
object TodaySummary {
    fun segments(
        now: Instant,
        next: CalendarNext?,
        calendarEnabled: Boolean,
        recentVip: Int,
        vipCapped: Boolean,
    ): List<TextSegment> {
        val out = mutableListOf(TextSegment("${Greeting.at(now)}. "))
        val vip = vipText(recentVip, vipCapped)
        val event = if (calendarEnabled) next?.event else null
        when {
            event != null -> {
                val minutes = event.startsInMinutes ?: Duration.between(now, event.start).toMinutes().toInt()
                val whenText = RelativeTime(Clock.fixed(now, ZoneOffset.UTC)).startsIn(minutes)
                out += TextSegment("Tienes una reunión ")
                out += TextSegment(whenText, bold = true)
                if (vip != null) {
                    out += TextSegment(" y ")
                    out += TextSegment(vip, bold = true)
                    out += TextSegment(" en las últimas 24 horas.")
                } else {
                    out += TextSegment(". No hay correos VIP nuevos.")
                }
            }
            calendarEnabled -> {
                if (vip != null) {
                    out += TextSegment("No te quedan reuniones hoy y tienes ")
                    out += TextSegment(vip, bold = true)
                    out += TextSegment(" en las últimas 24 horas.")
                } else {
                    out += TextSegment("No te quedan reuniones hoy y no hay correos VIP nuevos.")
                }
            }
            vip != null -> {
                out += TextSegment("Tienes ")
                out += TextSegment(vip, bold = true)
                out += TextSegment(" en las últimas 24 horas.")
            }
            else -> out += TextSegment("No hay correos VIP nuevos.")
        }
        return out
    }

    fun compose(
        now: Instant,
        next: CalendarNext?,
        calendarEnabled: Boolean,
        recentVip: Int,
        vipCapped: Boolean,
    ): AnnotatedString = toAnnotated(segments(now, next, calendarEnabled, recentVip, vipCapped))

    fun toAnnotated(segments: List<TextSegment>): AnnotatedString = buildAnnotatedString {
        for (s in segments) {
            if (s.bold) withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(s.text) } else append(s.text)
        }
    }

    private fun vipText(count: Int, capped: Boolean): String? = when {
        count <= 0 -> null
        capped -> "$count o más correos VIP"
        count == 1 -> "1 correo VIP"
        else -> "$count correos VIP"
    }
}
