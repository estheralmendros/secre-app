package es.secre.ui.voice

import es.secre.core.api.ApiError
import es.secre.core.api.VoiceAnswer
import es.secre.core.speech.DictationError
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError

/** What the voice sheet shows (prd4 section 6). Only the last exchange is kept. */
sealed interface VoiceSheetState {
    /** Open, nothing said yet. */
    data object Idle : VoiceSheetState

    data class Listening(val partial: String = "") : VoiceSheetState

    /** [text] is the final text in the user bubble; the Secre bubble says "Pensando…". */
    data class Sending(val text: String) : VoiceSheetState

    data class Answered(val text: String, val answer: VoiceAnswer) : VoiceSheetState

    /** Recognizer NO_MATCH / SPEECH_TIMEOUT. */
    data object NoSpeech : VoiceSheetState

    data object RecognizerFailed : VoiceSheetState

    data class NeedsPermission(val permanentlyDenied: Boolean) : VoiceSheetState

    /** No on-device Spanish model: offers the download and the keyboard. */
    data object ModelMissing : VoiceSheetState

    data object ModelDownloading : VoiceSheetState

    /** Offline / Pi error; "Reintentar" resends [text]. */
    data class Failed(val text: String, val error: LoadError) : VoiceSheetState

    /** 422 from the Pi. */
    data class Invalid(val text: String, val message: String) : VoiceSheetState

    /** Keyboard field open. */
    data object Typing : VoiceSheetState

    companion object {
        /** Pure transition; callbacks that arrive in a state where they make no sense (late recognizer or HTTP results) are ignored. */
        fun reduce(state: VoiceSheetState, input: VoiceInput): VoiceSheetState = when (input) {
            VoiceInput.ListenStarted -> Listening()
            is VoiceInput.Partial -> if (state is Listening) Listening(input.text) else state
            is VoiceInput.Final -> if (state is Listening) {
                input.text.trim().let { if (it.isEmpty()) NoSpeech else Sending(it) }
            } else {
                state
            }
            is VoiceInput.Recognizer -> if (state is Listening) {
                when (input.error) {
                    DictationError.NO_SPEECH -> NoSpeech
                    DictationError.PERMISSION -> NeedsPermission(false)
                    DictationError.UNAVAILABLE -> ModelMissing
                    DictationError.OTHER -> RecognizerFailed
                }
            } else {
                state
            }
            is VoiceInput.Submit -> input.text.trim().let { if (it.isEmpty()) state else Sending(it) }
            is VoiceInput.Answer -> if (state is Sending) Answered(state.text, input.answer) else state
            is VoiceInput.ApiFailure -> if (state is Sending) {
                val e = input.error
                if (e is ApiError.Validation) Invalid(state.text, e.message) else Failed(state.text, e.toLoadError())
            } else {
                state
            }
            VoiceInput.Retry -> if (state is Failed) Sending(state.text) else state
            VoiceInput.PermissionNeeded -> NeedsPermission(false)
            is VoiceInput.PermissionDenied -> NeedsPermission(input.permanent)
            VoiceInput.TypeRequested -> Typing
            VoiceInput.DownloadStarted -> if (state is ModelMissing) ModelDownloading else state
            is VoiceInput.DownloadFinished -> if (state is ModelDownloading) (if (input.ok) Idle else ModelMissing) else state
        }
    }
}

/** Everything that can happen to the sheet: recognizer callbacks, user taps, API results. */
sealed interface VoiceInput {
    data object ListenStarted : VoiceInput
    data class Partial(val text: String) : VoiceInput
    data class Final(val text: String) : VoiceInput
    data class Recognizer(val error: DictationError) : VoiceInput
    data class Submit(val text: String) : VoiceInput
    data class Answer(val answer: VoiceAnswer) : VoiceInput
    data class ApiFailure(val error: ApiError) : VoiceInput
    data object Retry : VoiceInput
    data object PermissionNeeded : VoiceInput
    data class PermissionDenied(val permanent: Boolean) : VoiceInput
    data object TypeRequested : VoiceInput
    data object DownloadStarted : VoiceInput
    data class DownloadFinished(val ok: Boolean) : VoiceInput
}

enum class VoiceAnswerKind {
    OK, ERROR, NO_MATCH;

    companion object {
        fun of(a: VoiceAnswer): VoiceAnswerKind = when {
            !a.matched -> NO_MATCH
            a.status == "error" -> ERROR
            else -> OK
        }
    }
}
