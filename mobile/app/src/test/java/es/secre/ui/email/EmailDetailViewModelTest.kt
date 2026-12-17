package es.secre.ui.email

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.EmailDetail
import es.secre.core.api.EmailFull
import es.secre.core.api.ListChangeResult
import es.secre.core.api.ListMatch
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.core.time.ClockTimes
import es.secre.ui.common.LoadError
import es.secre.ui.inbox.InboxEvent
import es.secre.ui.inbox.QuickActions
import es.secre.ui.inbox.QuickData
import es.secre.ui.inbox.QuickKind
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class EmailDetailViewModelTest {
    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class FakeData : QuickData {
        var email = EmailFull(812, fromAddr = "ana@ruiz.es", fromName = "Ana Ruiz", subject = "Hola", reason = "default")
        var match = ListMatch()
        var failDetail: ApiError? = null
        var failChange: ApiError? = null
        var detailCalls = 0
        val changes = mutableListOf<QuickActions.ListChange>()

        override suspend fun detail(id: Long): EmailDetail {
            detailCalls++
            failDetail?.let { throw ApiException(it) }
            return EmailDetail(email, match)
        }

        override suspend fun change(change: QuickActions.ListChange): ListChangeResult {
            changes += change
            failChange?.let { throw ApiException(it) }
            // The server now matches: VIP added -> match.vip has the address, and so on.
            if (change.list == "vip") match = match.copy(vip = (match.vip + change.add) - change.remove.toSet())
            if (change.list == "muted") match = match.copy(muted = (match.muted + change.add) - change.remove.toSet())
            return ListChangeResult(change.list, emptyList(), change.add, change.remove)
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
    private val times = ClockTimes(Clock.fixed(Instant.parse("2026-12-17T10:00:00Z"), ZoneOffset.UTC))

    private fun vm(data: FakeData) = EmailDetailViewModel(812, data, times, "(sin asunto)") { loaders ->
        registered = loaders
        registration
    }

    @Test fun loadsTheDetailAndBuildsRows() = runTest {
        val data = FakeData()
        val vm = vm(data)
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertEquals("Ana Ruiz", s.model?.sender)
        assertEquals(listOf(QuickKind.VIP_ADD, QuickKind.MUTE_ADDRESS, QuickKind.MUTE_DOMAIN), s.quick?.rows?.map { it.kind })
    }

    @Test fun notFoundShowsTheRetentionState() = runTest {
        val data = FakeData().apply { failDetail = ApiError.NotFound("nope") }
        val vm = vm(data)
        advanceUntilIdle()
        assertTrue(vm.state.value.notFound)
        assertNull(vm.state.value.model)
        assertNull(vm.state.value.error)
    }

    @Test fun otherFailuresShowAnErrorAndRetryRecovers() = runTest {
        val data = FakeData().apply { failDetail = ApiError.Unreachable }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Unreachable, vm.state.value.error)
        data.failDetail = null
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertNotNull(vm.state.value.model)
    }

    @Test fun actionSendsTheQuickRequestThenRefetches() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.onAction(QuickKind.VIP_ADD)
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("vip", listOf("ana@ruiz.es"), emptyList())), data.changes)
        assertEquals(2, data.detailCalls)
        assertEquals(QuickKind.VIP_REMOVE, vm.state.value.quick?.rows?.first()?.kind)
        val event = vm.events.first() as InboxEvent.Done
        assertEquals(QuickActions.ListChange("vip", emptyList(), listOf("ana@ruiz.es")), event.undo)
    }

    @Test fun undoSendsTheInverseAndRefetches() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.onAction(QuickKind.VIP_ADD)
        advanceUntilIdle()
        val undo = (vm.events.first() as InboxEvent.Done).undo!!
        vm.undo(undo)
        advanceUntilIdle()
        assertEquals(undo, data.changes.last())
        assertEquals(3, data.detailCalls)
        assertEquals(QuickKind.VIP_ADD, vm.state.value.quick?.rows?.first()?.kind)
        assertEquals(InboxEvent.Undone, vm.events.first())
    }

    @Test fun publicDomainAsksBeforeMuting() = runTest {
        val data = FakeData().apply { email = email.copy(fromAddr = "ana@gmail.com") }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onAction(QuickKind.MUTE_DOMAIN)
        advanceUntilIdle()
        assertTrue(data.changes.isEmpty())
        assertEquals("gmail.com", vm.state.value.confirmDomain)
        vm.cancelDomainMute()
        assertNull(vm.state.value.confirmDomain)
        vm.onAction(QuickKind.MUTE_DOMAIN)
        vm.confirmDomainMute()
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("muted", listOf("gmail.com"), emptyList())), data.changes)
        assertNull(vm.state.value.confirmDomain)
    }

    @Test fun failedActionKeepsTheScreenAndEmitsAnError() = runTest {
        val data = FakeData().apply { failChange = ApiError.Unreachable }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onAction(QuickKind.VIP_ADD)
        advanceUntilIdle()
        assertEquals(1, data.detailCalls)
        assertNotNull(vm.state.value.model)
        assertEquals(InboxEvent.Failed(LoadError.Unreachable), vm.events.first())
    }

    @Test fun topicRefetchKeepsContentWhenItFails() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        data.email = data.email.copy(subject = "Nuevo")
        registered.getValue(Topic.INBOX)()
        assertEquals("Nuevo", vm.state.value.model?.subject)
        data.failDetail = ApiError.Unreachable
        try {
            registered.getValue(Topic.LISTS)()
            error("should throw")
        } catch (_: ApiException) {
        }
        assertEquals("Nuevo", vm.state.value.model?.subject)
        assertNull(vm.state.value.error)
    }

    @Test fun topicRefetchNotFoundMarksGone() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        data.failDetail = ApiError.NotFound("x")
        registered.getValue(Topic.INBOX)()
        assertTrue(vm.state.value.notFound)
    }

    @Test fun visibilityAndRelease() = runTest {
        val vm = vm(FakeData())
        vm.setVisible(true)
        assertEquals(true, registration.visible)
        vm.release()
        assertTrue(registration.closed)
    }
}
