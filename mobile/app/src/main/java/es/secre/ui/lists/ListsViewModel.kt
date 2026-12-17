package es.secre.ui.lists

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.domain.PublicDomains
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import es.secre.ui.inbox.QuickActions
import java.util.Locale
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

/** Why the add row refuses a value: caught on the phone, or the server's own 422 message. */
sealed interface AddError {
    data class Invalid(val problem: ValueProblem) : AddError
    data class Server(val message: String) : AddError
}

data class ListRow(val value: String, val hint: RowHint?)

sealed interface ListsEvent {
    data object Added : ListsEvent

    /** [undo] re-adds the removed value; null when nothing changed. */
    data class Removed(val undo: QuickActions.ListChange?) : ListsEvent
    data object Undone : ListsEvent
    data class Failed(val error: LoadError) : ListsEvent
}

data class ListsUiState(
    val tab: ListKind = ListKind.VIP,
    val labels: List<String> = ListsPresenter.labels(emptyMap()),
    val loading: Boolean = true,
    val error: LoadError? = null,
    val rows: List<ListRow> = emptyList(),
    val total: Int = 0,
    val showFilter: Boolean = false,
    val filter: String = "",
    val input: String = "",
    val addError: AddError? = null,
    /** Public domain waiting for the Silenciados confirmation. */
    val confirmDomain: String? = null,
)

object ListsPresenter {
    const val FILTER_THRESHOLD = 20

    /** "VIP · n"; plain names until the counts are known. */
    fun labels(values: Map<ListKind, List<String>>): List<String> = listOf(
        ListKind.VIP to "VIP", ListKind.MUTED to "Silenciados", ListKind.PATTERNS to "Patrones",
    ).map { (kind, name) -> values[kind]?.let { "$name · ${it.size}" } ?: name }

    fun rows(kind: ListKind, values: List<String>, filter: String): List<ListRow> {
        val needle = filter.trim().lowercase(Locale.ROOT)
        return values
            .filter { needle.isEmpty() || it.lowercase(Locale.ROOT).contains(needle) }
            .map { ListRow(it, if (kind == ListKind.MUTED) ListValueValidator.hint(it) else null) }
    }
}

/**
 * Listas: three lists loaded together, one tab visible. [initialTab] is the route argument.
 * [register] is `graph.refresh.register("lists", it)` (topic lists).
 */
