package es.secre.ui.editor

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.RulePut
import es.secre.core.api.RulesPage
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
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
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull

/** What the editor reads and writes; a seam so the ViewModel is tested without HTTP. */
interface RuleEditorData {
    suspend fun rules(): RulesPage
    suspend fun put(id: String, yaml: String): RulePut
}

/** Why the last save did not work (or what an invalid file reported when it was opened). */
sealed interface EditorError {
    /** 422 RULE_INVALID: [detail] is the parser's English message. */
    data class Invalid(val line: Int?, val detail: String) : EditorError

    /** 422 RULE_ID_MISMATCH: the server's message; the `id:` line is highlighted. */
    data class Mismatch(val message: String) : EditorError

    /** 413, other 422 and transport failures. */
    data class Failed(val error: LoadError) : EditorError
}

sealed interface EditorEvent {
    data class Saved(val created: Boolean) : EditorEvent
    data object Close : EditorEvent
}

data class RuleEditorUiState(
    val loading: Boolean = true,
    val loadError: LoadError? = null,
    val missing: Boolean = false,
    val isNew: Boolean = false,
    val ruleId: String = "",
    val idText: String = "",
    val idProblem: IdProblem? = null,
    val idMessage: String? = null,
    val text: String = "",
    val bytes: Int = 0,
    val showSize: Boolean = false,
    val tooLarge: Boolean = false,
    val dirty: Boolean = false,
    val saving: Boolean = false,
    val canSave: Boolean = false,
    val error: EditorError? = null,
    val highlightLine: Int? = null,
    val piBanner: Boolean = false,
    val confirmPi: Boolean = false,
    val confirmDiscard: Boolean = false,
)

/**
 * Editor of one rule file. [id] = existing rule, [invalidFile] = an unloadable `<id>.yml`, both null = new rule.
 * The Pi's parser is the only authority on validity: nothing is parsed here. [register] is
 * `graph.refresh.register("editor", it)` (topic rules, for the changed-on-the-Pi banner).
 */
