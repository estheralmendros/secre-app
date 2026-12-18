package es.secre.ui.search

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.Kind
import es.secre.core.api.SearchHit
import es.secre.core.api.SearchPage
import es.secre.core.speech.Dictation
import es.secre.core.speech.DictationError
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import java.time.Clock
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

/** Filter chips; [kinds] is what goes in `kinds=` (empty = omitted = all). */
enum class SearchKind(val kinds: Set<Kind>) {
    ALL(emptySet()), DOCS(setOf(Kind.DOC)), MAILS(setOf(Kind.EMAIL)), EVENTS(setOf(Kind.EVENT)),
}

sealed interface SearchProblem {
    /** 409 SEARCH_DISABLED. */
    data object Disabled : SearchProblem
    /** 422: the server's query-syntax message, shown under the field. */
    data class Syntax(val message: String) : SearchProblem
    data class Load(val error: LoadError) : SearchProblem
}

/** One-shot effects: the screen opens intents / shows snackbars. [OpenUrl.url] is already absolute. */
sealed interface SearchEvent {
    data class OpenUrl(val url: String) : SearchEvent
    data class OpenEmail(val id: Long) : SearchEvent
    data object DocGone : SearchEvent
    data class Failed(val error: LoadError) : SearchEvent
    data object NoSpeech : SearchEvent
    data object DictationUnavailable : SearchEvent
    data object DictationFailed : SearchEvent
    data object MicDenied : SearchEvent
}

data class SearchUiState(
    val query: String = "",
    val kind: SearchKind = SearchKind.ALL,
    val loading: Boolean = false,
    val loadingMore: Boolean = false,
    /** The last page request failed: the screen offers "Reintentar". */
    val loadMoreFailed: Boolean = false,
    val problem: SearchProblem? = null,
    val hits: List<SearchHit> = emptyList(),
    val hasMore: Boolean = false,
    /** A search completed for [searchedQuery] (drives "no results"). */
    val searched: Boolean = false,
    val searchedQuery: String = "",
    val dictating: Boolean = false,
)

