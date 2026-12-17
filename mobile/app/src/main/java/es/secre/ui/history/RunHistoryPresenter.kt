package es.secre.ui.history

import es.secre.core.api.RunItem
import es.secre.core.time.ClockTimes
import es.secre.domain.RunPhraser
import es.secre.domain.Tone
import java.time.Clock
import java.time.Instant
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

data class BadgeUi(val label: String, val tone: Tone)

data class ActionLineUi(val action: String, val status: String, val error: String?)

data class RunExpandedUi(
    val eventLine: String,
    val actions: List<ActionLineUi>,
    val error: String?,
    val skippedBy: String?,
)

data class RunRowUi(
    val id: Long,
    val time: String,
    val phrase: String,
    val ruleTitle: String,
    val badge: BadgeUi,
    val late: Boolean,
    val suppressedLine: String?,
    val expanded: RunExpandedUi,
)

data class DayGroupUi(val label: String, val rows: List<RunRowUi>)

/** Pure text and models of Historial (prd4 section 5). Spanish copy lives here like in the other presenters. */
class RunHistoryPresenter(clock: Clock) {
    private val times = ClockTimes(clock)

    fun badge(status: String): BadgeUi = when (status) {
        "ok" -> BadgeUi("Hecho", Tone.MINT)
        "error" -> BadgeUi("Falló", Tone.PEACH)
        "dry_run" -> BadgeUi("En prueba", Tone.SKY)
        "no_match" -> BadgeUi("No se aplicó", Tone.CHIP)
        "skipped" -> BadgeUi("Omitida", Tone.CHIP)
        "running" -> BadgeUi("En curso", Tone.LILAC)
        else -> BadgeUi(status, Tone.CHIP)
    }

    fun row(run: RunItem, titles: Map<String, String>, modes: Map<String, String>): RunRowUi {
        val entries = entries(run)
        val suppressed = entries.firstOrNull { it.bool("suppressed") }
        return RunRowUi(
            id = run.id,
            time = times.hm(run.ts),
            phrase = RunPhraser.phrase(run, titles, modes),
            ruleTitle = titles[run.rule] ?: run.rule,
            badge = badge(run.status),
            late = run.late,
            suppressedLine = suppressed?.let {
                val mode = it.str("suppressed_mode")?.let { m -> modes[m] ?: modes[m.lowercase()] ?: m }
                "Silenciado por el modo ${mode ?: "actual"}"
            },
            expanded = RunExpandedUi(
                eventLine = eventLine(run),
                actions = entries.map(::actionLine),
                error = run.error,
                skippedBy = run.skippedBy?.let { "Tuvo prioridad «${titles[it] ?: it}»" },
            ),
        )
    }

    fun groups(runs: List<RunItem>, titles: Map<String, String>, modes: Map<String, String>): List<DayGroupUi> {
        val out = ArrayList<Pair<String, MutableList<RunRowUi>>>()
        for (run in runs) {
            val label = times.dayHeader(run.ts)
            val bucket = out.lastOrNull()?.takeIf { it.first == label }?.second
                ?: mutableListOf<RunRowUi>().also { out += label to it }
            bucket += row(run, titles, modes)
        }
        return out.map { DayGroupUi(it.first, it.second) }
    }

    private fun eventLine(run: RunItem): String {
        val type = run.event.str("type") ?: "evento"
        val at = run.event.str("ts")?.let { runCatching { Instant.parse(it) }.getOrNull() } ?: run.ts
        return "$type · ${times.longLabel(at)}"
    }

    private fun entries(run: RunItem): List<JsonObject> =
        ((run.result as? JsonObject)?.get("actions") as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()

    private fun actionLine(entry: JsonObject): ActionLineUi {
        val status = when {
            entry.bool("suppressed") -> "silenciada"
            else -> when (val s = entry.str("status")) {
                "ok" -> "hecha"
                "would_run" -> "habría hecho"
                "error" -> "falló"
                else -> s ?: "—"
            }
        }
        return ActionLineUi(entry.str("action") ?: "?", status, entry.str("error"))
    }

    private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
    private fun JsonObject.bool(key: String): Boolean = (this[key] as? JsonPrimitive)?.booleanOrNull == true
}
