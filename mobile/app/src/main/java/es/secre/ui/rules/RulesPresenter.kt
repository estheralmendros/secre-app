package es.secre.ui.rules

import es.secre.R
import es.secre.core.api.InvalidRule
import es.secre.core.api.RuleItem
import es.secre.core.api.RunItem
import es.secre.core.time.ClockTimes
import es.secre.core.time.RelativeTime
import es.secre.domain.RunPhraser
import es.secre.domain.TriggerStyle
import es.secre.ui.common.UiText
import java.time.Clock

/** One valid rule card. the screen builds the single TalkBack reading of the whole card. */
data class RuleCardUi(
    val id: String,
    val title: String,
    val tile: TriggerStyle.Style,
    val statusLine: UiText,
    val enabled: Boolean,
    val dryRun: Boolean,
)

data class InvalidCardUi(val file: String, val text: UiText, val source: String)

data class WhyRowUi(val id: Long, val time: String, val phrase: String)

/** Pure text and models of Reglas (prd3 section 5). Copy is returned as [UiText] (resource ids + args). */
class RulesPresenter(clock: Clock) {
    private val times = ClockTimes(clock)
    private val relative = RelativeTime(clock)

    fun subtitle(rules: List<RuleItem>): UiText =
        if (rules.isEmpty()) {
            UiText.Res(R.string.rules_subtitle_none)
        } else {
            UiText.Plural(R.plurals.rules_subtitle_active, rules.size, listOf(rules.count { it.enabled }, rules.size))
        }

    fun statusLine(rule: RuleItem): UiText {
        if (!rule.enabled) return UiText.Res(R.string.rules_status_disabled)
        val last = rule.lastRun
        val base = when (last?.status) {
            "ok" -> UiText.Res(R.string.rules_status_last_ok, relative.relative(last.ts))
            "error" -> UiText.Res(R.string.rules_status_failed, relative.relative(last.ts))
            "dry_run" -> UiText.Res(R.string.rules_status_tested, relative.relative(last.ts))
            "running" -> UiText.Res(R.string.rules_status_running)
            else -> UiText.Res(R.string.rules_status_never)
        }
        val next = rule.nextRun
        if (rule.`when` != "schedule" || next == null) return base
        return UiText.Res(R.string.rules_status_with_next, base, nextDay(next), times.hm(next))
    }

    /** `hoy`, `mañana`, else `el 21 dic` (mid-sentence form of [ClockTimes.dayLabel]). */
    private fun nextDay(next: java.time.Instant): UiText = when (val label = times.dayLabel(next)) {
        "Hoy" -> UiText.Res(R.string.rules_next_today)
        "Mañana" -> UiText.Res(R.string.rules_next_tomorrow)
        else -> UiText.Res(R.string.rules_next_date, label)
    }

    fun card(rule: RuleItem): RuleCardUi {
        val style = TriggerStyle.of(rule.`when`).let {
            if (rule.enabled) it else it.copy(tone = es.secre.domain.Tone.CHIP)
        }
        return RuleCardUi(
            id = rule.id,
            title = rule.description.ifBlank { rule.id },
            tile = style,
            statusLine = statusLine(rule),
            enabled = rule.enabled,
            dryRun = rule.dryRun,
        )
    }

    fun invalid(invalid: InvalidRule): InvalidCardUi = InvalidCardUi(
        file = invalid.file,
        text = invalid.line?.let { UiText.Res(R.string.rules_invalid_at_line, it) } ?: UiText.Res(R.string.rules_invalid),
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
