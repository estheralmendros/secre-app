package es.secre.ui.inbox

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiException
import es.secre.core.api.EmailItem
import es.secre.core.api.Level
import es.secre.core.api.LevelCounts
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.domain.CountLabels
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

/** The quick-actions sheet: waiting for `GET /inbox/{id}`, ready with its rows, or failed. */
sealed interface SheetUi {
    val email: EmailItem

    data class Loading(override val email: EmailItem) : SheetUi
    data class Ready(override val email: EmailItem, val model: QuickModel) : SheetUi
    data class Failed(override val email: EmailItem, val error: LoadError) : SheetUi
}

/** One-shot messages for the snackbar. */
sealed interface InboxEvent {
    /** The change was applied; [undo] is the inverse, null when nothing changed. */
    data class Done(val undo: QuickActions.ListChange?) : InboxEvent
    data object Undone : InboxEvent
    data class Failed(val error: LoadError) : InboxEvent
}

data class InboxUiState(
    val segment: Level = Level.VIP,
    val segmentLabels: List<String> = CountLabels.segments(null),
    val loading: Boolean = true,
    val error: LoadError? = null,
    val emails: List<EmailItem> = emptyList(),
    val loadingMore: Boolean = false,
    val sheet: SheetUi? = null,
    /** Public domain waiting for the "Silenciar dominio" confirmation. */
    val confirmDomain: String? = null,
)

/**
 * Bandeja: one segment at a time, paged by `before_id`, counts for the labels from the newest response.
 * The selected segment lives in [saved] (survives process death); [initialLevel] is the route argument.
 * [register] is `graph.refresh.register("inbox", it)` (topics inbox, lists).
 */
