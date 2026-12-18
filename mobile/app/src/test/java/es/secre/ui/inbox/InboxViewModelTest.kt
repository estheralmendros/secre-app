package es.secre.ui.inbox

import androidx.lifecycle.SavedStateHandle
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.EmailDetail
import es.secre.core.api.EmailFull
import es.secre.core.api.EmailItem
import es.secre.core.api.InboxPage
import es.secre.core.api.Level
import es.secre.core.api.LevelCounts
import es.secre.core.api.ListChangeResult
import es.secre.core.api.ListMatch
import es.secre.core.live.RefreshRegistration
import es.secre.ui.FakeRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.UnconfinedTestDispatcher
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
class InboxViewModelTest {
    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class FakeData : InboxData {
        var page: suspend (Level, Long?) -> InboxPage = { _, _ -> InboxPage() }
        var detail: suspend (Long) -> EmailDetail = { id -> EmailDetail(EmailFull(id, fromAddr = "ana@ruiz.es", reason = "vip"), ListMatch()) }
        var change: suspend (QuickActions.ListChange) -> ListChangeResult = { c -> ListChangeResult(c.list, c.add, c.add, c.remove) }
        val pageCalls = mutableListOf<Pair<Level, Long?>>()
        val changes = mutableListOf<QuickActions.ListChange>()
        override suspend fun page(level: Level, beforeId: Long?, limit: Int): InboxPage {
            assertEquals(30, limit)
            pageCalls += level to beforeId
            return page(level, beforeId)
        }
        override suspend fun detail(id: Long) = detail.invoke(id)
        override suspend fun change(change: QuickActions.ListChange): ListChangeResult {
            changes += change
            return this.change.invoke(change)
        }
    }

    private val registration = FakeRegistration()
    private var registered: Map<Topic, suspend () -> Unit> = emptyMap()
    private val saved = SavedStateHandle()

    private fun vm(data: FakeData, initial: String = "vip", handle: SavedStateHandle = saved) =
        InboxViewModel(data, handle, initial) { loaders ->
            registered = loaders
            registration
        }

    private fun mail(id: Long, level: String = "vip") = EmailItem(id = id, fromAddr = "a$id@x.com", subject = "S$id", level = level)
    private fun mails(range: LongProgression, level: String = "vip") = range.map { mail(it, level) }

    @Test fun loadsVipFirstWithCountLabels() = runTest {
        val data = FakeData().apply { page = { _, _ -> InboxPage(mails(3L downTo 1L), null, LevelCounts(3, 12, 1250)) } }
        val vm = vm(data)
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        val s = vm.state.value
        assertEquals(listOf(Level.VIP to null), data.pageCalls)
        assertEquals(Level.VIP, s.segment)
        assertFalse(s.loading)
        assertEquals(listOf(3L, 2L, 1L), s.emails.map { it.id })
        assertEquals(listOf("VIP · 3", "Normal · 12", "Ruido · 1,2 mil"), s.segmentLabels)
    }

    @Test fun labelsHaveNoCountsBeforeTheFirstResponse() = runTest {
        assertEquals(listOf("VIP", "Normal", "Ruido"), vm(FakeData()).state.value.segmentLabels)
    }

    @Test fun routeArgumentSelectsInitialSegmentAndSavedStateWins() = runTest {
        val data = FakeData()
        vm(data, initial = "noise")
        advanceUntilIdle()
        assertEquals(listOf(Level.NOISE to null), data.pageCalls)

        val data2 = FakeData()
        val handle = SavedStateHandle().apply { set("segment", "normal") }
        vm(data2, initial = "noise", handle = handle)
        advanceUntilIdle()
        assertEquals(listOf(Level.NORMAL to null), data2.pageCalls)
    }

    @Test fun unknownRouteLevelFallsBackToVip() = runTest {
        assertEquals(Level.VIP, vm(FakeData(), initial = "zzz").state.value.segment)
    }

