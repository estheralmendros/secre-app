package es.secre.ui.history

import es.secre.R
import es.secre.core.api.RunItem
import es.secre.core.time.ClockTimes
import es.secre.domain.RunPhraser
import es.secre.domain.Tone
import es.secre.ui.common.UiText
import java.time.Clock
import java.time.Instant
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull

data class BadgeUi(val label: UiText, val tone: Tone)

data class ActionLineUi(val action: String, val status: UiText, val error: String?)

data class RunExpandedUi(
    val eventLine: UiText,
    val actions: List<ActionLineUi>,
    val error: String?,
    val skippedBy: UiText?,
)

data class RunRowUi(
    val id: Long,
    val time: String,
    val phrase: String,
    val ruleTitle: String,
    val badge: BadgeUi,
    val late: Boolean,
    val suppressedLine: UiText?,
    val expanded: RunExpandedUi,
)

data class DayGroupUi(val label: String, val rows: List<RunRowUi>)

/** Pure text and models of Historial (prd4 section 5). Copy is returned as [UiText] (resource ids + args); the run phrase itself is `RunPhraser`. */
class RunHistoryPresenter(clock: Clock) {
    private val times = ClockTimes(clock)

    fun badge(status: String): BadgeUi = when (status) {
        "ok" -> BadgeUi(UiText.Res(R.string.history_badge_ok), Tone.MINT)
        "error" -> BadgeUi(UiText.Res(R.string.history_badge_error), Tone.PEACH)
        "dry_run" -> BadgeUi(UiText.Res(R.string.history_badge_dry_run), Tone.SKY)
        "no_match" -> BadgeUi(UiText.Res(R.string.history_badge_no_match), Tone.CHIP)
        "skipped" -> BadgeUi(UiText.Res(R.string.history_badge_skipped), Tone.CHIP)
        "running" -> BadgeUi(UiText.Res(R.string.history_badge_running), Tone.LILAC)
        else -> BadgeUi(UiText.Raw(status), Tone.CHIP)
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
                if (mode != null) UiText.Res(R.string.history_suppressed_by_mode, mode) else UiText.Res(R.string.history_suppressed_by_current)
            },
            expanded = RunExpandedUi(
                eventLine = eventLine(run),
                actions = entries.map(::actionLine),
                error = run.error,
                skippedBy = run.skippedBy?.let { UiText.Res(R.string.history_skipped_by, titles[it] ?: it) },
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

    private fun eventLine(run: RunItem): UiText {
        val type: Any = run.event.str("type") ?: UiText.Res(R.string.history_event_default_type)
        val at = run.event.str("ts")?.let { runCatching { Instant.parse(it) }.getOrNull() } ?: run.ts
        return UiText.Res(R.string.history_event_line, type, times.longLabel(at))
    }

    private fun entries(run: RunItem): List<JsonObject> =
        ((run.result as? JsonObject)?.get("actions") as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()

    private fun actionLine(entry: JsonObject): ActionLineUi {
        val status = when {
            entry.bool("suppressed") -> UiText.Res(R.string.history_action_suppressed)
            else -> when (val s = entry.str("status")) {
                "ok" -> UiText.Res(R.string.history_action_done)
                "would_run" -> UiText.Res(R.string.history_action_would_run)
                "error" -> UiText.Res(R.string.history_action_failed)
                null -> UiText.Res(R.string.history_action_unknown)
                else -> UiText.Raw(s)
            }
        }
        return ActionLineUi(entry.str("action") ?: "?", status, entry.str("error"))
    }

    private fun JsonObject.str(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
    private fun JsonObject.bool(key: String): Boolean = (this[key] as? JsonPrimitive)?.booleanOrNull == true
}
