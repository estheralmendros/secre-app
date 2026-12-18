package es.secre.ui.rules

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiException
import es.secre.core.api.ContextDto
import es.secre.core.api.InvalidRule
import es.secre.core.api.RuleItem
import es.secre.core.api.RunItem
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.domain.ModeNames
import es.secre.ui.common.LoadError
import es.secre.ui.common.UiText
import es.secre.ui.common.toLoadError
import java.time.Clock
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

data class RulesUiState(
    val loading: Boolean = true,
    val error: LoadError? = null,
    val subtitle: UiText? = null,
    val cards: List<RuleCardUi> = emptyList(),
    val invalid: List<InvalidCardUi> = emptyList(),
    val why: List<WhyRowUi> = emptyList(),
)

/** One-shot messages for the snackbar. */
sealed interface RulesEvent {
    data class ToggleFailed(val error: LoadError) : RulesEvent
}

/**
 * Reglas: rules + the 2 latest runs (+ context for mode names) in parallel, topics `rules` and `runs`.
 * Toggles are optimistic: [overrides] holds the flipped `enabled` of rules with a request in flight, which
 * also survives a reload that lands meanwhile. [register] is `graph.refresh.register("rules", it)`.
 */
class RulesViewModel(
    private val data: RulesData,
    clock: Clock,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val presenter = RulesPresenter(clock)
    private val lock = Any()

    private var rules: List<RuleItem> = emptyList()
    private var invalid: List<InvalidRule> = emptyList()
    private var runs: List<RunItem> = emptyList()
    private var context: ContextDto? = null
    private var loaded = false
    private var loading = true
    private var error: LoadError? = null
    private val overrides = HashMap<String, Boolean>()

    private val _state = MutableStateFlow(snapshot())
    val state: StateFlow<RulesUiState> = _state.asStateFlow()

    private val channel = Channel<RulesEvent>(Channel.UNLIMITED)
    val events: Flow<RulesEvent> = channel.receiveAsFlow()

    private val registration = register(
        mapOf(
            Topic.RULES to {
                val page = data.rules()
                synchronized(lock) {
                    rules = page.rules
                    invalid = page.invalid
                    publish()
                }
            },
            Topic.RUNS to {
                val page = data.runs()
                synchronized(lock) {
                    runs = page.runs
                    publish()
                }
            },
        ),
    )

    init {
        viewModelScope.launch { loadAll() }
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
        viewModelScope.launch { loadAll() }
    }

    private suspend fun loadAll() {
        val result = try {
            coroutineScope {
                val r = async { data.rules() }
                val u = async { data.runs() }
                val c = async { runCatching { data.context() }.onFailure { if (it is CancellationException) throw it } }
                Triple(r.await(), u.await(), c.await().getOrNull())
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: ApiException) {
            synchronized(lock) {
                loading = false
                if (!loaded) error = e.error.toLoadError()
                publish()
            }
            return
        }
        synchronized(lock) {
            rules = result.first.rules
            invalid = result.first.invalid
            runs = result.second.runs
            context = result.third ?: context
            loaded = true
            loading = false
            error = null
            publish()
        }
    }

    /** Flips [id] now and confirms with the server; one request per rule, taps meanwhile are ignored. */
    fun toggle(id: String) {
        synchronized(lock) {
            val current = rules.firstOrNull { it.id == id } ?: return
            if (id in overrides) return
            overrides[id] = !current.enabled
            publish()
        }
        viewModelScope.launch {
            val result = try {
                Result.success(data.toggle(id))
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                Result.failure(e)
            }
            synchronized(lock) {
                overrides.remove(id)
                result.onSuccess { updated -> rules = rules.map { if (it.id == id) updated else it } }
                publish()
            }
            (result.exceptionOrNull() as? ApiException)?.let { e ->
                channel.trySend(RulesEvent.ToggleFailed(e.error.toLoadError()))
            }
        }
    }

    /** Caller holds [lock]. */
    private fun publish() {
        _state.value = snapshot()
    }

    private fun snapshot(): RulesUiState {
        val shown = rules.map { r -> overrides[r.id]?.let { r.copy(enabled = it) } ?: r }
        val modes = ModeNames.map(context?.modes.orEmpty())
        return RulesUiState(
            loading = loading,
            error = error,
            subtitle = presenter.subtitle(shown),
            cards = shown.map(presenter::card),
            invalid = invalid.map(presenter::invalid),
            why = presenter.why(runs, shown, modes),
        )
    }
}
