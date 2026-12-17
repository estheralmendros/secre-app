package es.secre.ui.email

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.EmailDetail
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.core.time.ClockTimes
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import es.secre.ui.inbox.InboxEvent
import es.secre.ui.inbox.QuickActions
import es.secre.ui.inbox.QuickData
import es.secre.ui.inbox.QuickKind
import es.secre.ui.inbox.QuickModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

data class EmailDetailUiState(
    val loading: Boolean = true,
    /** 404: the mail is past the retention time. */
    val notFound: Boolean = false,
    val error: LoadError? = null,
    val model: EmailDetailModel? = null,
    /** Same rows as Bandeja's sheet, from the fresh `match`. */
    val quick: QuickModel? = null,
    val confirmDomain: String? = null,
)

/**
 * Email detail: one `GET /inbox/{id}`; the actions reuse [QuickActions] and [InboxEvent] and re-fetch afterwards.
 * [register] is `graph.refresh.register("email", it)` (topics inbox, lists).
 */
class EmailDetailViewModel(
    private val id: Long,
    private val data: QuickData,
    private val times: ClockTimes,
    private val noSubject: String,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val lock = Any()
    private var current = EmailDetailUiState()
    private var busy = false

    private val _state = MutableStateFlow(current)
    val state: StateFlow<EmailDetailUiState> = _state.asStateFlow()

    private val channel = Channel<InboxEvent>(Channel.UNLIMITED)
    val events: Flow<InboxEvent> = channel.receiveAsFlow()

    private val registration = register(mapOf(Topic.INBOX to { refetch() }, Topic.LISTS to { refetch() }))

    init {
        viewModelScope.launch { load() }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() = release()

    fun release() {
        registration.close()
        channel.close()
    }

    fun retry() {
        update { it.copy(loading = true, error = null) }
        viewModelScope.launch { load() }
    }

    private suspend fun load() {
        val result = attempt { data.detail(id) }
        result.onSuccess { applyDetail(it) }.onFailure { e ->
            val api = (e as? ApiException)?.error
            update {
                if (api is ApiError.NotFound) it.copy(loading = false, notFound = true, model = null, quick = null, error = null)
                else if (it.model != null) it.copy(loading = false)
                else it.copy(loading = false, error = e.loadError())
            }
        }
    }

    /** Topic or post-action reload: throws on failure (not 404) so the coordinator marks the topic stale. */
    private suspend fun refetch() {
        try {
            applyDetail(data.detail(id))
        } catch (e: ApiException) {
            if (e.error is ApiError.NotFound) {
                update { it.copy(loading = false, notFound = true, model = null, quick = null) }
            } else {
                throw e
            }
        }
    }

    private fun applyDetail(detail: EmailDetail) = update {
        it.copy(
            loading = false,
            notFound = false,
            error = null,
            model = EmailDetailPresenter.of(detail.email, times, noSubject),
            quick = QuickActions.model(detail.email.fromAddr, detail.email.reason, detail.match),
        )
    }

    fun onAction(kind: QuickKind) {
        val request: QuickActions.ListChange
        synchronized(lock) {
            val quick = current.quick ?: return
            val row = quick.rows.firstOrNull { it.kind == kind } ?: return
            if (row.confirmPublicDomain) {
                current = current.copy(confirmDomain = quick.domain)
                _state.value = current
                return
            }
            request = QuickActions.request(kind, quick)
        }
        apply(request)
    }

    fun confirmDomainMute() {
        val request: QuickActions.ListChange
        synchronized(lock) {
            val quick = current.quick ?: return
            request = QuickActions.request(QuickKind.MUTE_DOMAIN, quick)
        }
        apply(request)
    }

    fun cancelDomainMute() = update { it.copy(confirmDomain = null) }

    fun undo(change: QuickActions.ListChange) {
        viewModelScope.launch {
            attempt { data.change(change) }
                .onSuccess {
                    channel.trySend(InboxEvent.Undone)
                    reloadQuietly()
                }
                .onFailure { channel.trySend(InboxEvent.Failed(it.loadError())) }
        }
    }

    private fun apply(request: QuickActions.ListChange) {
        synchronized(lock) {
            if (busy) return
            busy = true
            current = current.copy(confirmDomain = null)
            _state.value = current
        }
        viewModelScope.launch {
            val result = attempt { data.change(request) }
            synchronized(lock) { busy = false }
            result
                .onSuccess {
                    channel.trySend(InboxEvent.Done(QuickActions.inverse(it)))
                    reloadQuietly()
                }
                .onFailure { channel.trySend(InboxEvent.Failed(it.loadError())) }
        }
    }

    /** Re-fetch after an action; a failure keeps the last content (the topic refresh will retry). */
    private suspend fun reloadQuietly() {
        attempt { refetch() }
    }

    private suspend fun <T> attempt(block: suspend () -> T): Result<T> = try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: ApiException) {
        Result.failure(e)
    }

    private fun Throwable.loadError(): LoadError = (this as? ApiException)?.error?.toLoadError() ?: LoadError.Unexpected

    private fun update(block: (EmailDetailUiState) -> EmailDetailUiState) = synchronized(lock) {
        current = block(current)
        _state.value = current
    }
}