    @Test fun paginationLoadsAllPagesNearTheEnd() = runTest {
        val data = FakeData().apply {
            page = { _, before ->
                when (before) {
                    null -> InboxPage(mails(60L downTo 31L), 31, LevelCounts(70, 0, 0))
                    31L -> InboxPage(mails(30L downTo 1L), 1, LevelCounts(70, 0, 0))
                    else -> InboxPage(mails(0L downTo 0L).filter { it.id > 0 }, null, LevelCounts(70, 0, 0))
                }
            }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onVisibleIndex(10) // far from the end
        advanceUntilIdle()
        assertEquals(1, data.pageCalls.size)
        vm.onVisibleIndex(25) // within 5 of the end (30 items)
        advanceUntilIdle()
        assertEquals(60, vm.state.value.emails.size)
        vm.onVisibleIndex(55)
        advanceUntilIdle()
        assertEquals(listOf<Pair<Level, Long?>>(Level.VIP to null, Level.VIP to 31L, Level.VIP to 1L), data.pageCalls)
        assertEquals(60, vm.state.value.emails.size)
        vm.onVisibleIndex(59) // no more pages: no further call
        advanceUntilIdle()
        assertEquals(3, data.pageCalls.size)
        assertFalse(vm.state.value.loadingMore)
    }

    @Test fun loadMoreDoesNotRunTwiceConcurrently() = runTest {
        val gate = CompletableDeferred<InboxPage>()
        val data = FakeData().apply {
            page = { _, before -> if (before == null) InboxPage(mails(10L downTo 1L), 1) else gate.await() }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onVisibleIndex(9)
        vm.onVisibleIndex(9)
        advanceUntilIdle()
        assertEquals(2, data.pageCalls.size)
        assertTrue(vm.state.value.loadingMore)
        gate.complete(InboxPage(emptyList(), null))
        advanceUntilIdle()
        assertFalse(vm.state.value.loadingMore)
    }

    @Test fun switchingSegmentResetsListAndIgnoresStaleResponses() = runTest {
        val slowVip = CompletableDeferred<InboxPage>()
        val data = FakeData().apply {
            page = { level, _ ->
                if (level == Level.VIP) slowVip.await() else InboxPage(mails(5L downTo 4L, "noise"), null, LevelCounts(1, 2, 2))
            }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectSegment(Level.NOISE)
        val mid = vm.state.value
        assertEquals(Level.NOISE, mid.segment)
        assertTrue(mid.loading)
        assertTrue(mid.emails.isEmpty())
        assertEquals("noise", saved.get<String>("segment"))
        advanceUntilIdle()
        slowVip.complete(InboxPage(mails(1L..3L), null, LevelCounts(9, 9, 9)))
        advanceUntilIdle()
        val s = vm.state.value
        assertEquals(listOf(5L, 4L), s.emails.map { it.id })
        assertFalse(s.loading)
        assertEquals("Ruido · 2", s.segmentLabels[2])
    }

    @Test fun selectingTheSameSegmentIsANoOp() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectSegment(Level.VIP)
        advanceUntilIdle()
        assertEquals(1, data.pageCalls.size)
    }

    @Test fun firstLoadFailureShowsErrorAndRetryRecovers() = runTest {
        var fail = true
        val data = FakeData().apply {
            page = { _, _ -> if (fail) throw ApiException(ApiError.Busy("Ocupado")) else InboxPage(mails(1L..1L)) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Message("Ocupado"), vm.state.value.error)
        assertFalse(vm.state.value.loading)
        fail = false
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(1, vm.state.value.emails.size)
    }

    @Test fun aFailedPageShowsRetryAndTheRetryLoadsIt() = runTest {
        var fail = false
        val data = FakeData().apply {
            page = { _, before ->
                if (before == null) InboxPage(mails(4L downTo 3L), 3)
                else if (fail) throw ApiException(ApiError.Unreachable)
                else InboxPage(mails(2L downTo 1L), null)
            }
        }
        val vm = vm(data)
        advanceUntilIdle()
        fail = true
        vm.onVisibleIndex(1)
        advanceUntilIdle()
        assertTrue(vm.state.value.loadMoreFailed)
        assertEquals(2, vm.state.value.emails.size)
        fail = false
        vm.retryLoadMore()
        advanceUntilIdle()
        assertFalse(vm.state.value.loadMoreFailed)
        assertEquals(4, vm.state.value.emails.size)
    }

    @Test fun topicsAreInboxAndLists() = runTest {
        vm(FakeData())
        assertEquals(setOf(Topic.INBOX, Topic.LISTS), registered.keys)
    }

    @Test fun refreshFetchesOnlyTheFirstPageAndKeepsContentOnFailure() = runTest {
        var calls = 0
        var fail = false
        val data = FakeData().apply {
            page = { _, before ->
                calls++
                if (fail) throw ApiException(ApiError.Unreachable)
                when (before) {
                    null -> InboxPage(mails(4L downTo 3L), 3)
                    else -> InboxPage(mails(2L downTo 1L), null)
                }
            }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onVisibleIndex(1)
        advanceUntilIdle()
        assertEquals(4, vm.state.value.emails.size)
        calls = 0
        registered.getValue(Topic.INBOX)()
        assertEquals(1, calls) // one request per hint, however many pages are loaded
        assertEquals(4, vm.state.value.emails.size)
        fail = true
        var thrown = false
        try { registered.getValue(Topic.LISTS)() } catch (e: ApiException) { thrown = true }
        assertTrue(thrown)
        assertEquals(4, vm.state.value.emails.size)
        assertNull(vm.state.value.error)
    }

    @Test fun refreshMergesTheFirstPageByIdAndKeepsOlderLoadedRows() = runTest {
        val data = FakeData().apply {
            page = { _, before ->
                when (before) {
                    null -> InboxPage(mails(4L downTo 3L), 3)
                    else -> InboxPage(mails(2L downTo 1L), null)
                }
            }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onVisibleIndex(1)
        advanceUntilIdle()
        // mail 5 arrived and mail 4 was archived; the older loaded pages stay, and the end stays reached
        data.page = { _, _ -> InboxPage(listOf(mail(5), mail(3)), 3) }
        registered.getValue(Topic.INBOX)()
        assertEquals(listOf(5L, 3L, 2L, 1L), vm.state.value.emails.map { it.id })
        data.pageCalls.clear()
        vm.onVisibleIndex(3)
        advanceUntilIdle()
        assertTrue(data.pageCalls.isEmpty())
    }

    private fun kotlinx.coroutines.test.TestScope.collect(vm: InboxViewModel, into: MutableList<InboxEvent>) {
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { into += it } }
    }

    // --- quick actions ---

    private suspend fun kotlinx.coroutines.test.TestScope.opened(data: FakeData, item: EmailItem = mail(7)): InboxViewModel {
        val vm = vm(data)
        advanceUntilIdle()
        vm.openActions(item)
        advanceUntilIdle()
        return vm
    }

    @Test fun openingTheSheetFetchesTheMatch() = runTest {
        val data = FakeData().apply {
            detail = { EmailDetail(EmailFull(it, fromAddr = "Ana@ruiz.es", reason = "vip"), ListMatch(vip = listOf("ana@ruiz.es"))) }
        }
        val vm = vm(data)
        advanceUntilIdle()
        vm.openActions(mail(7))
        assertTrue(vm.state.value.sheet is SheetUi.Loading)
        advanceUntilIdle()
        val sheet = vm.state.value.sheet as SheetUi.Ready
        assertEquals(QuickKind.VIP_REMOVE, sheet.model.rows.first().kind)
        vm.closeActions()
        assertNull(vm.state.value.sheet)
    }

    @Test fun sheetDetailFailureIsShownInTheSheet() = runTest {
        val data = FakeData().apply { detail = { throw ApiException(ApiError.NotFound("Correo no encontrado")) } }
        val vm = opened(data)
        assertEquals(LoadError.Message("Correo no encontrado"), (vm.state.value.sheet as SheetUi.Failed).error)
    }

    @Test fun actionSendsTheRequestAndOffersUndoWithReturnedValues() = runTest {
        val data = FakeData()
        val vm = opened(data)
        val events = mutableListOf<InboxEvent>()
        collect(vm, events)
        vm.onAction(QuickKind.VIP_ADD)
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("vip", listOf("ana@ruiz.es"), emptyList())), data.changes)
        assertNull(vm.state.value.sheet)
        val done = events.single() as InboxEvent.Done
        assertEquals(QuickActions.ListChange("vip", emptyList(), listOf("ana@ruiz.es")), done.undo)
        val before = data.pageCalls.size
        vm.undo(done.undo!!)
        advanceUntilIdle()
        assertEquals(done.undo, data.changes.last())
        assertTrue(events.last() is InboxEvent.Undone)
        assertEquals(before, data.pageCalls.size) // the list does not move
    }

    @Test fun noOpResultOffersNoUndo() = runTest {
        val data = FakeData().apply { change = { c -> ListChangeResult(c.list, c.add) } }
        val vm = opened(data)
        val events = mutableListOf<InboxEvent>()
        collect(vm, events)
        vm.onAction(QuickKind.MUTE_ADDRESS)
        advanceUntilIdle()
        assertNull((events.single() as InboxEvent.Done).undo)
    }

    @Test fun unmuteRemovesExactlyTheMatch() = runTest {
        val data = FakeData().apply {
            detail = { EmailDetail(EmailFull(it, fromAddr = "x@news.example.com", reason = "muted"), ListMatch(muted = listOf("Example.com"))) }
        }
        val vm = opened(data)
        vm.onAction(QuickKind.UNMUTE)
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("muted", emptyList(), listOf("Example.com"))), data.changes)
    }