class RuleEditorViewModel(
    private val data: RuleEditorData,
    id: String?,
    invalidFile: String?,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val lock = Any()
    private val isNew = id == null && invalidFile == null
    private val fixedId: String? = id ?: invalidFile?.removeSuffix(".yml")
    private val fileName: String? = invalidFile ?: id?.let { "$it.yml" }

    private var existing: Set<String> = emptySet()
    private var baseSource: String = ""
    private var textEdited = false
    private var piSource: String? = null
    private var piError: EditorError.Invalid? = null

    private val _state = MutableStateFlow(
        RuleEditorUiState(isNew = isNew, ruleId = fixedId.orEmpty(), text = if (isNew) RuleTemplate.text() else ""),
    )
    val state: StateFlow<RuleEditorUiState> = _state.asStateFlow()

    private val channel = Channel<EditorEvent>(Channel.UNLIMITED)
    val events: Flow<EditorEvent> = channel.receiveAsFlow()

    private val registration = register(mapOf(Topic.RULES to { reloadFromPi() }))

    init {
        load()
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() {
        registration.close()
        channel.close()
    }

    fun retry() {
        synchronized(lock) { _state.value = _state.value.copy(loading = true, loadError = null) }
        load()
    }

    private fun load() {
        viewModelScope.launch {
            val page = try {
                data.rules()
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                synchronized(lock) { _state.value = _state.value.copy(loading = false, loadError = e.error.toLoadError()) }
                return@launch
            }
            synchronized(lock) { applyInitial(page) }
        }
    }

    /** Caller holds [lock]. */
    private fun applyInitial(page: RulesPage) {
        existing = knownIds(page)
        if (isNew) {
            _state.value = recompute(_state.value.copy(loading = false, loadError = null))
            return
        }
        val rule = page.rules.firstOrNull { it.id == fixedId }
        val broken = page.invalid.firstOrNull { it.file == fileName }
        val source = rule?.source ?: broken?.source
        if (source == null) {
            _state.value = _state.value.copy(loading = false, loadError = null, missing = true)
            return
        }
        baseSource = source
        val error = broken?.let { EditorError.Invalid(it.line, it.error) }
        _state.value = recompute(
            _state.value.copy(loading = false, loadError = null, text = source, error = error, highlightLine = error?.line),
        )
    }

    private fun knownIds(page: RulesPage): Set<String> =
        page.rules.mapTo(HashSet()) { it.id } + page.invalid.map { it.file.removeSuffix(".yml") }

    private suspend fun reloadFromPi() {
        val page = data.rules()
        synchronized(lock) {
            existing = knownIds(page)
            if (isNew) {
                _state.value = recompute(_state.value)
                return
            }
            val rule = page.rules.firstOrNull { it.id == fixedId }
            val broken = page.invalid.firstOrNull { it.file == fileName }
            val source = rule?.source ?: broken?.source
            piSource = source
            piError = if (rule == null) broken?.let { EditorError.Invalid(it.line, it.error) } else null
            _state.value = recompute(_state.value.copy(piBanner = source != null && source != baseSource))
        }
    }

    fun onIdChange(value: String) = synchronized(lock) {
        if (!isNew) return@synchronized
        var text = _state.value.text
        if (!textEdited) {
            val synced = when {
                value.isEmpty() -> RuleTemplate.PLACEHOLDER_ID
                RuleIds.isValidFormat(value) -> value
                else -> null
            }
            if (synced != null) text = RuleTemplate.syncId(text, synced)
        }
        _state.value = recompute(_state.value.copy(idText = value, text = text))
    }

    fun onTextChange(value: String) = synchronized(lock) {
        val current = _state.value
        if (value == current.text) return@synchronized
        if (isNew) textEdited = true
        _state.value = recompute(current.copy(text = value, highlightLine = null))
    }

    fun save() {
        val (id, text) = synchronized(lock) {
            val s = _state.value
            if (!s.canSave) return
            _state.value = recompute(s.copy(saving = true))
            (fixedId ?: s.idText) to s.text
        }
        viewModelScope.launch {
            val result = try {
                Result.success(data.put(id, text))
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                Result.failure(e)
            }
            synchronized(lock) {
                val failure = result.exceptionOrNull() as ApiException?
                if (failure == null) {
                    baseSource = text
                    _state.value = recompute(_state.value.copy(saving = false, error = null, highlightLine = null, piBanner = false))
                    channel.trySend(EditorEvent.Saved(created = result.getOrThrow().created))
                } else {
                    val error = mapFailure(failure.error)
                    _state.value = recompute(
                        _state.value.copy(
                            saving = false,
                            error = error,
                            highlightLine = when (error) {
                                is EditorError.Invalid -> error.line
                                is EditorError.Mismatch -> RuleTemplate.idLine(text)
                                is EditorError.Failed -> null
                            },
                        ),
                    )
                }
            }
        }
    }

    private fun mapFailure(error: ApiError): EditorError {
        if (error is ApiError.Validation) {
            when (error.code) {
                "RULE_INVALID" -> return EditorError.Invalid(
                    (error.details["line"] as? JsonPrimitive)?.intOrNull,
                    (error.details["error"] as? JsonPrimitive)?.contentOrNull.orEmpty(),
                )
                "RULE_ID_MISMATCH" -> return EditorError.Mismatch(error.message)
            }
        }
        return EditorError.Failed(error.toLoadError())
    }

    fun requestBack() {
        synchronized(lock) {
            if (_state.value.dirty) {
                _state.value = _state.value.copy(confirmDiscard = true)
            } else {
                channel.trySend(EditorEvent.Close)
            }
        }
    }

    fun discard() = synchronized(lock) {
        _state.value = _state.value.copy(confirmDiscard = false)
        channel.trySend(EditorEvent.Close)
        Unit
    }

    fun keepEditing() = synchronized(lock) { _state.value = _state.value.copy(confirmDiscard = false) }

    fun askPiVersion() = synchronized(lock) {
        if (_state.value.piBanner) _state.value = _state.value.copy(confirmPi = true)
    }

    fun cancelPiVersion() = synchronized(lock) { _state.value = _state.value.copy(confirmPi = false) }

    fun confirmPiVersion() = synchronized(lock) {
        val source = piSource ?: return@synchronized
        baseSource = source
        _state.value = recompute(
            _state.value.copy(
                text = source, piBanner = false, confirmPi = false,
                error = piError, highlightLine = piError?.line,
            ),
        )
    }

    /** Derived fields from the primary ones. Caller holds [lock]. */
    private fun recompute(s: RuleEditorUiState): RuleEditorUiState {
        val bytes = RuleSize.bytes(s.text)
        val problem = if (isNew) RuleIds.check(s.idText, existing) else null
        val tooLarge = RuleSize.tooLarge(bytes)
        val dirty = if (isNew) s.idText.isNotEmpty() || textEdited else s.text != baseSource
        val ready = !s.loading && s.loadError == null && !s.missing && !s.saving
        return s.copy(
            idProblem = problem,
            idMessage = RuleIds.message(problem),
            bytes = bytes,
            showSize = RuleSize.nearLimit(bytes),
            tooLarge = tooLarge,
            dirty = dirty,
            canSave = ready && dirty && !tooLarge && (!isNew || problem == null),
        )
    }
}
