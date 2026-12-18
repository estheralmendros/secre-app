package es.secre.ui.lists

import es.secre.R
import es.secre.ui.common.UiText
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ListChangeResult
import es.secre.core.live.RefreshRegistration
import es.secre.ui.FakeRegistration
import es.secre.core.live.Topic
import es.secre.nav.LISTS_TAB_PATTERNS
import es.secre.ui.common.LoadError
import es.secre.ui.inbox.QuickActions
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
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class ListsViewModelTest {
    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private fun withCount(name: Int, n: Int) = UiText.Res(R.string.lists_tab_with_count, UiText.Res(name), n)

    private class FakeData : ListsData {
        val store = mutableMapOf(
            "vip" to mutableListOf("ana@ruiz.es", "bea@ruiz.es"),
            "muted" to mutableListOf("ofertas@super.es", "newsletter.com", "promos.es"),
            "patterns" to mutableListOf("(?i)oferta"),
        )
        var failLoad: ApiError? = null
        var failChange: ApiError? = null
        val changes = mutableListOf<QuickActions.ListChange>()
        val loads = mutableListOf<String>()

        override suspend fun values(name: String): List<String> {
            loads += name
            failLoad?.let { throw ApiException(it) }
            return store.getValue(name).toList()
        }

        override suspend fun change(change: QuickActions.ListChange): ListChangeResult {
            changes += change
            failChange?.let { throw ApiException(it) }
            val list = store.getValue(change.list)
            val added = change.add.filter { it !in list }
            val removed = change.remove.filter { it in list }
            list += added
            list -= removed.toSet()
            return ListChangeResult(change.list, list.toList(), added, removed)
        }
    }

    private val registration = FakeRegistration()
    private var registered: Map<Topic, suspend () -> Unit> = emptyMap()

    private fun vm(data: FakeData, tab: String? = null) = ListsViewModel(data, tab) { loaders ->
        registered = loaders
        registration
    }

    private fun validation(msg: String) = ApiError.Validation(msg, emptyMap())

    @Test fun loadsAllThreeListsWithCountLabels() = runTest {
        val vm = vm(FakeData())
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertEquals(listOf(withCount(R.string.lists_tab_vip, 2), withCount(R.string.lists_tab_muted, 3), withCount(R.string.lists_tab_patterns, 1)), s.labels)
        assertEquals(ListKind.VIP, s.tab)
        assertEquals(listOf("ana@ruiz.es", "bea@ruiz.es"), s.rows.map { it.value })
    }

    @Test fun labelsHaveNoCountsBeforeTheFirstResponse() = runTest {
        assertEquals(listOf(UiText.Res(R.string.lists_tab_vip), UiText.Res(R.string.lists_tab_muted), UiText.Res(R.string.lists_tab_patterns)), vm(FakeData()).state.value.labels)
    }

    @Test fun routeTabOpensPatterns() = runTest {
        val vm = vm(FakeData(), tab = LISTS_TAB_PATTERNS)
        advanceUntilIdle()
        assertEquals(ListKind.PATTERNS, vm.state.value.tab)
        assertEquals(listOf("(?i)oferta"), vm.state.value.rows.map { it.value })
    }

    @Test fun unknownRouteTabFallsBackToVip() = runTest {
        assertEquals(ListKind.VIP, vm(FakeData(), tab = "zzz").state.value.tab)
    }

    @Test fun mutedRowsCarryAKindHintPatternsNone() = runTest {
        val vm = vm(FakeData())
        advanceUntilIdle()
        vm.selectTab(ListKind.MUTED)
        assertEquals(
            listOf(RowHint.ADDRESS, RowHint.DOMAIN, RowHint.DOMAIN),
            vm.state.value.rows.map { it.hint },
        )
        vm.selectTab(ListKind.VIP)
        assertEquals(listOf<RowHint?>(null, null), vm.state.value.rows.map { it.hint })
    }

    @Test fun firstLoadFailureShowsErrorAndRetryRecovers() = runTest {
        val data = FakeData().apply { failLoad = ApiError.Unreachable }
        val vm = vm(data)
        advanceUntilIdle()
        assertEquals(LoadError.Unreachable, vm.state.value.error)
        data.failLoad = null
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertEquals(2, vm.state.value.rows.size)
    }

    @Test fun addNormalisesSendsAndClearsTheField() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.setInput(" Cris@Ruiz.es ")
        vm.add()
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("vip", listOf("cris@ruiz.es"), emptyList())), data.changes)
        assertEquals("", vm.state.value.input)
        assertEquals(3, vm.state.value.rows.size)
        assertEquals(withCount(R.string.lists_tab_vip, 3), vm.state.value.labels[0])
    }

    @Test fun clientValidationBlocksTheRequestAndEditingClearsTheError() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.setInput("ruiz.es")
        vm.add()
        advanceUntilIdle()
        assertTrue(data.changes.isEmpty())
        assertEquals(AddError.Invalid(ValueProblem.NEEDS_ADDRESS), vm.state.value.addError)
        vm.setInput("ruiz.es2")
        assertNull(vm.state.value.addError)
    }

    @Test fun patternServer422MessageIsShown() = runTest {
        val data = FakeData().apply { failChange = validation("Patrón no válido en la posición 0: «(»") }
        val vm = vm(data, tab = "patterns")
        advanceUntilIdle()
        vm.setInput("(")
        vm.add()
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("patterns", listOf("("), emptyList())), data.changes)
        assertEquals(AddError.Server("Patrón no válido en la posición 0: «(»"), vm.state.value.addError)
        assertEquals("(", vm.state.value.input)
    }

    @Test fun otherFailuresArriveAsEvents() = runTest {
        val data = FakeData().apply { failChange = ApiError.Unreachable }
        val vm = vm(data)
        advanceUntilIdle()
        vm.setInput("cris@ruiz.es")
        vm.add()
        advanceUntilIdle()
        assertNull(vm.state.value.addError)
        assertEquals(ListsEvent.Failed(LoadError.Unreachable), firstEvent(vm))
    }

    @Test fun publicDomainInMutedAsksFirstThenConfirms() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectTab(ListKind.MUTED)
        vm.setInput("@Gmail.com")
        vm.add()
        advanceUntilIdle()
        assertTrue(data.changes.isEmpty())
        assertEquals("gmail.com", vm.state.value.confirmDomain)
        vm.confirmDomain()
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("muted", listOf("gmail.com"), emptyList())), data.changes)
        assertNull(vm.state.value.confirmDomain)
    }

    @Test fun cancellingTheConfirmationSendsNothing() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectTab(ListKind.MUTED)
        vm.setInput("gmail.com")
        vm.add()
        vm.cancelDomain()
        advanceUntilIdle()
        assertTrue(data.changes.isEmpty())
        assertNull(vm.state.value.confirmDomain)
    }

    @Test fun publicAddressInMutedNeedsNoConfirmation() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.selectTab(ListKind.MUTED)
        vm.setInput("spam@gmail.com")
        vm.add()
        advanceUntilIdle()
        assertEquals(1, data.changes.size)
    }

    @Test fun removeSendsTheValueAndUndoReAddsIt() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.remove("ana@ruiz.es")
        advanceUntilIdle()
        assertEquals(listOf(QuickActions.ListChange("vip", emptyList(), listOf("ana@ruiz.es"))), data.changes)
        assertEquals(listOf("bea@ruiz.es"), vm.state.value.rows.map { it.value })
        val event = firstEvent(vm) as ListsEvent.Removed
        assertEquals(QuickActions.ListChange("vip", listOf("ana@ruiz.es"), emptyList()), event.undo)

        vm.undo(event.undo!!)
        advanceUntilIdle()
        assertEquals(listOf("bea@ruiz.es", "ana@ruiz.es"), vm.state.value.rows.map { it.value })
        assertEquals(ListsEvent.Undone, firstEvent(vm))
    }

    @Test fun removeOnThePatternsTabUsesThePatternsList() = runTest {
        val data = FakeData()
        val vm = vm(data, tab = "patterns")
        advanceUntilIdle()
        vm.remove("(?i)oferta")
        advanceUntilIdle()
        assertEquals("patterns", data.changes.single().list)
        assertTrue(vm.state.value.rows.isEmpty())
    }

    @Test fun filterAppearsOnlyAboveTwentyValuesAndNarrowsRows() = runTest {
        val data = FakeData()
        data.store.getValue("vip").clear()
        data.store.getValue("vip") += (1..21).map { "u$it@x.es" }
        val vm = vm(data)
        advanceUntilIdle()
        assertTrue(vm.state.value.showFilter)
        vm.setFilter("U2")
        assertEquals(listOf("u2@x.es", "u20@x.es", "u21@x.es"), vm.state.value.rows.map { it.value })
        vm.selectTab(ListKind.MUTED)
        assertFalse(vm.state.value.showFilter)
        assertEquals(3, vm.state.value.rows.size)
    }

    @Test fun listsTopicReloadsAndThrowsOnFailure() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        data.store.getValue("vip") += "cris@ruiz.es"
        registered.getValue(Topic.LISTS)()
        assertEquals(3, vm.state.value.rows.size)
        data.failLoad = ApiError.Unreachable
        try {
            registered.getValue(Topic.LISTS)()
            error("should throw")
        } catch (e: ApiException) {
            // coordinator marks the topic stale
        }
        assertEquals(3, vm.state.value.rows.size)
    }

    @Test fun visibilityAndCleanupGoToTheRegistration() = runTest {
        val vm = vm(FakeData())
        vm.setVisible(true)
        assertEquals(true, registration.visible)
        vm.release()
        assertTrue(registration.closed)
    }

    private suspend fun firstEvent(vm: ListsViewModel): ListsEvent = vm.events.first()
}