    @Test fun errorEmitsServerMessage() = runTest {
        val data = FakeData().apply { change = { throw ApiException(ApiError.Validation("Lista llena", emptyMap())) } }
        val vm = opened(data)
        val events = mutableListOf<InboxEvent>()
        collect(vm, events)
        vm.onAction(QuickKind.VIP_ADD)
        advanceUntilIdle()
        assertEquals(InboxEvent.Failed(LoadError.Message("Lista llena")), events.single())
    }

    @Test fun publicDomainAsksBeforeMuting() = runTest {
        val data = FakeData().apply {
            detail = { EmailDetail(EmailFull(it, fromAddr = "pepe@gmail.com"), ListMatch()) }
        }
        val vm = opened(data)
        vm.onAction(QuickKind.MUTE_DOMAIN)
        advanceUntilIdle()
        assertEquals("gmail.com", vm.state.value.confirmDomain)
        assertTrue(data.changes.isEmpty())
        vm.cancelDomainMute()
        assertNull(vm.state.value.confirmDomain)
        assertTrue(data.changes.isEmpty())
        vm.onAction(QuickKind.MUTE_DOMAIN)
        vm.confirmDomainMute()
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("muted", listOf("gmail.com"), emptyList())), data.changes)
        assertNull(vm.state.value.confirmDomain)
    }

    @Test fun ordinaryDomainMutesWithoutAsking() = runTest {
        val data = FakeData().apply { detail = { EmailDetail(EmailFull(it, fromAddr = "x@super.es"), ListMatch()) } }
        val vm = opened(data)
        vm.onAction(QuickKind.MUTE_DOMAIN)
        advanceUntilIdle()
        assertNull(vm.state.value.confirmDomain)
        assertEquals(1, data.changes.size)
    }

    @Test fun actionWithoutReadySheetIsIgnored() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.onAction(QuickKind.VIP_ADD)
        advanceUntilIdle()
        assertTrue(data.changes.isEmpty())
        assertNotNull(vm.state.value)
    }
}
