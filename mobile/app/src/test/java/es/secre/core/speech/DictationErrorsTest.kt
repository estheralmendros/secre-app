package es.secre.core.speech

import android.speech.SpeechRecognizer
import org.junit.Assert.assertEquals
import org.junit.Test

class DictationErrorsTest {
    @Test fun mapsRecognizerCodes() {
        assertEquals(DictationError.NO_SPEECH, DictationErrors.fromCode(SpeechRecognizer.ERROR_NO_MATCH))
        assertEquals(DictationError.NO_SPEECH, DictationErrors.fromCode(SpeechRecognizer.ERROR_SPEECH_TIMEOUT))
        assertEquals(DictationError.PERMISSION, DictationErrors.fromCode(SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS))
        assertEquals(DictationError.UNAVAILABLE, DictationErrors.fromCode(SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED))
        assertEquals(DictationError.UNAVAILABLE, DictationErrors.fromCode(SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE))
        assertEquals(DictationError.OTHER, DictationErrors.fromCode(SpeechRecognizer.ERROR_AUDIO))
        assertEquals(DictationError.OTHER, DictationErrors.fromCode(999))
    }
}