class InboxViewModel(
    private val data: InboxData,
    private val saved: SavedStateHandle,
    initialLevel: String,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val lock = Any()

    private var segment: Level = parse(saved.get<String>(KEY)) ?: parse(initialLevel) ?: Level.VIP
    private var counts: LevelCounts? = null
    private var emails: List<EmailItem> = emptyList()
    private var nextBefore: Long? = null
    private var pages = 0
    private var loaded = false
    private var loading = true
    private var loadingMore = false
    private var error: LoadError? = null
    private var sheet: SheetUi? = null
    private var confirmDomain: String? = null
    private var busy = false

    /** Bumped on every segment switch; late responses of an older one are dropped. */
    private var generation = 0

    private val _state = MutableStateFlow(snapshot())
    val state: StateFlow<InboxUiState> = _state.asStateFlow()

    private val channel = Channel<InboxEvent>(Channel.UNLIMITED)
    val events: Flow<InboxEvent> = channel.receiveAsFlow()

    private val registration = register(
        mapOf(
            Topic.INBOX to { reload() },
            Topic.LISTS to { reload() },
        ),
    )

    init {
        viewModelScope.launch { loadFirst(generation, segment) }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() {
        registration.close()
        channel.close()
    }

    // --- list ---

    fun selectSegment(level: Level) {
        val gen: Int
        synchronized(lock) {
            if (level == segment) return
            segment = level
            saved[KEY] = level.wire
            gen = ++generation
            resetList()
            publish()
        }
        viewModelScope.launch { loadFirst(gen, level) }
    }

    fun retry() {
        val gen: Int
        val level: Level
        synchronized(lock) {
            error = null
            loading = true
            gen = generation
            level = segment
            publish()
        }
        viewModelScope.launch { loadFirst(gen, level) }
    }

    /** Index into the current list of the last visible mail; loads the next page 5 items before the end. */
    fun onVisibleIndex(index: Int) {
        val gen: Int
        val level: Level
        val before: Long
        synchronized(lock) {
            val next = nextBefore ?: return
            if (!loaded || loadingMore || index < emails.size - LOAD_MORE_DISTANCE) return
            loadingMore = true
            gen = generation
            level = segment
            before = next
            publish()
        }
        viewModelScope.launch {
            val result = attempt { data.page(level, before, PAGE_SIZE) }
            synchronized(lock) {
                if (gen != generation) return@launch
                loadingMore = false
                result.onSuccess { page ->
                    val known = emails.mapTo(HashSet()) { it.id }
                    emails = emails + page.emails.filter { it.id !in known }
                    nextBefore = page.nextBeforeId
                    pages++
                    counts = page.counts
                }
                publish()
            }
            result.exceptionOrNull()?.let { channel.trySend(InboxEvent.Failed(it.loadError())) }
        }
    }

    private suspend fun loadFirst(gen: Int, level: Level) {
        val result = attempt { data.page(level, null, PAGE_SIZE) }
        synchronized(lock) {
            if (gen != generation) return
            loading = false
            result.onSuccess { page ->
                emails = page.emails
                nextBefore = page.nextBeforeId
                counts = page.counts
                pages = 1
                loaded = true
                error = null
            }.onFailure { if (!loaded) error = it.loadError() }
            publish()
        }
    }

    /** Topic reload: re-fetches as many pages as are loaded; throws on failure so the coordinator marks it stale. */
    private suspend fun reload() {
        val gen: Int
        val level: Level
        val wanted: Int
        val isLoaded: Boolean
        synchronized(lock) {
            gen = generation
            level = segment
            wanted = pages
            isLoaded = loaded
        }
        if (!isLoaded) {
            loadFirst(gen, level)
            return
        }
        val fetched = mutableListOf<EmailItem>()
        var before: Long? = null
        var latest: LevelCounts? = null
        for (i in 0 until wanted) {
            val page = data.page(level, before, PAGE_SIZE)
            fetched += page.emails
            before = page.nextBeforeId
            latest = page.counts
            if (before == null) break
        }
        synchronized(lock) {
            if (gen != generation) return
            emails = fetched.distinctBy { it.id }
            nextBefore = before
            counts = latest
            publish()
        }
    }

    private fun resetList() {
        emails = emptyList()
        nextBefore = null
        pages = 0
        loaded = false
        loading = true
        loadingMore = false
        error = null
    }

    // --- quick actions ---

    fun openActions(email: EmailItem) {
        synchronized(lock) {
            sheet = SheetUi.Loading(email)
            publish()
        }
        viewModelScope.launch {
            val result = attempt { data.detail(email.id) }
            synchronized(lock) {
                if (sheet?.email?.id != email.id) return@launch
                sheet = result.fold(
                    onSuccess = { SheetUi.Ready(email, QuickActions.model(it.email.fromAddr, it.email.reason, it.match)) },
                    onFailure = { SheetUi.Failed(email, it.loadError()) },
                )
                publish()
            }
        }
    }

    fun closeActions() {
        synchronized(lock) {
            sheet = null
            confirmDomain = null
            publish()
        }
    }

    fun onAction(kind: QuickKind) {
        val request: QuickActions.ListChange
        synchronized(lock) {
            val ready = sheet as? SheetUi.Ready ?: return
            val row = ready.model.rows.firstOrNull { it.kind == kind } ?: return
            if (row.confirmPublicDomain) {
                confirmDomain = ready.model.domain
                publish()
                return
            }
            request = QuickActions.request(kind, ready.model)
        }
        apply(request)
    }

    fun confirmDomainMute() {
        val request: QuickActions.ListChange
        synchronized(lock) {
            val ready = sheet as? SheetUi.Ready ?: return
            request = QuickActions.request(QuickKind.MUTE_DOMAIN, ready.model)
        }
        apply(request)
    }

    fun cancelDomainMute() {
        synchronized(lock) {
            confirmDomain = null
            publish()
        }
    }

    fun undo(change: QuickActions.ListChange) {
        viewModelScope.launch {
            attempt { data.change(change) }
                .onSuccess { channel.trySend(InboxEvent.Undone) }
                .onFailure { channel.trySend(InboxEvent.Failed(it.loadError())) }
        }
    }

    private fun apply(request: QuickActions.ListChange) {
        synchronized(lock) {
            if (busy) return
            busy = true
            sheet = null
            confirmDomain = null
            publish()
        }
        viewModelScope.launch {
            val result = attempt { data.change(request) }
            synchronized(lock) { busy = false }
            result
                .onSuccess { channel.trySend(InboxEvent.Done(QuickActions.inverse(it))) }
                .onFailure { channel.trySend(InboxEvent.Failed(it.loadError())) }
        }
    }

    // --- plumbing ---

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

    private fun snapshot() = InboxUiState(
        segment = segment,
        segmentLabels = CountLabels.segments(counts),
        loading = loading,
        error = error,
        emails = emails,
        loadingMore = loadingMore,
        sheet = sheet,
        confirmDomain = confirmDomain,
    )

    private fun parse(wire: String?): Level? = Level.entries.firstOrNull { it.wire == wire }

    companion object {
        const val PAGE_SIZE = 30
        const val LOAD_MORE_DISTANCE = 5
        const val KEY = "segment"
    }
}
