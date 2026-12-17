package es.secre.ui.voice

import es.secre.core.api.ApiError
import es.secre.core.api.VoiceAnswer
import es.secre.core.api.VoiceText
import es.secre.core.speech.DictationError
import es.secre.ui.common.LoadError
import org.junit.Assert.assertEquals
import org.junit.Test

class VoiceSheetStateTest {
    private fun r(state: VoiceSheetState, input: VoiceInput) = VoiceSheetState.reduce(state, input)

    private val ok = VoiceAnswer(true, "calendar.next", "ok", VoiceText("Próxima", "A las 10:30"))

    @Test fun listenStartedFromAnywhereResetsToEmptyListening() {
        listOf(
            VoiceSheetState.Idle, VoiceSheetState.NoSpeech, VoiceSheetState.Answered("x", ok),
            VoiceSheetState.Failed("x", LoadError.Unreachable), VoiceSheetState.Typing, VoiceSheetState.NeedsPermission(false),
        ).forEach { assertEquals(VoiceSheetState.Listening(""), r(it, VoiceInput.ListenStarted)) }
    }

    @Test fun partialsUpdateOnlyWhileListening() {
        assertEquals(VoiceSheetState.Listening("qué ten"), r(VoiceSheetState.Listening(""), VoiceInput.Partial("qué ten")))
        assertEquals(VoiceSheetState.Idle, r(VoiceSheetState.Idle, VoiceInput.Partial("late")))
        assertEquals(VoiceSheetState.Sending("a"), r(VoiceSheetState.Sending("a"), VoiceInput.Partial("late")))
    }

    @Test fun finalMovesToSendingAndBlankIsNoSpeech() {
        assertEquals(VoiceSheetState.Sending("qué tengo mañana"), r(VoiceSheetState.Listening("qué"), VoiceInput.Final(" qué tengo mañana ")))
        assertEquals(VoiceSheetState.NoSpeech, r(VoiceSheetState.Listening(""), VoiceInput.Final("  ")))
        assertEquals(VoiceSheetState.Idle, r(VoiceSheetState.Idle, VoiceInput.Final("late")))
    }

    @Test fun recognizerErrorsWhileListening() {
        val l = VoiceSheetState.Listening("a")
        assertEquals(VoiceSheetState.NoSpeech, r(l, VoiceInput.Recognizer(DictationError.NO_SPEECH)))
        assertEquals(VoiceSheetState.NeedsPermission(false), r(l, VoiceInput.Recognizer(DictationError.PERMISSION)))
        assertEquals(VoiceSheetState.ModelMissing, r(l, VoiceInput.Recognizer(DictationError.UNAVAILABLE)))
        assertEquals(VoiceSheetState.RecognizerFailed, r(l, VoiceInput.Recognizer(DictationError.OTHER)))
    }

    @Test fun recognizerErrorsAfterListeningAreIgnored() {
        val s = VoiceSheetState.Sending("x")
        assertEquals(s, r(s, VoiceInput.Recognizer(DictationError.NO_SPEECH)))
        val a = VoiceSheetState.Answered("x", ok)
        assertEquals(a, r(a, VoiceInput.Recognizer(DictationError.OTHER)))
    }

    @Test fun submitSendsTrimmedTextFromAnyStateAndIgnoresBlank() {
        assertEquals(VoiceSheetState.Sending("huecos libres"), r(VoiceSheetState.Typing, VoiceInput.Submit(" huecos libres ")))
        assertEquals(VoiceSheetState.Sending("x"), r(VoiceSheetState.Answered("y", ok), VoiceInput.Submit("x")))
        assertEquals(VoiceSheetState.Typing, r(VoiceSheetState.Typing, VoiceInput.Submit("   ")))
    }

    @Test fun answerOnlyWhileSending() {
        assertEquals(VoiceSheetState.Answered("q", ok), r(VoiceSheetState.Sending("q"), VoiceInput.Answer(ok)))
        assertEquals(VoiceSheetState.Listening(""), r(VoiceSheetState.Listening(""), VoiceInput.Answer(ok)))
        assertEquals(VoiceSheetState.Idle, r(VoiceSheetState.Idle, VoiceInput.Answer(ok)))
    }

    @Test fun apiFailures() {
        val s = VoiceSheetState.Sending("q")
        assertEquals(VoiceSheetState.Failed("q", LoadError.NoNetwork), r(s, VoiceInput.ApiFailure(ApiError.NoNetwork)))
        assertEquals(VoiceSheetState.Failed("q", LoadError.Unreachable), r(s, VoiceInput.ApiFailure(ApiError.Unreachable)))
        assertEquals(VoiceSheetState.Failed("q", LoadError.Unexpected), r(s, VoiceInput.ApiFailure(ApiError.Server(500, null))))
        assertEquals(
            VoiceSheetState.Invalid("q", "El texto debe tener entre 1 y 500 caracteres."),
            r(s, VoiceInput.ApiFailure(ApiError.Validation("El texto debe tener entre 1 y 500 caracteres.", mapOf("text" to "x")))),
        )
        assertEquals(VoiceSheetState.Idle, r(VoiceSheetState.Idle, VoiceInput.ApiFailure(ApiError.NoNetwork)))
    }

    @Test fun retryResendsTheSameText() {
        assertEquals(VoiceSheetState.Sending("q"), r(VoiceSheetState.Failed("q", LoadError.Unreachable), VoiceInput.Retry))
        assertEquals(VoiceSheetState.Idle, r(VoiceSheetState.Idle, VoiceInput.Retry))
    }

    @Test fun permissionFlow() {
        assertEquals(VoiceSheetState.NeedsPermission(false), r(VoiceSheetState.Idle, VoiceInput.PermissionNeeded))
        assertEquals(VoiceSheetState.NeedsPermission(true), r(VoiceSheetState.NeedsPermission(false), VoiceInput.PermissionDenied(permanent = true)))
        assertEquals(VoiceSheetState.NeedsPermission(false), r(VoiceSheetState.Idle, VoiceInput.PermissionDenied(permanent = false)))
    }

    @Test fun typeRequested() {
        assertEquals(VoiceSheetState.Typing, r(VoiceSheetState.NoSpeech, VoiceInput.TypeRequested))
    }

    @Test fun modelDownloadFlow() {
        assertEquals(VoiceSheetState.ModelDownloading, r(VoiceSheetState.ModelMissing, VoiceInput.DownloadStarted))
        assertEquals(VoiceSheetState.Idle, r(VoiceSheetState.ModelDownloading, VoiceInput.DownloadFinished(true)))
        assertEquals(VoiceSheetState.ModelMissing, r(VoiceSheetState.ModelDownloading, VoiceInput.DownloadFinished(false)))
        assertEquals(VoiceSheetState.Typing, r(VoiceSheetState.Typing, VoiceInput.DownloadFinished(true)))
    }

    @Test fun answerKinds() {
        assertEquals(VoiceAnswerKind.OK, VoiceAnswerKind.of(ok))
        assertEquals(VoiceAnswerKind.ERROR, VoiceAnswerKind.of(ok.copy(status = "error")))
        assertEquals(VoiceAnswerKind.NO_MATCH, VoiceAnswerKind.of(ok.copy(matched = false, status = "no_match")))
        // an unmatched answer is a no-match even if the status field is odd
        assertEquals(VoiceAnswerKind.NO_MATCH, VoiceAnswerKind.of(VoiceAnswer(matched = false, status = "")))
    }
}
