package es.secre.ui.voice

import androidx.annotation.VisibleForTesting
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiException
import es.secre.core.speech.Dictation
import es.secre.core.speech.DictationError
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch

/** One-shot requests to the screen. */
sealed interface VoiceEffect {
    data object RequestPermission : VoiceEffect
}

/**
 * Sheet "Dictar": drives [VoiceSheetState.reduce] from recognizer callbacks and API results. The permission
 * is owned by the screen; it passes `granted` in. Recognition is on-device only (see [Dictation]).
 */
class VoiceViewModel(
    private val data: VoiceData,
    private val dictation: Dictation,
) : ViewModel() {
    private val _state = MutableStateFlow<VoiceSheetState>(VoiceSheetState.Idle)
    val state: StateFlow<VoiceSheetState> = _state.asStateFlow()

    private val channel = Channel<VoiceEffect>(Channel.UNLIMITED)
    val effects: Flow<VoiceEffect> = channel.receiveAsFlow()

    private var sendJob: Job? = null
    private var autostarted = false

    private fun reduce(input: VoiceInput) {
        _state.value = VoiceSheetState.reduce(_state.value, input)
    }

    /** `secre://voice?autostart=true`: listens once, as soon as the permission is there. */
    fun autostart(granted: Boolean) {
        if (autostarted) return
        autostarted = true
        onMic(granted)
    }

    fun onMic(granted: Boolean) {
        if (!granted) {
            reduce(VoiceInput.PermissionNeeded)
            channel.trySend(VoiceEffect.RequestPermission)
            return
        }
        listen()
    }

    fun onPermissionResult(granted: Boolean, permanentlyDenied: Boolean) {
        if (granted) listen() else reduce(VoiceInput.PermissionDenied(permanentlyDenied))
    }

    private fun listen() {
        sendJob?.cancel()
        reduce(VoiceInput.ListenStarted)
        dictation.start(
            object : Dictation.Listener {
                override fun onPartial(text: String) = reduce(VoiceInput.Partial(text))

                override fun onFinal(text: String) {
                    reduce(VoiceInput.Final(text))
                    (_state.value as? VoiceSheetState.Sending)?.let { send(it.text) }
                }

                override fun onError(error: DictationError) = reduce(VoiceInput.Recognizer(error))
            },
        )
    }

    /** Typed text, a suggestion chip or the keyboard's IME action: sends right away. */
    fun submit(text: String) {
        dictation.stop()
        reduce(VoiceInput.Submit(text))
        (_state.value as? VoiceSheetState.Sending)?.let { send(it.text) }
    }

    fun retry() {
        reduce(VoiceInput.Retry)
        (_state.value as? VoiceSheetState.Sending)?.let { send(it.text) }
    }

    fun onType() {
        dictation.stop()
        sendJob?.cancel()
        reduce(VoiceInput.TypeRequested)
    }

    fun downloadModel() {
        if (_state.value !is VoiceSheetState.ModelMissing) return
        reduce(VoiceInput.DownloadStarted)
        dictation.downloadModel { ok -> reduce(VoiceInput.DownloadFinished(ok)) }
    }

    private fun send(text: String) {
        sendJob?.cancel()
        sendJob = viewModelScope.launch {
            try {
                reduce(VoiceInput.Answer(data.voice(text)))
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                reduce(VoiceInput.ApiFailure(e.error))
            }
        }
    }

    override fun onCleared() = release()

    @VisibleForTesting
    internal fun release() {
        dictation.stop()
        channel.close()
    }
}
