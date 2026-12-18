package es.secre.ui.history

import androidx.lifecycle.ViewModel
import es.secre.core.api.ContextDto
import es.secre.core.api.RulesPage
import es.secre.core.api.RunsPage
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiException
import es.secre.core.api.RunItem
import es.secre.domain.ModeNames
import es.secre.ui.common.toLoadError
import java.time.Clock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

data class PickerRule(val id: String, val title: String)

sealed interface HistoryEvent {
    data class LoadMoreFailed(val error: LoadError) : HistoryEvent
}

data class RunHistoryUiState(
    val loading: Boolean = true,
    val error: LoadError? = null,
    val groups: List<DayGroupUi> = emptyList(),
    val empty: Boolean = false,
    val endReached: Boolean = false,
    val loadingMore: Boolean = false,
    /** The last page request failed: the screen offers "Reintentar" (the scroll position alone would not re-trigger it). */
    val loadMoreFailed: Boolean = false,
    val rule: String? = null,
    val ruleTitle: String? = null,
    val includeAll: Boolean = false,
    val pickerOpen: Boolean = false,
    val pickerRules: List<PickerRule> = emptyList(),
    val expanded: Set<Long> = emptySet(),
)

/**
 * Historial: keyset-paginated runs (30 per page, `before=next_before`), optional rule filter and the
 * "Incluir las que no se aplicaron" switch. Rule titles and mode names load alongside the first page; a
 * failure there is not fatal. [register] is `graph.refresh.register("history", it)` (topic runs).
 */