/** Buscar: debounced, cancellable search with 20-per-page pagination, tap decisions and dictation. */
class SearchViewModel(
    private val data: SearchData,
    private val dictation: Dictation,
    private val clock: Clock,
) : ViewModel() {
    private var query = ""
    private var kind = SearchKind.ALL
    private var hits: List<SearchHit> = emptyList()
    private var hasMore = false
    private var loading = false
    private var loadingMore = false
    private var loadMoreFailed = false
    private var problem: SearchProblem? = null
    private var searched = false
    private var searchedQuery = ""
    private var dictating = false
    private var loadedAt: Instant = Instant.EPOCH

    private var searchJob: Job? = null
    private var moreJob: Job? = null
    private var tapJob: Job? = null

    private val _state = MutableStateFlow(snapshot())
    val state: StateFlow<SearchUiState> = _state.asStateFlow()

    private val channel = Channel<SearchEvent>(Channel.UNLIMITED)
    val events: Flow<SearchEvent> = channel.receiveAsFlow()

    override fun onCleared() {
        if (dictating) dictation.stop()
        channel.close()
    }

    // --- query ---

    fun onQueryChange(text: String) {
        query = text
        schedule()
    }

    fun onKind(chip: SearchKind) {
        if (chip == kind) return
        kind = chip
        schedule()
    }

    fun retry() = schedule(debounce = 0)

    /** Restarts the pipeline: cancels everything pending, then (if the query is long enough) searches after the debounce. */
    private fun schedule(debounce: Long = DEBOUNCE_MS) {
        searchJob?.cancel()
        moreJob?.cancel()
        tapJob?.cancel()
        loadingMore = false
        loadMoreFailed = false
        val q = query.trim()
        if (q.length < MIN_QUERY) {
            hits = emptyList()
            hasMore = false
            loading = false
            problem = null
            searched = false
            searchedQuery = ""
            publish()
            return
        }
        problem = null
        publish()
        searchJob = viewModelScope.launch {
            if (debounce > 0) delay(debounce)
            loading = true
            publish()
            try {
                val page = data.search(q, kind.kinds, 0, PAGE_SIZE)
                hits = page.hits
                hasMore = page.hasMore
                loadedAt = clock.instant()
                searched = true
                searchedQuery = q
                problem = null
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                hits = emptyList()
                hasMore = false
                searched = false
                problem = e.error.toProblem()
            }
            loading = false
            publish()
        }
    }

    /** "Reintentar" under a failed page. */
    fun retryLoadMore() = onVisibleIndex(Int.MAX_VALUE)

    /** Index of the last visible hit; loads the next page 5 items before the end. */
    fun onVisibleIndex(index: Int) {
        if (!hasMore || loading || loadingMore || index < hits.size - LOAD_MORE_DISTANCE) return
        loadingMore = true
        loadMoreFailed = false
        publish()
        val q = searchedQuery
        val chip = kind
        val offset = hits.size
        moreJob = viewModelScope.launch {
            try {
                val page = data.search(q, chip.kinds, offset, PAGE_SIZE)
                val known = hits.mapTo(HashSet()) { it.kind to it.id }
                hits = hits + page.hits.filter { (it.kind to it.id) !in known }
                hasMore = page.hasMore
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                loadMoreFailed = true
                channel.trySend(SearchEvent.Failed(e.error.toLoadError()))
            }
            loadingMore = false
            publish()
        }
    }

    // --- taps ---

    fun onHit(hit: SearchHit) {
        when (val action = SearchTap.forHit(hit, loadedAt, clock.instant())) {
            is SearchTap.Action.Open -> channel.trySend(SearchEvent.OpenUrl(data.absolute(action.url)))
            is SearchTap.Action.Email -> channel.trySend(SearchEvent.OpenEmail(action.id))
            SearchTap.Action.Refresh -> refreshThenOpen(hit.id)
            SearchTap.Action.Gone -> channel.trySend(SearchEvent.DocGone)
            SearchTap.Action.None -> Unit
        }
    }

    /** Re-runs the pages loaded so far (so the tapped doc is included), replaces the list, then decides. */
    private fun refreshThenOpen(docId: Long) {
        if (tapJob?.isActive == true) return
        val q = searchedQuery
        val chip = kind
        val pages = (hits.size + PAGE_SIZE - 1) / PAGE_SIZE
        tapJob = viewModelScope.launch {
            try {
                val fresh = mutableListOf<SearchHit>()
                var more = false
                for (i in 0 until pages.coerceAtLeast(1)) {
                    val page: SearchPage = data.search(q, chip.kinds, i * PAGE_SIZE, PAGE_SIZE)
                    fresh += page.hits
                    more = page.hasMore
                    if (!more) break
                }
                hits = fresh
                hasMore = more
                loadedAt = clock.instant()
                publish()
                when (val action = SearchTap.afterRefresh(docId, fresh)) {
                    is SearchTap.Action.Open -> channel.trySend(SearchEvent.OpenUrl(data.absolute(action.url)))
                    else -> channel.trySend(SearchEvent.DocGone)
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                channel.trySend(SearchEvent.Failed(e.error.toLoadError()))
            }
        }
    }

    // --- dictation (permission is handled by the screen) ---

    fun onMic() {
        if (dictating) {
            dictating = false
            dictation.stop()
            publish()
            return
        }
        dictating = true
        publish()
        dictation.start(
            object : Dictation.Listener {
                override fun onPartial(text: String) {
                    if (!dictating) return
                    query = text
                    publish()
                }

                override fun onFinal(text: String) {
                    if (!dictating) return
                    dictating = false
                    onQueryChange(text)
                }

                override fun onError(error: DictationError) {
                    dictating = false
                    publish()
                    channel.trySend(
                        when (error) {
                            DictationError.NO_SPEECH -> SearchEvent.NoSpeech
                            DictationError.PERMISSION -> SearchEvent.MicDenied
                            DictationError.UNAVAILABLE -> SearchEvent.DictationUnavailable
                            DictationError.OTHER -> SearchEvent.DictationFailed
                        },
                    )
                }
            },
        )
    }

    fun dictationDenied() {
        channel.trySend(SearchEvent.MicDenied)
    }

    // --- plumbing ---

    private fun ApiError.toProblem(): SearchProblem = when {
        this is ApiError.Conflict && code == "SEARCH_DISABLED" -> SearchProblem.Disabled
        this is ApiError.Validation -> SearchProblem.Syntax(message)
        else -> SearchProblem.Load(toLoadError())
    }

    private fun publish() {
        _state.value = snapshot()
    }

    private fun snapshot() = SearchUiState(
        query, kind, loading, loadingMore, loadMoreFailed, problem, hits, hasMore, searched, searchedQuery, dictating,
    )

    companion object {
        const val DEBOUNCE_MS = 300L
        const val MIN_QUERY = 2
        const val PAGE_SIZE = 20
        const val LOAD_MORE_DISTANCE = 5
    }
}
