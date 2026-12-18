package es.secre.ui.history

import es.secre.R
import es.secre.ui.common.UiText
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ContextDto
import es.secre.core.api.ModeDef
import es.secre.core.api.RuleItem
import es.secre.core.api.RulesPage
import es.secre.core.api.RunItem
import es.secre.core.api.RunsPage
import es.secre.core.live.RefreshRegistration
import es.secre.ui.FakeRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class RunHistoryViewModelTest {
    private val clock = Clock.fixed(Instant.parse("2026-12-17T11:00:00Z"), ZoneOffset.UTC)

    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    data class Call(val rule: String?, val statuses: Set<String>?, val before: Long?, val limit: Int)

    private class FakeData : RunHistoryData {
        var runs: suspend (Call) -> RunsPage = { RunsPage() }
        var rules: suspend () -> RulesPage = { RulesPage() }
        var context: suspend () -> ContextDto = { ContextDto() }
        val calls = mutableListOf<Call>()
        override suspend fun runs(rule: String?, statuses: Set<String>?, before: Long?, limit: Int): RunsPage {
            val c = Call(rule, statuses, before, limit)
            calls += c
            return runs.invoke(c)
        }
        override suspend fun rules() = rules.invoke()
        override suspend fun context() = context.invoke()
    }

    private val registration = FakeRegistration()
    private var registered: Map<Topic, suspend () -> Unit> = emptyMap()

    private fun vm(data: FakeData, rule: String? = null) = RunHistoryViewModel(data, rule, clock) { loaders ->
        registered = loaders
        registration
    }

    private fun run(id: Long, rule: String = "a", ts: String = "2026-12-17T07:00:00Z", result: String? = null, status: String = "ok") = RunItem(
        id, rule, Instant.parse(ts), status, result = result?.let { Json.parseToJsonElement(it) },
        event = Json.parseToJsonElement("""{"type":"email.received"}""").jsonObject,
    )

    private fun page(range: LongProgression, next: Long?, rule: String = "a") = RunsPage(range.map { run(it, rule) }, next)

    private fun ids(vm: RunHistoryViewModel) = vm.state.value.groups.flatMap { g -> g.rows.map { it.id } }

    private fun ruleItem(id: String, title: String = "") = RuleItem(id, description = title)

    private fun fakePaged(total: Long = 70) = FakeData().apply {
        runs = { c ->
            val start = (c.before ?: (total + 1)) - 1
            val end = maxOf(start - c.limit + 1, 1)
            RunsPage((start downTo end).map { run(it) }, if (end > 1) end else null)
        }
    }

    @Test fun registersTheRunsTopicOnly() = runTest {
        vm(FakeData())
        assertEquals(setOf(Topic.RUNS), registered.keys)
    }

    @Test fun firstLoadUsesTheDefaultStatusesAndPageOf30() = runTest {
        val data = fakePaged()
        val vm = vm(data)
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        assertEquals(listOf(Call(null, setOf("ok", "error", "dry_run"), null, 30)), data.calls)
        assertEquals(30, ids(vm).size)
        assertFalse(vm.state.value.loading)
        assertFalse(vm.state.value.endReached)
        assertFalse(vm.state.value.empty)
    }

    @Test fun rulesAndContextLoadInParallelWithTheFirstPage() = runTest {
        val gates = List(3) { CompletableDeferred<Unit>() }
        val data = FakeData().apply {
            runs = { gates[0].await(); RunsPage() }
            rules = { gates[1].await(); RulesPage() }
            context = { gates[2].await(); ContextDto() }
        }
        vm(data)
        runCurrent()
        assertEquals(1, data.calls.size) // runs started while rules/context still wait
        gates.forEach { it.complete(Unit) }
        advanceUntilIdle()
    }

    @Test fun rowsUseRuleTitlesAndModeNames() = runTest {
        val data = FakeData().apply {
            runs = { RunsPage(listOf(run(1, "a", result = """{"actions":[{"action":"notify","status":"ok","suppressed":true,"suppressed_mode":"home"}]}"""))) }
            rules = { RulesPage(listOf(ruleItem("a", "Aviso VIP"))) }
            context = { ContextDto(modes = listOf(ModeDef("home", aliases = listOf("casa")))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        val row = vm.state.value.groups.single().rows.single()
        assertEquals("Aviso VIP", row.ruleTitle)
        assertEquals(UiText.Res(R.string.history_suppressed_by_mode, "casa"), row.suppressedLine)
    }

    @Test fun rulesOrContextFailuresAreNotFatal() = runTest {
        val data = fakePaged(3).apply {
            rules = { throw ApiException(ApiError.Unreachable) }
            context = { throw ApiException(ApiError.Unreachable) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(3, ids(vm).size)
        assertEquals("a", vm.state.value.groups.single().rows.first().ruleTitle)
    }

    @Test fun noRunsIsTheEmptyState() = runTest {
        val vm = vm(FakeData())
        advanceUntilIdle()
        assertTrue(vm.state.value.empty)
        assertTrue(vm.state.value.groups.isEmpty())
    }

    @Test fun lastPageMarksTheEnd() = runTest {
        val vm = vm(fakePaged(5))
        advanceUntilIdle()
        assertTrue(vm.state.value.endReached)
        assertFalse(vm.state.value.empty)
    }

    @Test fun firstLoadFailureShowsErrorAndRetryRecovers() = runTest {
        val data = FakeData().apply { runs = { throw ApiException(ApiError.NoNetwork) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.NoNetwork, vm.state.value.error)
        assertFalse(vm.state.value.empty)
        data.runs = { page(3L downTo 1L, null) }
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(3, ids(vm).size)
    }

    // --- pagination ----------------------------------------------------------------------------

    @Test fun loadMoreFollowsNextBeforeUntilTheEnd() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        vm.loadMore()
        advanceUntilIdle()
        assertEquals(Call(null, setOf("ok", "error", "dry_run"), 41, 30), data.calls.last())
        assertEquals(60, ids(vm).size)
        vm.loadMore()
        advanceUntilIdle()
        assertEquals(70, ids(vm).size)
        assertEquals((70L downTo 1L).toList(), ids(vm))
        assertTrue(vm.state.value.endReached)
        val calls = data.calls.size
        vm.loadMore()
        advanceUntilIdle()
        assertEquals(calls, data.calls.size)
    }

    @Test fun onlyOneLoadMoreRunsAtATime() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        val gate = CompletableDeferred<Unit>()
        val inner = data.runs
        data.runs = { gate.await(); inner(it) }
        vm.loadMore()
        vm.loadMore()
        runCurrent()
        assertTrue(vm.state.value.loadingMore)
        assertEquals(2, data.calls.size)
        gate.complete(Unit)
        advanceUntilIdle()
        assertFalse(vm.state.value.loadingMore)
        assertEquals(60, ids(vm).size)
    }

    @Test fun loadMoreFailureKeepsRowsEmitsAnEventAndCanBeRetried() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        val inner = data.runs
        data.runs = { throw ApiException(ApiError.Unreachable) }
        vm.loadMore()
        advanceUntilIdle()
        assertEquals(HistoryEvent.LoadMoreFailed(LoadError.Unreachable), vm.events.first())
        assertEquals(30, ids(vm).size)
        assertFalse(vm.state.value.loadingMore)
        assertTrue(vm.state.value.loadMoreFailed) // the screen shows a "Reintentar" footer
        data.runs = inner
        vm.loadMore()
        advanceUntilIdle()
        assertEquals(60, ids(vm).size)
        assertFalse(vm.state.value.loadMoreFailed)
    }

    // --- filters -------------------------------------------------------------------------------

    @Test fun routeRuleFiltersTheFirstLoadAndShowsItsTitle() = runTest {
        val data = fakePaged(3).apply { rules = { RulesPage(listOf(ruleItem("a", "Aviso VIP"))) } }
        val vm = vm(data, rule = "a")
        advanceUntilIdle()
        assertEquals("a", data.calls.first().rule)
        assertEquals("a", vm.state.value.rule)
        assertEquals("Aviso VIP", vm.state.value.ruleTitle)
    }

    @Test fun selectingARuleResetsAndReloadsFilteredAndClearingGoesBack() = runTest {
        val data = fakePaged(70).apply { rules = { RulesPage(listOf(ruleItem("a", "A"), ruleItem("b", "B"))) } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.toggleExpanded(70)
        vm.selectRule("b")
        advanceUntilIdle()
        assertEquals(Call("b", setOf("ok", "error", "dry_run"), null, 30), data.calls.last())
        assertEquals("B", vm.state.value.ruleTitle)
        assertTrue(vm.state.value.expanded.isEmpty())
        assertEquals(30, ids(vm).size)
        vm.selectRule(null)
        advanceUntilIdle()
        assertEquals(Call(null, setOf("ok", "error", "dry_run"), null, 30), data.calls.last())
        assertNull(vm.state.value.rule)
        assertNull(vm.state.value.ruleTitle)
    }

    @Test fun includeAllDropsTheStatusFilterAndReloads() = runTest {
        val data = fakePaged(5)
        val vm = vm(data)
        advanceUntilIdle()
        vm.setIncludeAll(true)
        advanceUntilIdle()
        assertEquals(Call(null, null, null, 30), data.calls.last())
        assertTrue(vm.state.value.includeAll)
        vm.loadMore() // at end: nothing
        vm.setIncludeAll(false)
        advanceUntilIdle()
        assertEquals(setOf("ok", "error", "dry_run"), data.calls.last().statuses)
    }

    @Test fun loadMoreKeepsTheActiveFilters() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectRule("b")
        vm.setIncludeAll(true)
        advanceUntilIdle()
        vm.loadMore()
        advanceUntilIdle()
        assertEquals("b", data.calls.last().rule)
        assertNull(data.calls.last().statuses)
        assertEquals(41L, data.calls.last().before)
    }

    @Test fun aLateResponseFromAnOldFilterIsDropped() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        val slow = CompletableDeferred<Unit>()
        val inner = data.runs
        data.runs = { c -> if (c.before != null) slow.await(); inner(c) }
        vm.loadMore()
        runCurrent()
        vm.selectRule("b")
        advanceUntilIdle()
        slow.complete(Unit)
        advanceUntilIdle()
        assertEquals(30, ids(vm).size)
        assertFalse(vm.state.value.loadingMore)
    }

    @Test fun pickerListsLoadedRulesWithTitleFallback() = runTest {
        val data = FakeData().apply { rules = { RulesPage(listOf(ruleItem("a", "A"), ruleItem("b"))) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(listOf(PickerRule("a", "A"), PickerRule("b", "b")), vm.state.value.pickerRules)
        vm.openPicker()
        assertTrue(vm.state.value.pickerOpen)
        vm.closePicker()
        assertFalse(vm.state.value.pickerOpen)
        vm.openPicker()
        vm.selectRule("a")
        assertFalse(vm.state.value.pickerOpen)
    }

    // --- expand and refresh --------------------------------------------------------------------

    @Test fun tappingARowExpandsAndCollapsesIt() = runTest {
        val vm = vm(fakePaged(3))
        advanceUntilIdle()
        vm.toggleExpanded(2)
        assertEquals(setOf(2L), vm.state.value.expanded)
        vm.toggleExpanded(3)
        assertEquals(setOf(2L, 3L), vm.state.value.expanded)
        vm.toggleExpanded(2)
        assertEquals(setOf(3L), vm.state.value.expanded)
    }

    @Test fun runsTopicPrependsNewRunsKeepingLoadedPages() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        vm.loadMore()
        advanceUntilIdle()
        data.runs = { c -> RunsPage((72L downTo 43L).map { run(it) }, 43) } // 2 new + 28 already known
        registered.getValue(Topic.RUNS)()
        assertEquals((72L downTo 11L).toList(), ids(vm))
        assertEquals(Call(null, setOf("ok", "error", "dry_run"), null, 30), data.calls.last())
        vm.loadMore() // still continues from the older cursor
        advanceUntilIdle()
        assertEquals(Call(null, setOf("ok", "error", "dry_run"), 11, 30), data.calls.last())
    }

    @Test fun refreshMergesByIdSoARunningRowCompletesAndAnOlderIdAppears() = runTest {
        val data = FakeData().apply {
            runs = { RunsPage(listOf(run(5), run(4), run(3, status = "running"), run(1))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(UiText.Res(R.string.history_badge_running), vm.state.value.groups.single().rows.first { it.id == 3L }.badge.label)
        // run 3 finished, and the slower run 2 (lower id) only now matches the default statuses
        data.runs = { RunsPage(listOf(run(5), run(4), run(3), run(2), run(1))) }
        registered.getValue(Topic.RUNS)()
        assertEquals(listOf(5L, 4L, 3L, 2L, 1L), ids(vm))
        assertEquals(UiText.Res(R.string.history_badge_ok), vm.state.value.groups.single().rows.first { it.id == 3L }.badge.label)
    }

    @Test fun refreshDropsLoadedRowsInsideTheFirstPageThatNoLongerMatch() = runTest {
        val data = FakeData().apply { runs = { RunsPage(listOf(run(5), run(4), run(3))) } }
        val vm = vm(data)
        advanceUntilIdle()
        data.runs = { RunsPage(listOf(run(5), run(3))) }
        registered.getValue(Topic.RUNS)()
        assertEquals(listOf(5L, 3L), ids(vm))
    }

    @Test fun refreshWithAGapReplacesTheList() = runTest {
        val data = fakePaged(70)
        val vm = vm(data)
        advanceUntilIdle()
        data.runs = { RunsPage((200L downTo 171L).map { run(it) }, 171) }
        registered.getValue(Topic.RUNS)()
        assertEquals((200L downTo 171L).toList(), ids(vm))
        assertFalse(vm.state.value.endReached)
    }

    @Test fun refreshKeepsFiltersAndNeverDuplicates() = runTest {
        val data = fakePaged(5)
        val vm = vm(data, rule = "a")
        advanceUntilIdle()
        registered.getValue(Topic.RUNS)()
        assertEquals("a", data.calls.last().rule)
        assertEquals(listOf(5L, 4L, 3L, 2L, 1L), ids(vm))
    }

    @Test fun refreshFailureRethrowsAndKeepsTheContent() = runTest {
        val data = fakePaged(5)
        val vm = vm(data)
        advanceUntilIdle()
        data.runs = { throw ApiException(ApiError.Unreachable) }
        var thrown = false
        try { registered.getValue(Topic.RUNS)() } catch (e: ApiException) { thrown = true }
        assertTrue(thrown)
        assertEquals(5, ids(vm).size)
        assertNull(vm.state.value.error)
    }

    @Test fun groupsComeFromThePresenter() = runTest {
        val data = FakeData().apply {
            runs = { RunsPage(listOf(run(2, ts = "2026-12-17T07:00:00Z"), run(1, ts = "2026-12-16T07:00:00Z"))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(listOf("Hoy", "Ayer"), vm.state.value.groups.map { it.label })
    }

    @Test fun forwardsVisibility() = runTest {
        val vm = vm(FakeData())
        vm.setVisible(true)
        assertEquals(true, registration.visible)
    }
}
