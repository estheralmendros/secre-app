package es.secre.ui.search

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.Kind
import es.secre.core.api.SearchHit
import es.secre.core.api.SearchPage
import es.secre.core.speech.Dictation
import es.secre.core.speech.DictationError
import es.secre.ui.common.LoadError
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonNull
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SearchViewModelTest {
    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class Call(val q: String, val kinds: Set<Kind>, val offset: Int, val limit: Int)

    private class FakeData : SearchData {
        var respond: suspend (Call) -> SearchPage = { SearchPage() }
        val calls = mutableListOf<Call>()
        override suspend fun search(q: String, kinds: Set<Kind>, offset: Int, limit: Int): SearchPage {
            val c = Call(q, kinds, offset, limit)
            calls += c
            return respond(c)
        }
        override fun absolute(url: String) = if (url.startsWith("/")) "https://pi.ts.net:8443$url" else url
    }

    private class FakeDictation : Dictation {
        var listener: Dictation.Listener? = null
        var stopped = 0
        override fun start(listener: Dictation.Listener) { this.listener = listener }
        override fun stop() { stopped++ }
    }

    private class TestClock(var now: Instant) : Clock() {
        override fun getZone() = ZoneOffset.UTC
        override fun withZone(zone: java.time.ZoneId?) = this
        override fun instant() = now
    }

    private val clock = TestClock(Instant.parse("2026-12-09T10:00:00Z"))
    private val dictation = FakeDictation()

    private fun vm(data: FakeData) = SearchViewModel(data, dictation, clock)

    private fun doc(id: Long, url: String? = "/files/$id") = SearchHit("doc", id, "T$id", url = url)
    private fun docs(range: IntRange) = range.map { doc(it.toLong()) }

    private fun TestScope2.collect(vm: SearchViewModel, into: MutableList<SearchEvent>) =
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { into += it } }

    @Test fun noRequestBefore300msThenExactlyOne() = runTest {
        val data = FakeData()
        val vm = vm(data)
        vm.onQueryChange("contrato")
        advanceTimeBy(299)
        runCurrent()
        assertEquals(0, data.calls.size)
        advanceTimeBy(2)
        runCurrent()
        assertEquals(1, data.calls.size)
        assertEquals("contrato", data.calls[0].q)
        assertEquals(0, data.calls[0].offset)
        assertEquals(20, data.calls[0].limit)
    }

    @Test fun typingRestartsTheDebounce() = runTest {
        val data = FakeData()
        val vm = vm(data)
        vm.onQueryChange("co")
        advanceTimeBy(200)
        vm.onQueryChange("con")
        advanceTimeBy(200)
        runCurrent()
        assertEquals(0, data.calls.size)
        advanceTimeBy(101)
        runCurrent()
        assertEquals(listOf("con"), data.calls.map { it.q })
    }

    @Test fun queryIsTrimmedAndNeedsTwoCharacters() = runTest {
        val data = FakeData()
        val vm = vm(data)
        vm.onQueryChange("a ")
        advanceUntilIdle()
        assertEquals(0, data.calls.size)
        assertFalse(vm.state.value.searched)
        vm.onQueryChange("  ab  ")
        advanceUntilIdle()
        assertEquals(listOf("ab"), data.calls.map { it.q })
    }

    @Test fun shortQueryClearsPreviousResultsAndCancelsPending() = runTest {
        val data = FakeData().apply { respond = { SearchPage(hits = docs(1..2)) } }
        val vm = vm(data)
        vm.onQueryChange("ab")
        advanceUntilIdle()
        assertEquals(2, vm.state.value.hits.size)
        vm.onQueryChange("a")
        advanceUntilIdle()
        assertTrue(vm.state.value.hits.isEmpty())
        assertFalse(vm.state.value.searched)
    }

    @Test fun newQueryCancelsTheRequestInFlight() = runTest {
        var cancelled = false
        val gate = CompletableDeferred<SearchPage>()
        val data = FakeData().apply {
            respond = { c ->
                if (c.q == "uno") {
                    try { gate.await() } finally { cancelled = !currentCoroutineContext().isActive }
                } else SearchPage(hits = docs(7..7))
            }
        }
        val vm = vm(data)
        vm.onQueryChange("uno")
        advanceTimeBy(301)
        runCurrent()
        assertTrue(vm.state.value.loading)
        vm.onQueryChange("dos")
        advanceTimeBy(301)
        runCurrent()
        assertTrue(cancelled)
        assertEquals(listOf(7L), vm.state.value.hits.map { it.id })
        assertFalse(vm.state.value.loading)
    }

    @Test fun chipsMapToKindsAndRerunAfterDebounce() = runTest {
        val data = FakeData()
        val vm = vm(data)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        assertEquals(emptySet<Kind>(), data.calls.last().kinds)
        for ((chip, kind) in listOf(
            SearchKind.DOCS to Kind.DOC,
            SearchKind.MAILS to Kind.EMAIL,
            SearchKind.EVENTS to Kind.EVENT,
        )) {
            val before = data.calls.size
            vm.onKind(chip)
            advanceTimeBy(299)
            runCurrent()
            assertEquals(before, data.calls.size)
            advanceTimeBy(2)
            runCurrent()
            assertEquals(setOf(kind), data.calls.last().kinds)
        }
        vm.onKind(SearchKind.ALL)
        advanceUntilIdle()
        assertEquals(emptySet<Kind>(), data.calls.last().kinds)
    }

    @Test fun chipWithShortQueryDoesNotSearch() = runTest {
        val data = FakeData()
        val vm = vm(data)
        vm.onKind(SearchKind.DOCS)
        advanceUntilIdle()
        assertEquals(0, data.calls.size)
        assertEquals(SearchKind.DOCS, vm.state.value.kind)
    }

    @Test fun paginatesBy20WhileHasMore() = runTest {
        val data = FakeData().apply {
            respond = { c ->
                when (c.offset) {
                    0 -> SearchPage(hits = docs(1..20), hasMore = true)
                    20 -> SearchPage(hits = docs(21..40), hasMore = true)
                    else -> SearchPage(hits = docs(41..45), hasMore = false)
                }
            }
        }
        val vm = vm(data)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        vm.onVisibleIndex(5)
        advanceUntilIdle()
        assertEquals(1, data.calls.size)
        vm.onVisibleIndex(16)
        advanceUntilIdle()
        assertEquals(listOf(0, 20), data.calls.map { it.offset })
        vm.onVisibleIndex(36)
        vm.onVisibleIndex(36)
        advanceUntilIdle()
        assertEquals(listOf(0, 20, 40), data.calls.map { it.offset })
        assertEquals(45, vm.state.value.hits.size)
        assertFalse(vm.state.value.hasMore)
        vm.onVisibleIndex(44)
        advanceUntilIdle()
        assertEquals(3, data.calls.size)
    }

    @Test fun aFailedPageShowsRetryAndTheRetryLoadsIt() = runTest {
        var fail = false
        val data = FakeData().apply {
            respond = { c ->
                if (c.offset == 0) SearchPage(hits = docs(1..20), hasMore = true)
                else if (fail) throw ApiException(ApiError.Unreachable)
                else SearchPage(hits = docs(21..25), hasMore = false)
            }
        }
        val vm = vm(data)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        fail = true
        vm.onVisibleIndex(16)
        advanceUntilIdle()
        assertTrue(vm.state.value.loadMoreFailed)
        fail = false
        vm.retryLoadMore()
        advanceUntilIdle()
        assertFalse(vm.state.value.loadMoreFailed)
        assertEquals(25, vm.state.value.hits.size)
    }

    @Test fun noHitsMarksSearchedWithTheQuery() = runTest {
        val vm = vm(FakeData())
        vm.onQueryChange("  zzz ")
        advanceUntilIdle()
        val s = vm.state.value
        assertTrue(s.searched)
        assertEquals("zzz", s.searchedQuery)
        assertTrue(s.hits.isEmpty())
        assertNull(s.problem)
    }

    @Test fun disabledSearchShowsTheDisabledProblem() = runTest {
        val data = FakeData().apply {
            respond = { throw ApiException(ApiError.Conflict("SEARCH_DISABLED", "no", JsonObject(emptyMap()))) }
        }
        val vm = vm(data)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        assertEquals(SearchProblem.Disabled, vm.state.value.problem)
        assertFalse(vm.state.value.loading)
    }

    @Test fun syntaxErrorShowsTheServerMessage() = runTest {
        val data = FakeData().apply { respond = { throw ApiException(ApiError.Validation("Comilla sin cerrar.", emptyMap())) } }
        val vm = vm(data)
        vm.onQueryChange("\"hola")
        advanceUntilIdle()
        assertEquals(SearchProblem.Syntax("Comilla sin cerrar."), vm.state.value.problem)
    }

    @Test fun transportErrorsAreLoadErrorsAndRetryWorks() = runTest {
        var fail = true
        val data = FakeData().apply {
            respond = { if (fail) throw ApiException(ApiError.NoNetwork) else SearchPage(hits = docs(1..1)) }
        }
        val vm = vm(data)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        assertEquals(SearchProblem.Load(LoadError.NoNetwork), vm.state.value.problem)
        fail = false
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.problem)
        assertEquals(1, vm.state.value.hits.size)
    }

    @Test fun docTapOnFreshResultsOpensAbsoluteUrl() = runTest {
        val data = FakeData().apply { respond = { SearchPage(hits = docs(1..2)) } }
        val vm = vm(data)
        val events = mutableListOf<SearchEvent>()
        collect(vm, events)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        clock.now = clock.now.plusSeconds(9 * 60)
        vm.onHit(vm.state.value.hits[1])
        advanceUntilIdle()
        assertEquals(listOf<SearchEvent>(SearchEvent.OpenUrl("https://pi.ts.net:8443/files/2")), events)
        assertEquals(1, data.calls.size)
    }

    @Test fun staleDocTapRerunsSearchAndUsesTheFreshUrl() = runTest {
        var gen = 0
        val data = FakeData().apply { respond = { SearchPage(hits = listOf(doc(1, "/files/1?g=${gen++}"))) } }
        val vm = vm(data)
        val events = mutableListOf<SearchEvent>()
        collect(vm, events)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        clock.now = clock.now.plus(Duration.ofMinutes(11))
        vm.onHit(vm.state.value.hits[0])
        advanceUntilIdle()
        assertEquals(2, data.calls.size)
        assertEquals(0, data.calls[1].offset)
        assertEquals(listOf<SearchEvent>(SearchEvent.OpenUrl("https://pi.ts.net:8443/files/1?g=1")), events)
        // the results are fresh again: a second tap does not refresh
        vm.onHit(vm.state.value.hits[0])
        advanceUntilIdle()
        assertEquals(2, data.calls.size)
    }

    @Test fun staleDocThatDisappearedEmitsGone() = runTest {
        var first = true
        val data = FakeData().apply {
            respond = { if (first) { first = false; SearchPage(hits = docs(1..1)) } else SearchPage(hits = docs(2..2)) }
        }
        val vm = vm(data)
        val events = mutableListOf<SearchEvent>()
        collect(vm, events)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        clock.now = clock.now.plus(Duration.ofMinutes(30))
        vm.onHit(vm.state.value.hits[0])
        advanceUntilIdle()
        assertEquals(listOf<SearchEvent>(SearchEvent.DocGone), events)
    }

    @Test fun staleRefreshFailureEmitsFailedAndKeepsResults() = runTest {
        var first = true
        val data = FakeData().apply {
            respond = { if (first) { first = false; SearchPage(hits = docs(1..1)) } else throw ApiException(ApiError.Unreachable) }
        }
        val vm = vm(data)
        val events = mutableListOf<SearchEvent>()
        collect(vm, events)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        clock.now = clock.now.plus(Duration.ofMinutes(30))
        vm.onHit(vm.state.value.hits[0])
        advanceUntilIdle()
        assertEquals(listOf<SearchEvent>(SearchEvent.Failed(LoadError.Unreachable)), events)
        assertEquals(1, vm.state.value.hits.size)
    }

    @Test fun emailAndEventTaps() = runTest {
        val email = SearchHit("email", 3, meta = JsonObject(mapOf("email_id" to JsonPrimitive(77))))
        val event = SearchHit("event", 4, url = "https://calendar.google.com/e/4")
        val noLink = SearchHit("event", 5, url = null, meta = JsonObject(mapOf("x" to JsonNull)))
        val data = FakeData().apply { respond = { SearchPage(hits = listOf(email, event, noLink)) } }
        val vm = vm(data)
        val events = mutableListOf<SearchEvent>()
        collect(vm, events)
        vm.onQueryChange("hola")
        advanceUntilIdle()
        vm.onHit(email)
        vm.onHit(event)
        vm.onHit(noLink)
        advanceUntilIdle()
        assertEquals(
            listOf(SearchEvent.OpenEmail(77), SearchEvent.OpenUrl("https://calendar.google.com/e/4")),
            events,
        )
    }

    @Test fun dictationPartialsFillTheFieldWithoutSearchingAndFinalSearches() = runTest {
        val data = FakeData()
        val vm = vm(data)
        vm.onMic()
        assertTrue(vm.state.value.dictating)
        dictation.listener!!.onPartial("contr")
        dictation.listener!!.onPartial("contrato alq")
        advanceUntilIdle()
        assertEquals("contrato alq", vm.state.value.query)
        assertEquals(0, data.calls.size)
        dictation.listener!!.onFinal("contrato alquiler")
        advanceUntilIdle()
        assertFalse(vm.state.value.dictating)
        assertEquals("contrato alquiler", vm.state.value.query)
        assertEquals(listOf("contrato alquiler"), data.calls.map { it.q })
    }

    @Test fun micWhileDictatingStopsIt() = runTest {
        val vm = vm(FakeData())
        vm.onMic()
        vm.onMic()
        assertEquals(1, dictation.stopped)
    }

    @Test fun dictationErrorsBecomeEventsAndStopListening() = runTest {
        val vm = vm(FakeData())
        val events = mutableListOf<SearchEvent>()
        collect(vm, events)
        vm.onMic()
        dictation.listener!!.onError(DictationError.UNAVAILABLE)
        vm.onMic()
        dictation.listener!!.onError(DictationError.NO_SPEECH)
        vm.onMic()
        dictation.listener!!.onError(DictationError.OTHER)
        vm.dictationDenied()
        advanceUntilIdle()
        assertEquals(
            listOf(
                SearchEvent.DictationUnavailable,
                SearchEvent.NoSpeech,
                SearchEvent.DictationFailed,
                SearchEvent.MicDenied,
            ),
            events,
        )
        assertFalse(vm.state.value.dictating)
    }
}

private typealias TestScope2 = kotlinx.coroutines.test.TestScope
