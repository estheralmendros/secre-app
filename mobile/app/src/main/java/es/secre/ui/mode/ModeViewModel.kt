package es.secre.ui.mode

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiException
import es.secre.core.api.ContextDto
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import java.time.Clock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

data class ModeUiState(
    val loading: Boolean = true,
    val error: LoadError? = null,
    val header: ModeHeaderUi = ModeHeaderUi(ModeHeaderKind.NONE),
    val rows: List<ModeRowUi> = emptyList(),
    val selected: String? = null,
    val duration: ModeDuration = ModeDuration.HOUR_1,
    val maxHours: Int = 12,
    /** "Hasta mañana" is shown as "Hasta las 8:00" (it is still before 08:00 in Madrid). */
    val tomorrowIsToday: Boolean = false,
    val canClear: Boolean = false,
    val applying: Boolean = false,
    /** Failure of Aplicar / Volver a automático (the server's 422 message included); the sheet stays open. */
    val applyError: LoadError? = null,
) {
    val canApply: Boolean get() = selected != null && !applying && !loading
}

/** One-shot results; the screen closes the sheet (and shows the `capped` snackbar). */
sealed interface ModeEvent {
    data class Applied(val capped: Boolean) : ModeEvent
    data object Cleared : ModeEvent
}

/** Sheet "Modo": [register] is `graph.refresh.register("mode", it)` (topic `context`). */
class ModeViewModel(
    private val data: ModeData,
    private val clock: Clock,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val presenter = ModePresenter(clock)
    private val lock = Any()
    private var context: ContextDto? = null
    private var loaded = false

    private val _state = MutableStateFlow(ModeUiState(tomorrowIsToday = ModeDuration.tomorrowIsToday(clock.instant())))
    val state: StateFlow<ModeUiState> = _state.asStateFlow()

    private val channel = Channel<ModeEvent>(Channel.UNLIMITED)
    val events: Flow<ModeEvent> = channel.receiveAsFlow()

    private val registration = register(mapOf(Topic.CONTEXT to { adopt(data.context()) }))

    init {
        viewModelScope.launch { loadFirst() }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() = release()

    fun release() {
        registration.close()
        channel.close()
    }

    fun retry() {
        _state.value = _state.value.copy(loading = true, error = null)
        viewModelScope.launch { loadFirst() }
    }

    fun select(mode: String) = update { it.copy(selected = mode, applyError = null) }

    fun selectDuration(duration: ModeDuration) = update { it.copy(duration = duration, applyError = null) }

    fun apply() {
        val s = _state.value
        val mode = s.selected ?: return
        if (!s.canApply) return
        val until = s.duration.until(clock.instant())
        update { it.copy(applying = true, applyError = null) }
        viewModelScope.launch {
            val result = call { data.setMode(mode, until) }
            result.onSuccess { ctx ->
                adopt(ctx)
                update { it.copy(applying = false) }
                channel.trySend(ModeEvent.Applied(ctx.capped))
            }.onFailure { e -> update { it.copy(applying = false, applyError = (e as ApiException).error.toLoadError()) } }
        }
    }

    fun clear() {
        val s = _state.value
        if (!s.canClear || s.applying) return
        update { it.copy(applying = true, applyError = null) }
        viewModelScope.launch {
            val result = call { data.clearMode() }
            result.onSuccess { ctx ->
                adopt(ctx)
                update { it.copy(applying = false) }
                channel.trySend(ModeEvent.Cleared)
            }.onFailure { e -> update { it.copy(applying = false, applyError = (e as ApiException).error.toLoadError()) } }
        }
    }

    private suspend fun call(block: suspend () -> ContextDto): Result<ContextDto> = try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: ApiException) {
        Result.failure(e)
    }

    private suspend fun loadFirst() {
        try {
            adopt(data.context())
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiException) {
            update { it.copy(loading = false, error = if (loaded) null else e.error.toLoadError()) }
        }
    }

    /** Takes a fresh context; the user's pick survives reloads while it is still a known mode. */
    private fun adopt(ctx: ContextDto) {
        synchronized(lock) {
            context = ctx
            val rows = presenter.rows(ctx)
            val keep = _state.value.selected?.takeIf { sel -> rows.any { it.id == sel } }
            val initial = keep ?: ctx.mode.value?.takeIf { v -> rows.any { it.id == v } } ?: rows.firstOrNull()?.id
            loaded = true
            _state.value = _state.value.copy(
                loading = false,
                error = null,
                header = presenter.header(ctx),
                rows = rows,
                selected = initial,
                maxHours = ctx.overrideMaxHours,
                canClear = ctx.mode.override != null,
            )
        }
    }

    private fun update(f: (ModeUiState) -> ModeUiState) {
        synchronized(lock) { _state.value = f(_state.value) }
    }
}
