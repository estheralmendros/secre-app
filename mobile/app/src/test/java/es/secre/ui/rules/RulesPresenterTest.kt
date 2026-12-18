package es.secre.ui.rules

import es.secre.R
import es.secre.core.api.InvalidRule
import es.secre.core.api.LastRun
import es.secre.core.api.RuleItem
import es.secre.core.api.RunItem
import es.secre.domain.Tone
import es.secre.ui.common.UiText
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class RulesPresenterTest {
    // 2026-12-17 10:00 Madrid (CET = UTC+1)
    private val now = Instant.parse("2026-12-17T09:00:00Z")
    private val presenter = RulesPresenter(Clock.fixed(now, ZoneOffset.UTC))

    private fun rule(
        id: String = "r1",
        enabled: Boolean = true,
        valid: String = "email.received",
        description: String = "Aviso",
        dryRun: Boolean = false,
        lastRun: LastRun? = null,
        nextRun: Instant? = null,
    ) = RuleItem(id = id, description = description, enabled = enabled, dryRun = dryRun, `when` = valid, lastRun = lastRun, nextRun = nextRun)

    private fun last(status: String, minutesAgo: Long = 12) = LastRun(1, now.minusSeconds(minutesAgo * 60), status, status == "dry_run")

    private fun res(id: Int, vararg args: Any) = UiText.Res(id, *args)

    @Test fun subtitleCountsEnabledOverValid() {
        val rules = listOf(rule("a"), rule("b", enabled = false), rule("c"))
        assertEquals(UiText.Plural(R.plurals.rules_subtitle_active, 3, listOf(2, 3)), presenter.subtitle(rules))
    }

    @Test fun subtitleSingularAndNone() {
        assertEquals(UiText.Plural(R.plurals.rules_subtitle_active, 1, listOf(1, 1)), presenter.subtitle(listOf(rule())))
        assertEquals(res(R.string.rules_subtitle_none), presenter.subtitle(emptyList()))
    }

    @Test fun statusLinePerLastRun() {
        assertEquals(res(R.string.rules_status_last_ok, "hace 12 min"), presenter.statusLine(rule(lastRun = last("ok"))))
        assertEquals(res(R.string.rules_status_failed, "hace 12 min"), presenter.statusLine(rule(lastRun = last("error"))))
        assertEquals(res(R.string.rules_status_tested, "hace 12 min"), presenter.statusLine(rule(lastRun = last("dry_run"))))
        assertEquals(res(R.string.rules_status_running), presenter.statusLine(rule(lastRun = last("running"))))
        assertEquals(res(R.string.rules_status_never), presenter.statusLine(rule()))
    }

    @Test fun unknownStatusFallsBackToNeverRun() {
        assertEquals(res(R.string.rules_status_never), presenter.statusLine(rule(lastRun = last("weird"))))
    }

    @Test fun scheduleAppendsNextRunToday() {
        val r = rule(valid = "schedule", lastRun = last("ok"), nextRun = Instant.parse("2026-12-17T21:00:00Z"))
        assertEquals(
            res(R.string.rules_status_with_next, res(R.string.rules_status_last_ok, "hace 12 min"), res(R.string.rules_next_today), "22:00"),
            presenter.statusLine(r),
        )
    }

    @Test fun scheduleNextRunTomorrowAndLaterDate() {
        val never = res(R.string.rules_status_never)
        val tomorrow = rule(valid = "schedule", nextRun = Instant.parse("2026-12-18T07:00:00Z"))
        assertEquals(res(R.string.rules_status_with_next, never, res(R.string.rules_next_tomorrow), "8:00"), presenter.statusLine(tomorrow))
        val later = rule(valid = "schedule", nextRun = Instant.parse("2026-12-21T07:00:00Z"))
        assertEquals(res(R.string.rules_status_with_next, never, res(R.string.rules_next_date, "21 dic"), "8:00"), presenter.statusLine(later))
    }

    @Test fun nonScheduleIgnoresNextRun() {
        val r = rule(valid = "email.received", lastRun = last("ok"), nextRun = Instant.parse("2026-12-17T21:00:00Z"))
        assertEquals(res(R.string.rules_status_last_ok, "hace 12 min"), presenter.statusLine(r))
    }

    @Test fun disabledShowsDesactivadaEvenWithLastRun() {
        val r = rule(enabled = false, valid = "schedule", lastRun = last("ok"), nextRun = Instant.parse("2026-12-17T21:00:00Z"))
        assertEquals(res(R.string.rules_status_disabled), presenter.statusLine(r))
    }

    @Test fun cardUsesTriggerStyleAndTitleFallback() {
        val c = presenter.card(rule(id = "x", description = "", valid = "schedule", dryRun = true))
        assertEquals("x", c.title)
        assertEquals(Tone.SKY, c.tile.tone)
        assertTrue(c.dryRun)
        assertTrue(c.enabled)
    }

    @Test fun disabledCardTileIsChip() {
        val c = presenter.card(rule(enabled = false, valid = "email.received"))
        assertEquals(Tone.CHIP, c.tile.tone)
        assertFalse(c.enabled)
    }

    @Test fun invalidCardWithAndWithoutLine() {
        val with = presenter.invalid(InvalidRule(file = "contexto-viaje.yml", line = 4, error = "x"))
        assertEquals("contexto-viaje.yml", with.file)
        assertEquals(res(R.string.rules_invalid_at_line, 4), with.text)
        assertEquals(res(R.string.rules_invalid), presenter.invalid(InvalidRule(file = "a.yml")).text)
    }

    private fun run(id: Long, rule: String, minutesAgo: Long, actions: List<Pair<String, String>>, dry: Boolean = false, status: String = "ok") =
        RunItem(
            id = id, rule = rule, ts = now.minusSeconds(minutesAgo * 60), status = status, dryRun = dry,
            event = buildJsonObject { put("type", "x"); put("data", JsonObject(emptyMap())) },
            result = buildJsonObject {
                put(
                    "actions",
                    buildJsonArray {
                        actions.forEach { (a, s) ->
                            add(buildJsonObject { put("action", a); put("status", s); put("params", JsonObject(emptyMap())) })
                        }
                    },
                )
            },
        )

    @Test fun whyRowsTimeAndPhrase() {
        val runs = listOf(
            run(2, "r1", 30, listOf("context.clear_override" to "ok")),
            run(1, "r1", 60 * 24 * 3, listOf("context.clear_override" to "ok")),
        )
        val rows = presenter.why(runs, listOf(rule("r1", description = "Aviso")), emptyMap())
        assertEquals(2, rows.size)
        assertEquals("9:30", rows[0].time)
        assertEquals("Volví al modo automático", rows[0].phrase)
        assertEquals("lun", rows[1].time)
    }

    @Test fun whyRowsUseRuleTitleFallbackId() {
        val r = run(1, "r9", 5, emptyList(), status = "error")
        val rows = presenter.why(listOf(r), emptyList(), emptyMap())
        assertTrue(rows[0].phrase, rows[0].phrase.contains("r9"))
    }

    @Test fun whyRowsCappedAtTwo() {
        val runs = (1L..4L).map { run(it, "r1", it, listOf("context.clear_override" to "ok")) }
        assertEquals(2, presenter.why(runs, emptyList(), emptyMap()).size)
    }
}