class ListsViewModel(
    private val data: ListsData,
    initialTab: String?,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val lock = Any()

    private var tab = ListKind.fromWire(initialTab) ?: ListKind.VIP
    private var values: Map<ListKind, List<String>> = emptyMap()
    private var loading = true
    private var error: LoadError? = null
    private var filter = ""
    private var input = ""
    private var addError: AddError? = null
    private var confirmDomain: String? = null
    private var pendingValue: String? = null
    private var busy = false

    private val _state = MutableStateFlow(snapshot())
    val state: StateFlow<ListsUiState> = _state.asStateFlow()

    private val channel = Channel<ListsEvent>(Channel.UNLIMITED)
    val events: Flow<ListsEvent> = channel.receiveAsFlow()

    private val registration = register(mapOf(Topic.LISTS to { reload() }))

    init {
        viewModelScope.launch { initialLoad() }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() = release()

    fun release() {
        registration.close()
        channel.close()
    }

    private suspend fun fetchAll(): Map<ListKind, List<String>> = coroutineScope {
        ListKind.entries.map { kind -> async { kind to data.values(kind.wire) } }.associate { it.await() }
    }

    private suspend fun initialLoad() {
        val result = attempt { fetchAll() }
        synchronized(lock) {
            loading = false
            result.onSuccess { values = it; error = null }.onFailure { error = it.loadError() }
            publish()
        }
    }

    /** Topic reload: throws on failure so the coordinator marks the topic stale. */
    private suspend fun reload() {
        val fresh = fetchAll()
        synchronized(lock) {
            values = fresh
            error = null
            publish()
        }
    }

    fun retry() {
        synchronized(lock) {
            error = null
            loading = true
            publish()
        }
        viewModelScope.launch { initialLoad() }
    }

    fun selectTab(kind: ListKind) {
        synchronized(lock) {
            if (kind == tab) return
            tab = kind
            filter = ""
            input = ""
            addError = null
            confirmDomain = null
            publish()
        }
    }

    fun setFilter(text: String) = synchronized(lock) { filter = text; publish() }

    fun setInput(text: String) = synchronized(lock) {
        input = text
        addError = null
        publish()
    }

    fun add() {
        val kind: ListKind
        val value: String
        synchronized(lock) {
            if (busy) return
            kind = tab
            when (val check = ListValueValidator.check(kind, input)) {
                is ValueCheck.Bad -> {
                    addError = AddError.Invalid(check.problem)
                    publish()
                    return
                }
                is ValueCheck.Ok -> value = check.value
            }
            if (kind == ListKind.MUTED && '@' !in value && PublicDomains.contains(value)) {
                confirmDomain = value
                pendingValue = value
                publish()
                return
            }
        }
        send(kind, QuickActions.ListChange(kind.wire, listOf(value), emptyList()), fromAddRow = true)
    }

    fun confirmDomain() {
        val value: String
        synchronized(lock) {
            value = pendingValue ?: return
            pendingValue = null
            confirmDomain = null
            publish()
        }
        send(ListKind.MUTED, QuickActions.ListChange(ListKind.MUTED.wire, listOf(value), emptyList()), fromAddRow = true)
    }

    fun cancelDomain() {
        synchronized(lock) {
            pendingValue = null
            confirmDomain = null
            publish()
        }
    }

    fun remove(value: String) {
        val kind = synchronized(lock) { tab }
        send(kind, QuickActions.ListChange(kind.wire, emptyList(), listOf(value)), fromAddRow = false)
    }

    fun undo(change: QuickActions.ListChange) {
        val kind = ListKind.fromWire(change.list) ?: return
        viewModelScope.launch {
            attempt { data.change(change) }
                .onSuccess { applyResult(kind, it.values) ; channel.trySend(ListsEvent.Undone) }
                .onFailure { channel.trySend(ListsEvent.Failed(it.loadError())) }
        }
    }

    private fun send(kind: ListKind, change: QuickActions.ListChange, fromAddRow: Boolean) {
        synchronized(lock) {
            if (busy) return
            busy = true
        }
        viewModelScope.launch {
            val result = attempt { data.change(change) }
            synchronized(lock) { busy = false }
            result.onSuccess { r ->
                synchronized(lock) {
                    if (fromAddRow) {
                        input = ""
                        addError = null
                    }
                }
                applyResult(kind, r.values)
                channel.trySend(if (fromAddRow) ListsEvent.Added else ListsEvent.Removed(QuickActions.inverse(r)))
            }.onFailure { e ->
                val api = (e as? ApiException)?.error
                if (fromAddRow && api is ApiError.Validation) {
                    synchronized(lock) { addError = AddError.Server(api.message); publish() }
                } else {
                    channel.trySend(ListsEvent.Failed(e.loadError()))
                }
            }
        }
    }

    private fun applyResult(kind: ListKind, newValues: List<String>) = synchronized(lock) {
        values = values + (kind to newValues)
        publish()
    }

    private suspend fun <T> attempt(block: suspend () -> T): Result<T> = try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: ApiException) {
        Result.failure(e)
    }

    private fun Throwable.loadError(): LoadError = (this as? ApiException)?.error?.toLoadError() ?: LoadError.Unexpected

    /** Caller holds [lock]. */
    private fun publish() {
        _state.value = snapshot()
    }

    private fun snapshot(): ListsUiState {
        val current = values[tab].orEmpty()
        return ListsUiState(
            tab = tab,
            labels = ListsPresenter.labels(values),
            loading = loading,
            error = error,
            rows = ListsPresenter.rows(tab, current, filter),
            total = current.size,
            showFilter = current.size > ListsPresenter.FILTER_THRESHOLD,
            filter = filter,
            input = input,
            addError = addError,
            confirmDomain = confirmDomain,
        )
    }
}
