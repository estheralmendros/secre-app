package es.secre.domain

import es.secre.core.api.SearchHit
import es.secre.core.time.ClockTimes
import java.time.Instant
import java.time.LocalDate
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull

/** The 12/600 meta line of a search result (prd3 §4 item 4). */
class HitMeta(private val times: ClockTimes) {
    fun of(hit: SearchHit): String {
        val m = hit.meta
        val parts = when (hit.kind) {
            "email" -> listOf("Correo", senderName(m.str("sender")), instant(m.str("received_at"))?.let(times::cardTime))
            "event" -> listOf("Evento", eventWhen(m), m.str("location"))
            else -> listOf("Documento", m.str("folder"), instant(hit.modifiedAt)?.let(times::cardTime))
        }
        return parts.filter { !it.isNullOrBlank() }.joinToString(" · ")
    }

    private fun eventWhen(m: JsonObject): String? {
        val allDay = (m["all_day"] as? JsonPrimitive)?.booleanOrNull == true
        val startDate = m.str("start_date")?.let { runCatching { LocalDate.parse(it) }.getOrNull() }
        val start = instant(m.str("start"))
        return when {
            allDay && startDate != null -> times.dayLabel(startDate)
            allDay && start != null -> times.dayLabel(start)
            start != null -> "${times.dayLabel(start)} ${times.hm(start)}"
            else -> null
        }
    }

    private fun senderName(raw: String?): String? {
        if (raw == null) return null
        val name = raw.substringBefore('<').trim()
        return name.ifEmpty { raw.trim('<', '>', ' ') }
    }

    private fun instant(s: String?): Instant? = s?.let { runCatching { Instant.parse(it) }.getOrNull() }

    private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.contentOrNull

    companion object {
        /** Result tile by `kind` as the API returns it; unknown kinds use the doc tile. */
        fun tile(kind: String): Tone = when (kind) {
            "email" -> Tone.PEACH
            "event" -> Tone.MINT
            else -> Tone.SKY
        }
    }
}
