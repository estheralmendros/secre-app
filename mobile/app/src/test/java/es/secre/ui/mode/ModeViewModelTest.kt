package es.secre.ui.mode

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ContextDto
import es.secre.core.api.ContextMode
import es.secre.core.api.ContextRow
import es.secre.core.api.ModeDef
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.flow.first
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ModeViewModelTest {
    private val now = Instant.parse("2026-12-17T09:00:00Z") // 10:00 Madrid
    private val clock = Clock.fixed(now, ZoneOffset.UTC)

    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private val modes = listOf(
        ModeDef("casa", "min"),
        ModeDef("trabajo", "default", listOf("trabajo")),
        ModeDef("no-molestar", "high", listOf("no molestar")),
    )

    private fun ctx(value: String? = "trabajo", source: String = "auto", override: ContextRow? = null, auto: ContextRow? = null, capped: Boolean = false) =
        ContextDto(mode = ContextMode(value = value, source = source, override = override, auto = auto), modes = modes, capped = capped)

    private class FakeData : ModeData {
        var context: suspend () -> ContextDto = { ContextDto() }
        var set: suspend (String, Instant?) -> ContextDto = { _, _ -> ContextDto() }
        var clear: suspend () -> ContextDto = { ContextDto() }
        val sets = mutableListOf<Pair<String, Instant?>>()
        var clears = 0
        override suspend fun context() = context.invoke()
        override suspend fun setMode(mode: String, until: Instant?): ContextDto {
            sets += mode to until
            return set(mode, until)
        }
        override suspend fun clearMode(): ContextDto {
            clears++
            return clear()
        }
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

    private fun vm(data: FakeData) = ModeViewModel(data, clock) { loaders ->
        registered = loaders
        registration
    }

    private fun validation(msg: String) = ApiException(ApiError.Validation(msg, mapOf("mode" to msg)))

    @Test fun loadsAndPreselectsCurrentMode() = runTest {
        val data = FakeData().apply { context = { ctx() } }
        val vm = vm(data)
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertEquals(listOf("casa", "trabajo", "no-molestar"), s.rows.map { it.id })
        assertEquals("trabajo", s.selected)
        assertEquals(ModeDuration.HOUR_1, s.duration)
        assertEquals(ModeHeaderKind.AUTO, s.header.kind)
        assertFalse(s.canClear)
        assertTrue(s.canApply)
    }

    @Test fun emptyModesDisablesApply() = runTest {
        val data = FakeData().apply { context = { ContextDto() } }
        val vm = vm(data)
        advanceUntilIdle()
        assertTrue(vm.state.value.rows.isEmpty())
        assertFalse(vm.state.value.canApply)
    }

    @Test fun firstLoadFailureShowsError() = runTest {
        val data = FakeData().apply { context = { throw ApiException(ApiError.Unreachable) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Unreachable, vm.state.value.error)
        assertFalse(vm.state.value.loading)
    }

    @Test fun applySendsModeAndUntil() = runTest {
        val data = FakeData().apply {
            context = { ctx() }
            set = { m, _ -> ctx(value = m, source = "manual", override = ContextRow(m, until = Instant.parse("2026-12-17T10:00:00Z"))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.select("no-molestar")
        vm.selectDuration(ModeDuration.HOURS_2)
        vm.apply()
        advanceUntilIdle()
        assertEquals(listOf("no-molestar" to Instant.parse("2026-12-17T11:00:00Z")), data.sets)
        assertEquals(ModeEvent.Applied(capped = false), vm.events.first())
        assertEquals(ModeHeaderKind.MANUAL, vm.state.value.header.kind)
        assertTrue(vm.state.value.canClear)
    }

    @Test fun maxDurationSendsNullUntilAndCappedIsReported() = runTest {
        val data = FakeData().apply {
            context = { ctx() }
            set = { m, _ -> ctx(value = m, source = "manual", override = ContextRow(m), capped = true) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectDuration(ModeDuration.MAX)
        vm.apply()
        advanceUntilIdle()
        assertEquals(listOf("trabajo" to null), data.sets)
        assertEquals(ModeEvent.Applied(capped = true), vm.events.first())
    }

    @Test fun tomorrowSendsNextEight() = runTest {
        val data = FakeData().apply { context = { ctx() }; set = { _, _ -> ctx() } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectDuration(ModeDuration.TOMORROW)
        vm.apply()
        advanceUntilIdle()
        assertEquals(Instant.parse("2026-12-18T07:00:00Z"), data.sets.single().second)
    }

    @Test fun server422MessageIsShownAndSheetStaysOpen() = runTest {
        val data = FakeData().apply { context = { ctx() }; set = { _, _ -> throw validation("No conozco el modo «x».") } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.apply()
        advanceUntilIdle()
        assertEquals(LoadError.Message("No conozco el modo «x»."), vm.state.value.applyError)
        assertFalse(vm.state.value.applying)
        vm.select("casa")
        assertNull(vm.state.value.applyError)
    }

    @Test fun clearOverrideCallsDeleteAndFlagsClosed() = runTest {
        val manual = ctx("no-molestar", "manual", override = ContextRow("no-molestar"), auto = ContextRow("casa"))
        val data = FakeData().apply { context = { manual }; clear = { ctx("casa") } }
        val vm = vm(data)
        advanceUntilIdle()
        assertTrue(vm.state.value.canClear)
        vm.clear()
        advanceUntilIdle()
        assertEquals(1, data.clears)
        assertEquals(ModeEvent.Cleared, vm.events.first())
        assertFalse(vm.state.value.canClear)
    }

    @Test fun doubleApplyIsIgnoredWhileInFlight() = runTest {
        val gate = kotlinx.coroutines.CompletableDeferred<Unit>()
        val data = FakeData().apply { context = { ctx() }; set = { _, _ -> gate.await(); ctx() } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.apply()
        vm.apply()
        advanceUntilIdle()
        assertEquals(1, data.sets.size)
        gate.complete(Unit)
        advanceUntilIdle()
    }

    @Test fun contextTopicReloadsAndKeepsSelection() = runTest {
        var current = ctx()
        val data = FakeData().apply { context = { current } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.select("casa")
        current = ctx("no-molestar", "manual", override = ContextRow("no-molestar"))
        registered.getValue(Topic.CONTEXT).invoke()
        assertEquals("casa", vm.state.value.selected)
        assertEquals(ModeHeaderKind.MANUAL, vm.state.value.header.kind)
    }

    @Test fun closeReleasesRegistration() = runTest {
        val vm = vm(FakeData().apply { context = { ctx() } })
        vm.setVisible(true)
        assertEquals(true, registration.visible)
        vm.release()
        assertTrue(registration.closed)
    }
}