class RunHistoryViewModel(
    private val data: RunHistoryData,
    initialRule: String?,
    clock: Clock,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val presenter = RunHistoryPresenter(clock)
    private val lock = Any()

    private var runs: List<RunItem> = emptyList()
    private var nextBefore: Long? = null
    private var loaded = false
    private var loading = true
    private var loadingMore = false
    private var loadMoreFailed = false
    private var error: LoadError? = null
    private var rule: String? = initialRule
    private var includeAll = false
    private var pickerOpen = false
    private var expanded: Set<Long> = emptySet()
    private var titles: Map<String, String> = emptyMap()
    private var pickerRules: List<PickerRule> = emptyList()
    private var modes: Map<String, String> = emptyMap()

    /** Rows grouped and phrased once per change of [runs]/[titles]/[modes]; expand and picker taps reuse them. */
    private var groups: List<DayGroupUi> = emptyList()

    /** Bumped by every filter change; a response that started under an older one is dropped. */
    private var generation = 0

    private val _state = MutableStateFlow(snapshot())
    val state: StateFlow<RunHistoryUiState> = _state.asStateFlow()

    private val channel = Channel<HistoryEvent>(Channel.UNLIMITED)
    val events: Flow<HistoryEvent> = channel.receiveAsFlow()

    private val registration = register(mapOf(Topic.RUNS to { refresh() }))

    init {
        viewModelScope.launch { loadFirst() }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() {
        registration.close()
        channel.close()
    }

    fun retry() {
        synchronized(lock) {
            error = null
            loading = true
            publish()
        }
        viewModelScope.launch { loadFirst() }
    }

    private fun statuses(): Set<String>? = if (includeAll) null else DEFAULT_STATUSES

    private suspend fun loadFirst() {
        val (gen, ruleNow, statusNow) = synchronized(lock) { Triple(generation, rule, statuses()) }
        val result = try {
            coroutineScope {
                val page = async { data.runs(ruleNow, statusNow, null, PAGE_SIZE) }
                val r = async { runCatching { data.rules() }.onFailure { if (it is CancellationException) throw it } }
                val c = async { runCatching { data.context() }.onFailure { if (it is CancellationException) throw it } }
                Triple(page.await(), r.await().getOrNull(), c.await().getOrNull())
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiException) {
            synchronized(lock) {
                if (gen != generation) return
                loading = false
                if (!loaded) error = e.error.toLoadError()
                publish()
            }
            return
        }
        synchronized(lock) {
            result.second?.let { page ->
                titles = page.rules.associate { it.id to it.description.ifBlank { it.id } }
                pickerRules = page.rules.map { PickerRule(it.id, it.description.ifBlank { it.id }) }
            }
            result.third?.let { modes = ModeNames.map(it.modes) }
            if (gen != generation) {
                regroup()
                publish()
                return
            }
            runs = result.first.runs
            nextBefore = result.first.nextBefore
            loaded = true
            loading = false
            error = null
            regroup()
            publish()
        }
    }

    fun loadMore() {
        val (gen, ruleNow, statusNow, before) = synchronized(lock) {
            val cursor = nextBefore
            if (!loaded || loadingMore || cursor == null) return
            loadingMore = true
            loadMoreFailed = false
            publish()
            Quad(generation, rule, statuses(), cursor)
        }
        viewModelScope.launch {
            val result = try {
                Result.success(data.runs(ruleNow, statusNow, before, PAGE_SIZE))
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                Result.failure(e)
            }
            synchronized(lock) {
                if (gen != generation) return@launch
                loadingMore = false
                loadMoreFailed = result.isFailure
                result.onSuccess { page ->
                    val known = runs.mapTo(HashSet()) { it.id }
                    runs = runs + page.runs.filter { it.id !in known }
                    nextBefore = page.nextBefore
                    regroup()
                }
                publish()
                (result.exceptionOrNull() as? ApiException)?.let { e ->
                    channel.trySend(HistoryEvent.LoadMoreFailed(e.error.toLoadError()))
                }
            }
        }
    }

    /**
     * Topic `runs`: the fresh first page is merged by id. Runs are inserted as `running` and finish later, and a
     * slower run can match the filter after newer ones, so rows already loaded are replaced (or dropped, if they
     * fall inside the page and are not in it) and new ones appear in id order. If the first page does not reach
     * the loaded rows, the list restarts.
     */
    private suspend fun refresh() {
        val (gen, ruleNow, statusNow) = synchronized(lock) { Triple(generation, rule, statuses()) }
        val page = data.runs(ruleNow, statusNow, null, PAGE_SIZE)
        synchronized(lock) {
            if (gen != generation) return
            val newest = runs.firstOrNull()?.id
            val overlaps = newest == null || page.runs.isEmpty() || page.runs.last().id <= newest
            if (!loaded || !overlaps || page.nextBefore == null) {
                runs = page.runs
                nextBefore = page.nextBefore
            } else {
                val oldestFresh = page.runs.last().id
                runs = page.runs + runs.filter { it.id < oldestFresh }
            }
            loaded = true
            loading = false
            error = null
            regroup()
            publish()
        }
    }

    fun selectRule(id: String?) {
        synchronized(lock) {
            pickerOpen = false
            if (id == rule) {
                publish()
                return
            }
            rule = id
            resetForFilterChange()
        }
        viewModelScope.launch { loadFirst() }
    }

    fun setIncludeAll(value: Boolean) {
        synchronized(lock) {
            if (value == includeAll) return
            includeAll = value
            resetForFilterChange()
        }
        viewModelScope.launch { loadFirst() }
    }

    /** Caller holds [lock]. */
    private fun resetForFilterChange() {
        generation++
        runs = emptyList()
        nextBefore = null
        loaded = false
        loading = true
        loadingMore = false
        loadMoreFailed = false
        error = null
        expanded = emptySet()
        regroup()
        publish()
    }

    fun toggleExpanded(id: Long) = synchronized(lock) {
        expanded = if (id in expanded) expanded - id else expanded + id
        publish()
    }

    fun openPicker() = synchronized(lock) {
        pickerOpen = true
        publish()
    }

    fun closePicker() = synchronized(lock) {
        pickerOpen = false
        publish()
    }

    /** Caller holds [lock]. */
    private fun regroup() {
        groups = presenter.groups(runs, titles, modes)
    }

    /** Caller holds [lock]. */
    private fun publish() {
        _state.value = snapshot()
    }

    private fun snapshot(): RunHistoryUiState = RunHistoryUiState(
        loading = loading,
        error = error,
        groups = groups,
        empty = loaded && !loading && error == null && runs.isEmpty(),
        endReached = loaded && nextBefore == null && runs.isNotEmpty(),
        loadingMore = loadingMore,
        loadMoreFailed = loadMoreFailed,
        rule = rule,
        ruleTitle = rule?.let { titles[it] ?: it },
        includeAll = includeAll,
        pickerOpen = pickerOpen,
        pickerRules = pickerRules,
        expanded = expanded,
    )

    private data class Quad(val gen: Int, val rule: String?, val statuses: Set<String>?, val before: Long)

    companion object {
        const val PAGE_SIZE = 30
        val DEFAULT_STATUSES = setOf("ok", "error", "dry_run")
    }
}
