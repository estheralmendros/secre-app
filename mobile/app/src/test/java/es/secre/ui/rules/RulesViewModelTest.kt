package es.secre.ui.rules

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ContextDto
import es.secre.core.api.InvalidRule
import es.secre.core.api.ModeDef
import es.secre.core.api.RuleItem
import es.secre.core.api.RulesPage
import es.secre.core.api.RunItem
import es.secre.core.api.RunsPage
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class RulesViewModelTest {
    private val now = Instant.parse("2026-12-17T09:00:00Z")
    private val clock = Clock.fixed(now, ZoneOffset.UTC)

    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class FakeData : RulesData {
        var rules: suspend () -> RulesPage = { RulesPage() }
        var runs: suspend () -> RunsPage = { RunsPage() }
        var context: suspend () -> ContextDto = { ContextDto() }
        var toggle: suspend (String) -> RuleItem = { RuleItem(it) }
        val calls = mutableListOf<String>()
        override suspend fun rules(): RulesPage = rules.also { calls += "rules" }.invoke()
        override suspend fun runs(): RunsPage = runs.also { calls += "runs" }.invoke()
        override suspend fun context(): ContextDto = context.also { calls += "context" }.invoke()
        override suspend fun toggle(id: String): RuleItem = toggle.also { calls += "toggle:$id" }.invoke(id)
    }

    private class FakeRegistration : RefreshRegistration {
        var visible: Boolean? = null
        var closed = false
        override fun setVisible(visible: Boolean) { this.visible = visible }
        override suspend fun reloadNow(topics: Set<Topic>) {}
        override fun isStale(topic: Topic) = false
        override fun close() { closed = true }
    }

    private val registration = FakeRegistration()
    private var registered: Map<Topic, suspend () -> Unit> = emptyMap()

    private fun vm(data: FakeData) = RulesViewModel(data, clock) { loaders ->
        registered = loaders
        registration
    }

    private fun rule(id: String, enabled: Boolean = true) = RuleItem(id = id, description = "R $id", enabled = enabled, `when` = "email.received")

    private fun api(code: String, msg: String) = ApiException(ApiError.Conflict(code, msg, JsonObject(emptyMap())))

    private fun twoRules() = FakeData().apply { rules = { RulesPage(listOf(rule("a"), rule("b", enabled = false))) } }

    @Test fun loadsRulesRunsAndContextInParallel() = runTest {
        val gates = List(3) { CompletableDeferred<Unit>() }
        val data = FakeData().apply {
            rules = { gates[0].await(); RulesPage(listOf(rule("a"), rule("b", false)), listOf(InvalidRule("x.yml", line = 4))) }
            runs = { gates[1].await(); RunsPage() }
            context = { gates[2].await(); ContextDto(modes = listOf(ModeDef("work"))) }
        }
        val vm = vm(data)
        assertTrue(vm.state.value.loading)
        runCurrent()
        assertEquals(setOf("rules", "runs", "context"), data.calls.toSet())
        gates.forEach { it.complete(Unit) }
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertNull(s.error)
        assertEquals("1 de 2 activas", s.subtitle)
        assertEquals(listOf("a", "b"), s.cards.map { it.id })
        assertEquals(listOf("x.yml"), s.invalid.map { it.file })
        assertTrue(s.why.isEmpty())
    }

    @Test fun registersRulesAndRunsTopics() = runTest {
        vm(FakeData())
        assertEquals(setOf(Topic.RULES, Topic.RUNS), registered.keys)
    }

    @Test fun topicLoadersReloadOnlyTheirData() = runTest {
        val data = FakeData()
        vm(data)
        advanceUntilIdle()
        data.calls.clear()
        registered.getValue(Topic.RULES)()
        assertEquals(listOf("rules"), data.calls)
        data.calls.clear()
        registered.getValue(Topic.RUNS)()
        assertEquals(listOf("runs"), data.calls)
    }

    @Test fun contextFailureIsNotFatal() = runTest {
        val data = twoRules().apply { context = { throw ApiException(ApiError.Unreachable) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(2, vm.state.value.cards.size)
    }

    @Test fun firstLoadFailureShowsErrorThenRetry() = runTest {
        val data = FakeData().apply { rules = { throw ApiException(ApiError.NoNetwork) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.NoNetwork, vm.state.value.error)
        data.rules = { RulesPage(listOf(rule("a"))) }
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(1, vm.state.value.cards.size)
    }

    @Test fun laterReloadFailureKeepsContentAndThrows() = runTest {
        val data = twoRules()
        val vm = vm(data)
        advanceUntilIdle()
        data.rules = { throw ApiException(ApiError.NoNetwork) }
        var thrown = false
        try { registered.getValue(Topic.RULES)() } catch (e: ApiException) { thrown = true }
        assertTrue(thrown)
        assertEquals(2, vm.state.value.cards.size)
        assertNull(vm.state.value.error)
    }

    @Test fun toggleIsOptimisticThenReplacedByServerRule() = runTest {
        val gate = CompletableDeferred<RuleItem>()
        val data = twoRules().apply { toggle = { gate.await() } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.toggle("a")
        assertFalse(vm.state.value.cards.first { it.id == "a" }.enabled) // flipped before the response
        assertEquals("0 de 2 activas", vm.state.value.subtitle)
        runCurrent()
        gate.complete(RuleItem("a", description = "Server title", enabled = false, `when` = "email.received"))
        advanceUntilIdle()
        val a = vm.state.value.cards.first { it.id == "a" }
        assertEquals("Server title", a.title)
        assertFalse(a.enabled)
    }

    @Test fun toggleFailureRevertsAndEmitsServerMessage() = runTest {
        val data = twoRules().apply { toggle = { throw api("RULE_INVALID_FILE", "Corrige el fichero.") } }
        val vm = vm(data)
        advanceUntilIdle()
        val events = mutableListOf<RulesEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { events += it } }
        vm.toggle("a")
        advanceUntilIdle()
        assertTrue(vm.state.value.cards.first { it.id == "a" }.enabled)
        assertEquals("1 de 2 activas", vm.state.value.subtitle)
        assertEquals(listOf<RulesEvent>(RulesEvent.ToggleFailed(LoadError.Message("Corrige el fichero."))), events)
    }

    @Test fun toggleDuringInFlightIsIgnoredPerRule() = runTest {
        val gate = CompletableDeferred<RuleItem>()
        val data = twoRules().apply { toggle = { id -> if (id == "a") gate.await() else RuleItem(id, enabled = true, `when` = "x") } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.toggle("a")
        runCurrent()
        vm.toggle("a") // ignored: would flip back
        vm.toggle("b") // other rule is independent
        advanceUntilIdle()
        assertEquals(listOf("toggle:a", "toggle:b"), data.calls.filter { it.startsWith("toggle") })
        assertFalse(vm.state.value.cards.first { it.id == "a" }.enabled)
        gate.complete(RuleItem("a", enabled = false, `when` = "email.received"))
        advanceUntilIdle()
        assertFalse(vm.state.value.cards.first { it.id == "a" }.enabled)
    }

    @Test fun reloadDuringToggleKeepsOptimisticValue() = runTest {
        val gate = CompletableDeferred<RuleItem>()
        val data = twoRules().apply { toggle = { gate.await() } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.toggle("a")
        runCurrent()
        registered.getValue(Topic.RULES)() // server still says enabled
        assertFalse(vm.state.value.cards.first { it.id == "a" }.enabled)
        gate.complete(RuleItem("a", enabled = false, `when` = "email.received"))
        advanceUntilIdle()
    }

    @Test fun whyBoxUsesRuleTitlesAndModes() = runTest {
        val run = RunItem(
            id = 1, rule = "a", ts = now.minusSeconds(600), status = "ok",
            event = JsonObject(emptyMap()),
            result = kotlinx.serialization.json.Json.parseToJsonElement(
                """{"actions":[{"action":"context.set_mode","status":"ok","params":{"mode":"work"},"detail":{"changed":true}}]}""",
            ),
        )
        val data = twoRules().apply {
            runs = { RunsPage(listOf(run)) }
            context = { ContextDto(modes = listOf(ModeDef("work", aliases = listOf("trabajo")))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(listOf("9:50"), vm.state.value.why.map { it.time })
        assertEquals("Cambié al modo trabajo", vm.state.value.why.single().phrase)
    }

    @Test fun visibilityIsForwarded() = runTest {
        val vm = vm(FakeData())
        vm.setVisible(true)
        assertEquals(true, registration.visible)
    }
}
