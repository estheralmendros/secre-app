package es.secre.ui.history

import es.secre.R
import es.secre.core.api.RunItem
import es.secre.domain.Tone
import es.secre.ui.common.UiText
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RunHistoryPresenterTest {
    // Thursday 2026-12-17 12:00 Madrid
    private val clock = Clock.fixed(Instant.parse("2026-12-17T11:00:00Z"), ZoneOffset.UTC)
    private val p = RunHistoryPresenter(clock)
    private val titles = mapOf("vip" to "Aviso de correo VIP", "b" to "Otra")
    private val modes = mapOf("home" to "casa", "casa" to "casa")

    private fun json(s: String): JsonObject = Json.parseToJsonElement(s).jsonObject

    private fun run(
        id: Long = 1,
        rule: String = "vip",
        ts: String = "2026-12-17T07:12:00Z",
        status: String = "ok",
        dry: Boolean = false,
        late: Boolean = false,
        skippedBy: String? = null,
        error: String? = null,
        event: String = """{"type":"email.received","ts":"2026-12-17T07:11:58Z","data":{"from_name":"Ana Ruiz"}}""",
        result: String? = null,
    ) = RunItem(id, rule, Instant.parse(ts), status, dry, late, skippedBy, error, json(event), result?.let { Json.parseToJsonElement(it) })

    @Test fun badgesFollowTheStatusTable() {
        assertEquals(BadgeUi(UiText.Res(R.string.history_badge_ok), Tone.MINT), p.badge("ok"))
        assertEquals(BadgeUi(UiText.Res(R.string.history_badge_error), Tone.PEACH), p.badge("error"))
        assertEquals(BadgeUi(UiText.Res(R.string.history_badge_dry_run), Tone.SKY), p.badge("dry_run"))
        assertEquals(BadgeUi(UiText.Res(R.string.history_badge_no_match), Tone.CHIP), p.badge("no_match"))
        assertEquals(BadgeUi(UiText.Res(R.string.history_badge_skipped), Tone.CHIP), p.badge("skipped"))
        assertEquals(BadgeUi(UiText.Res(R.string.history_badge_running), Tone.LILAC), p.badge("running"))
        assertEquals(BadgeUi(UiText.Raw("raro"), Tone.CHIP), p.badge("raro"))
    }

    @Test fun rowShowsTimePhraseTitleAndBadge() {
        val row = p.row(
            run(result = """{"actions":[{"action":"notify","params":{"title":"Correo VIP: Ana Ruiz"},"status":"ok"}]}"""),
            titles, modes,
        )
        assertEquals("8:12", row.time)
        assertEquals("Te avisé: «Correo VIP: Ana Ruiz»", row.phrase)
        assertEquals("Aviso de correo VIP", row.ruleTitle)
        assertEquals(UiText.Res(R.string.history_badge_ok), row.badge.label)
        assertFalse(row.late)
        assertNull(row.suppressedLine)
    }

    @Test fun unknownRuleTitleFallsBackToTheId() {
        assertEquals("voice:abc", p.row(run(rule = "voice:abc"), titles, modes).ruleTitle)
    }

    @Test fun lateIsFlagged() {
        assertTrue(p.row(run(late = true), titles, modes).late)
    }

    @Test fun suppressedActionAddsTheModeLine() {
        val r = run(result = """{"actions":[{"action":"notify","status":"ok","suppressed":true,"suppressed_mode":"home"}]}""")
        assertEquals(UiText.Res(R.string.history_suppressed_by_mode, "casa"), p.row(r, titles, modes).suppressedLine)
    }

    @Test fun suppressedWithoutKnownModeKeepsTheRawId() {
        val r = run(result = """{"actions":[{"action":"notify","status":"ok","suppressed":true,"suppressed_mode":"sleep"}]}""")
        assertEquals(UiText.Res(R.string.history_suppressed_by_mode, "sleep"), p.row(r, titles, modes).suppressedLine)
    }

    @Test fun expandedShowsEventTypeAndTime() {
        val e = p.row(run(), titles, modes).expanded
        assertEquals(UiText.Res(R.string.history_event_line, "email.received", "jueves 17 dic 2026, 8:11"), e.eventLine)
    }

    @Test fun expandedActionStatusesUseResources() {
        val e = p.row(
            run(
                result = """{"actions":[
                  {"action":"notify","status":"ok"},
                  {"action":"email.archive","status":"would_run"},
                  {"action":"webhook","status":"error","error":"timeout after 10s"},
                  {"action":"notify","status":"ok","suppressed":true,"suppressed_mode":"home"}
                ]}""",
            ),
            titles, modes,
        ).expanded
        assertEquals(
            listOf(
                ActionLineUi("notify", UiText.Res(R.string.history_action_done), null),
                ActionLineUi("email.archive", UiText.Res(R.string.history_action_would_run), null),
                ActionLineUi("webhook", UiText.Res(R.string.history_action_failed), "timeout after 10s"),
                ActionLineUi("notify", UiText.Res(R.string.history_action_suppressed), null),
            ),
            e.actions,
        )
    }

    @Test fun expandedCarriesTheRunErrorAndSkippedBy() {
        val e = p.row(run(status = "skipped", skippedBy = "b", error = "boom"), titles, modes).expanded
        assertEquals("boom", e.error)
        assertEquals(UiText.Res(R.string.history_skipped_by, "Otra"), e.skippedBy)
        assertEquals(emptyList<ActionLineUi>(), e.actions)
    }

    @Test fun skippedByWithUnknownRuleUsesTheId() {
        assertEquals(UiText.Res(R.string.history_skipped_by, "zzz"), p.row(run(status = "skipped", skippedBy = "zzz"), titles, modes).expanded.skippedBy)
    }

    @Test fun groupsRunsByMadridDayKeepingOrder() {
        val groups = p.groups(
            listOf(
                run(1, ts = "2026-12-17T07:12:00Z"),
                run(2, ts = "2026-12-17T06:00:00Z"),
                run(3, ts = "2026-12-16T22:30:00Z"), // 23:30 Madrid, yesterday
                run(4, ts = "2026-12-14T10:00:00Z"),
                run(5, ts = "2026-12-14T09:00:00Z"),
            ),
            titles, modes,
        )
        assertEquals(listOf("Hoy", "Ayer", "lunes 14 dic"), groups.map { it.label })
        assertEquals(listOf(listOf(1L, 2L), listOf(3L), listOf(4L, 5L)), groups.map { g -> g.rows.map { it.id } })
    }

    @Test fun groupsAreEmptyForNoRuns() {
        assertTrue(p.groups(emptyList(), titles, modes).isEmpty())
    }
}
