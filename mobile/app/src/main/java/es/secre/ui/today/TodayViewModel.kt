package es.secre.ui.today

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.CalendarNext
import es.secre.core.api.CalendarToday
import es.secre.core.api.ContextDto
import es.secre.core.api.EmailItem
import es.secre.core.api.InboxPage
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.domain.TextSegment
import es.secre.domain.TodaySummary
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import java.time.Clock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Everything Hoy draws. [loading] = nothing to show yet (skeleton); [error] is only set when there is no content
 * (after the first successful load a failed reload keeps the last content and the offline banner speaks).
 */
data class TodayUiState(
    val loading: Boolean = true,
    val error: LoadError? = null,
    val calendarEnabled: Boolean = true,
    val summary: List<TextSegment> = emptyList(),
    val modeChip: ModeChipUi? = null,
    val hero: HeroUi? = null,
    val freeSlot: FreeSlotUi? = null,
    val nextEvent: EventMiniUi? = null,
    val vip: List<VipRowUi> = emptyList(),
)

/**
 * Loads calendar/next, calendar/today, the VIP page and the context in parallel and keeps one
 * [RefreshRegistration] (topics inbox, calendar, context). [register] is `graph.refresh.register("today", it)`.
 */
class TodayViewModel(
    private val data: TodayData,
    private val clock: Clock,
    private val related: RelatedMemory,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val presenter = TodayPresenter(clock)
    private val lock = Any()

    private var next: CalendarNext? = null
    private var today: CalendarToday? = null
    private var inbox: List<EmailItem> = emptyList()
    private var context: ContextDto? = null
    private var calendarEnabled = true
    private var loaded = false
    private var loading = true
    private var error: LoadError? = null

    private val _state = MutableStateFlow(TodayUiState())
    val state: StateFlow<TodayUiState> = _state.asStateFlow()

    private val registration = register(
        mapOf(
            Topic.INBOX to { reload { reloadInbox() } },
            Topic.CALENDAR to { reload { reloadCalendar() } },
            Topic.CONTEXT to { reload { reloadContext() } },
        ),
    )

    init {
        viewModelScope.launch { loadAll() }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    /** "Reintentar" on the error state. */
    fun retry() {
        synchronized(lock) {
            loading = true
            error = null
            publish()
        }
        viewModelScope.launch { loadAll() }
    }

    override fun onCleared() = registration.close()

    private suspend fun <T> attempt(block: suspend () -> T): Result<T> = try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: ApiException) {
        Result.failure(e)
    }

    private fun Throwable.loadError(): LoadError = (this as? ApiException)?.error?.toLoadError() ?: LoadError.Unexpected

    private fun Throwable.calendarDisabled(): Boolean =
        ((this as? ApiException)?.error as? ApiError.Conflict)?.code == CALENDAR_DISABLED

    private suspend fun loadAll() {
        val loadedAll = coroutineScope {
            val nd = async { attempt { data.next() } }
            val td = async { attempt { data.today() } }
            val vd = async { attempt { data.vip() } }
            val cd = async { attempt { data.context() } }
            Fetched(nd.await(), td.await(), vd.await(), cd.await())
        }
        val (n, t, v, c) = loadedAll
        synchronized(lock) {
            var firstError: LoadError? = null
            fun note(e: Throwable) {
                if (firstError == null) firstError = e.loadError()
            }
            val disabled = n.exceptionOrNull()?.calendarDisabled() == true || t.exceptionOrNull()?.calendarDisabled() == true
            if (disabled) {
                calendarEnabled = false
                next = null
                today = null
            } else {
                calendarEnabled = true
                n.onSuccess { next = it }.onFailure(::note)
                t.onSuccess { today = it }.onFailure(::note)
            }
            v.onSuccess { inbox = it.emails }.onFailure(::note)
            c.onSuccess { context = it }.onFailure(::note)
            loading = false
            if (firstError == null) loaded = true
            error = if (loaded) null else firstError
            publish()
        }
    }

    /** Until the first complete load, a topic reload is a full load (it also clears the error screen). */
    private suspend fun reload(block: suspend () -> Unit) {
        if (!loaded) loadAll() else block()
    }

    private suspend fun reloadInbox() {
        val page = data.vip()
        synchronized(lock) {
            inbox = page.emails
            publish()
        }
    }

    private suspend fun reloadContext() {
        val ctx = data.context()
        synchronized(lock) {
            context = ctx
            publish()
        }
    }

    private suspend fun reloadCalendar() {
        val (n, t) = coroutineScope {
            val nd = async { attempt { data.next() } }
            val td = async { attempt { data.today() } }
            nd.await() to td.await()
        }
        synchronized(lock) {
            if (n.exceptionOrNull()?.calendarDisabled() == true || t.exceptionOrNull()?.calendarDisabled() == true) {
                calendarEnabled = false
                next = null
                today = null
                publish()
                return
            }
            calendarEnabled = true
            n.onSuccess { next = it }
            t.onSuccess { today = it }
            publish()
        }
        (n.exceptionOrNull() ?: t.exceptionOrNull())?.let { throw it }
    }

    /** Caller holds [lock]. */
    private fun publish() {
        val enabled = calendarEnabled
        val vip = presenter.vip(inbox)
        val hero = if (enabled) presenter.hero(next) else null
        related.set(if (enabled && next?.event != null) RelatedSnapshot(next!!.event!!.title, next!!.related) else null)
        _state.value = TodayUiState(
            loading = loading,
            error = error,
            calendarEnabled = enabled,
            summary = TodaySummary.segments(clock.instant(), next, enabled, vip.recent, vip.capped),
            modeChip = presenter.modeChip(context),
            hero = hero,
            freeSlot = if (enabled) presenter.freeSlot(today) else null,
            nextEvent = if (enabled) presenter.nextEvent(today, hero?.eventId) else null,
            vip = vip.rows,
        )
    }

    private data class Fetched(
        val next: Result<CalendarNext>,
        val today: Result<CalendarToday>,
        val vip: Result<InboxPage>,
        val context: Result<ContextDto>,
    )

    private companion object {
        const val CALENDAR_DISABLED = "CALENDAR_DISABLED"
    }
}
