package es.secre.ui.today

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.CalendarEvent
import es.secre.core.api.CalendarNext
import es.secre.core.api.CalendarToday
import es.secre.core.api.ContextDto
import es.secre.core.api.EmailItem
import es.secre.core.api.InboxPage
import es.secre.core.api.RelatedEmail
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.domain.TodaySummary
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
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class TodayViewModelTest {
    private val now = Instant.parse("2026-12-17T09:00:00Z")
    private val clock = Clock.fixed(now, ZoneOffset.UTC)

    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class FakeData : TodayData {
        var next: suspend () -> CalendarNext = { CalendarNext() }
        var today: suspend () -> CalendarToday = { CalendarToday() }
        var vip: suspend () -> InboxPage = { InboxPage() }
        var context: suspend () -> ContextDto = { ContextDto() }
        val calls = mutableListOf<String>()
        override suspend fun next(): CalendarNext = next.also { calls += "next" }.invoke()
        override suspend fun today(): CalendarToday = today.also { calls += "today" }.invoke()
        override suspend fun vip(): InboxPage = vip.also { calls += "vip" }.invoke()
        override suspend fun context(): ContextDto = context.also { calls += "context" }.invoke()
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
    private val memory = RelatedMemory()

    private fun vm(data: FakeData) = TodayViewModel(data, clock, memory) { loaders ->
        registered = loaders
        registration
    }

    private fun event(id: String = "e1", start: String = "2026-12-17T09:30:00Z", title: String = "Revisión") =
        CalendarEvent(eventId = id, title = title, start = Instant.parse(start), end = Instant.parse("2026-12-17T18:00:00Z"), startsInMinutes = 30)

    private fun email(id: Long, ago: Long) = EmailItem(id = id, fromAddr = "a@x.com", subject = "S$id", level = "vip", receivedAt = now.minusSeconds(ago))

    private fun conflict(code: String) = ApiException(ApiError.Conflict(code, "msg", JsonObject(emptyMap())))

    @Test fun startsInLoadingThenLoadsEverythingInParallel() = runTest {
        val gates = List(4) { CompletableDeferred<Unit>() }
        val data = FakeData().apply {
            next = { gates[0].await(); CalendarNext(event()) }
            today = { gates[1].await(); CalendarToday() }
            vip = { gates[2].await(); InboxPage(listOf(email(1, 60))) }
            context = { gates[3].await(); ContextDto() }
        }
        val vm = vm(data)
        assertTrue(vm.state.value.loading)
        runCurrent()
        assertEquals(setOf("next", "today", "vip", "context"), data.calls.toSet()) // all started before any finished
        assertTrue(vm.state.value.loading)
        gates.forEach { it.complete(Unit) }
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertNull(s.error)
        assertNotNull(s.hero)
        assertEquals(1, s.vip.size)
    }

    @Test fun registersOneRegistrationForThreeTopics() = runTest {
        vm(FakeData())
        assertEquals(setOf(Topic.INBOX, Topic.CALENDAR, Topic.CONTEXT), registered.keys)
    }

    @Test fun topicLoadersReloadOnlyTheirData() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        data.calls.clear()
        registered.getValue(Topic.CALENDAR)()
        assertEquals(setOf("next", "today"), data.calls.toSet())
        data.calls.clear()
        registered.getValue(Topic.INBOX)()
        assertEquals(listOf("vip"), data.calls)
        data.calls.clear()
        registered.getValue(Topic.CONTEXT)()
        assertEquals(listOf("context"), data.calls)
        assertFalse(vm.state.value.loading)
    }

    @Test fun visibilityIsForwarded() = runTest {
        val vm = vm(FakeData())
        vm.setVisible(true)
        assertEquals(true, registration.visible)
    }

    @Test fun calendarDisabledOnNextIsNotAnError() = runTest {
        val data = FakeData().apply { next = { throw conflict("CALENDAR_DISABLED") } }
        val vm = vm(data)
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertNull(s.error)
        assertFalse(s.calendarEnabled)
        assertNull(s.hero)
        assertNull(s.freeSlot)
        assertNull(s.nextEvent)
        assertEquals(TodaySummary.segments(now, null, false, 0, false), s.summary)
    }

    @Test fun calendarDisabledOnTodayAloneAlsoDisables() = runTest {
        val data = FakeData().apply {
            next = { CalendarNext(event()) }
            today = { throw conflict("CALENDAR_DISABLED") }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertFalse(vm.state.value.calendarEnabled)
        assertNull(vm.state.value.hero)
        assertNull(vm.state.value.error)
    }

    @Test fun otherConflictIsAnError() = runTest {
        val data = FakeData().apply { next = { throw conflict("SOMETHING") } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Message("msg"), vm.state.value.error)
    }

    @Test fun firstLoadFailureShowsServerMessageThenRetryRecovers() = runTest {
        var fail = true
        val data = FakeData().apply {
            vip = { if (fail) throw ApiException(ApiError.Busy("Ocupado")) else InboxPage(listOf(email(1, 60))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Message("Ocupado"), vm.state.value.error)
        assertFalse(vm.state.value.loading)
        fail = false
        vm.retry()
        assertTrue(vm.state.value.loading)
        assertNull(vm.state.value.error)
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(1, vm.state.value.vip.size)
    }

    @Test fun transportErrorsMapToTypedErrors() = runTest {
        val data = FakeData().apply { context = { throw ApiException(ApiError.Unreachable) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Unreachable, vm.state.value.error)
    }

    @Test fun laterFailureKeepsLastContentAndRethrowsForTheCoordinator() = runTest {
        val data = FakeData().apply { next = { CalendarNext(event()) } }
        val vm = vm(data)
        advanceUntilIdle()
        data.next = { throw ApiException(ApiError.NoNetwork) }
        var thrown: ApiException? = null
        try {
            registered.getValue(Topic.CALENDAR)()
        } catch (e: ApiException) {
            thrown = e
        }
        assertNotNull(thrown)
        assertNotNull(vm.state.value.hero)
        assertNull(vm.state.value.error)
    }

    @Test fun vipWithinTwentyFourHoursFeedsSummaryAndRows() = runTest {
        val data = FakeData().apply {
            vip = { InboxPage(listOf(email(1, 60), email(2, 3600), email(3, 90_000))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(TodaySummary.segments(now, CalendarNext(), true, 2, false), vm.state.value.summary)
        assertEquals(listOf(1L, 2L), vm.state.value.vip.map { it.id })
    }

    @Test fun vipCapWhenAllTwentyAreRecent() = runTest {
        val data = FakeData().apply { vip = { InboxPage((1L..20L).map { email(it, it * 60) }) } }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(TodaySummary.segments(now, CalendarNext(), true, 20, true), vm.state.value.summary)
        assertEquals(2, vm.state.value.vip.size)
    }

    @Test fun miniCardsComeFromTodayAndSkipTheHero() = runTest {
        val data = FakeData().apply {
            next = { CalendarNext(event("hero", "2026-12-17T09:30:00Z")) }
            today = {
                CalendarToday(
                    events = listOf(event("hero", "2026-12-17T09:30:00Z", "Hero"), event("b", "2026-12-17T12:00:00Z", "Comida")),
                    freeSlots = listOf(es.secre.core.api.FreeSlot(Instant.parse("2026-12-17T10:00:00Z"), Instant.parse("2026-12-17T11:00:00Z"), minutes = 60)),
                )
            }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals("Comida", vm.state.value.nextEvent!!.title)
        assertEquals("1 h", vm.state.value.freeSlot!!.duration)
    }

    @Test fun relatedMemoryHoldsLastNextResponse() = runTest {
        assertNull(memory.state.value)
        val related = listOf(RelatedEmail(7, fromAddr = "x@y.com", subject = "Re: algo"))
        val data = FakeData().apply { next = { CalendarNext(event(title = "Trimestral"), related) } }
        vm(data)
        advanceUntilIdle()
        val snap = memory.state.value!!
        assertEquals("Trimestral", snap.meetingTitle)
        assertEquals(related, snap.items)
    }

    @Test fun relatedMemoryIsClearedWhenThereIsNoMeeting() = runTest {
        val data = FakeData().apply { next = { CalendarNext(event(), listOf(RelatedEmail(1))) } }
        vm(data)
        advanceUntilIdle()
        data.next = { CalendarNext() }
        registered.getValue(Topic.CALENDAR)()
        assertNull(memory.state.value)
    }
}
