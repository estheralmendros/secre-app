package es.secre.ui.rules

import es.secre.core.api.InvalidRule
import es.secre.core.api.RuleItem
import es.secre.core.api.RunItem
import es.secre.core.time.ClockTimes
import es.secre.core.time.RelativeTime
import es.secre.domain.RunPhraser
import es.secre.domain.TriggerStyle
import java.time.Clock

/** One valid rule card. [description] is the single TalkBack reading of the whole card. */
data class RuleCardUi(
    val id: String,
    val title: String,
    val tile: TriggerStyle.Style,
    val statusLine: String,
    val enabled: Boolean,
    val dryRun: Boolean,
    val description: String,
)

data class InvalidCardUi(val file: String, val text: String, val source: String)

data class WhyRowUi(val id: Long, val time: String, val phrase: String)

/** Pure text and models of Reglas (prd3 section 5). Spanish copy lives here like in the other presenters. */
class RulesPresenter(clock: Clock) {
    private val times = ClockTimes(clock)
    private val relative = RelativeTime(clock)

    fun subtitle(rules: List<RuleItem>): String = when {
        rules.isEmpty() -> "Ninguna regla"
        else -> "${rules.count { it.enabled }} de ${rules.size} ${if (rules.size == 1) "activa" else "activas"}"
    }

    fun statusLine(rule: RuleItem): String {
        if (!rule.enabled) return "Desactivada"
        val last = rule.lastRun
        val base = when (last?.status) {
            "ok" -> "Última vez ${relative.relative(last.ts)}"
            "error" -> "Falló ${relative.relative(last.ts)}"
            "dry_run" -> "Probada ${relative.relative(last.ts)}"
            "running" -> "Ejecutándose ahora"
            else -> "Aún no se ha ejecutado"
        }
        val next = rule.nextRun
        if (rule.`when` != "schedule" || next == null) return base
        return "$base · próxima ${nextDay(next)} a las ${times.hm(next)}"
    }

    /** `hoy`, `mañana`, else `el 21 dic` (mid-sentence form of [ClockTimes.dayLabel]). */
    private fun nextDay(next: java.time.Instant): String {
        val label = times.dayLabel(next)
        return if (label == "Hoy" || label == "Mañana") label.lowercase() else "el $label"
    }

    fun card(rule: RuleItem): RuleCardUi {
        val title = rule.description.ifBlank { rule.id }
        val style = TriggerStyle.of(rule.`when`).let {
            if (rule.enabled) it else it.copy(tone = es.secre.domain.Tone.CHIP)
        }
        val status = statusLine(rule)
        return RuleCardUi(
            id = rule.id,
            title = title,
            tile = style,
            statusLine = status,
            enabled = rule.enabled,
            dryRun = rule.dryRun,
            description = listOfNotNull(title, status, "En prueba".takeIf { rule.dryRun }).joinToString(". "),
        )
    }

    fun invalid(invalid: InvalidRule): InvalidCardUi = InvalidCardUi(
        file = invalid.file,
        text = invalid.line?.let { "No he podido cargarla (línea $it)" } ?: "No he podido cargarla",
        source = invalid.source,
    )

    fun why(runs: List<RunItem>, rules: List<RuleItem>, modes: Map<String, String>): List<WhyRowUi> {
        val titles = rules.associate { it.id to it.description.ifBlank { it.id } }
        return runs.take(WHY_LIMIT).map { WhyRowUi(it.id, times.cardTime(it.ts), RunPhraser.phrase(it, titles, modes)) }
    }

    companion object {
        const val WHY_LIMIT = 2
    }
}
