package es.secre.core.speech

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.speech.ModelDownloadListener
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.core.content.ContextCompat

enum class DictationError { NO_SPEECH, PERMISSION, UNAVAILABLE, OTHER }

/**
 * On-device speech to text, es-ES. Shared by Buscar's dictation mic and prd4's voice sheet.
 * Implementations must never fall back to a network recognizer. Callbacks arrive on the main thread.
 */
interface Dictation {
    interface Listener {
        fun onPartial(text: String)
        fun onFinal(text: String)
        fun onError(error: DictationError)
    }

    /** Starts listening (RECORD_AUDIO already granted); reports [DictationError.UNAVAILABLE] when no on-device recognizer. */
    fun start(listener: Listener)

    /** Stops listening and releases the recognizer; a pending final result is dropped. */
    fun stop()

    /** Asks the system to download the Spanish on-device model; [onResult] gets true once it is installed. */
    fun downloadModel(onResult: (Boolean) -> Unit) = onResult(false)
}

object DictationErrors {
    fun fromCode(code: Int): DictationError = when (code) {
        SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> DictationError.NO_SPEECH
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> DictationError.PERMISSION
        SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED, SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE -> DictationError.UNAVAILABLE
        else -> DictationError.OTHER
    }
}

/** `SpeechRecognizer.createOnDeviceSpeechRecognizer` (minSdk 34 >= 31); never a network recognizer or RecognizerIntent UI. */
class AndroidDictation(private val context: Context) : Dictation {
    private var recognizer: SpeechRecognizer? = null

    override fun start(listener: Dictation.Listener) {
        stop()
        if (!SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
            listener.onError(DictationError.UNAVAILABLE)
            return
        }
        val r = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        recognizer = r
        r.setRecognitionListener(object : RecognitionListener {
            override fun onResults(results: Bundle?) {
                release(r)
                val text = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull().orEmpty()
                if (text.isBlank()) listener.onError(DictationError.NO_SPEECH) else listener.onFinal(text)
            }

            override fun onPartialResults(partialResults: Bundle?) {
                partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()
                    ?.takeIf { it.isNotBlank() }?.let(listener::onPartial)
            }

            override fun onError(error: Int) {
                release(r)
                listener.onError(DictationErrors.fromCode(error))
            }

            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        r.startListening(
            Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "es-ES")
                .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
                .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true),
        )
    }

    override fun stop() {
        recognizer?.let { release(it) }
    }

    override fun downloadModel(onResult: (Boolean) -> Unit) {
        val main = ContextCompat.getMainExecutor(context)
        val r = try {
            SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        } catch (_: Exception) {
            onResult(false)
            return
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "es-ES")
        r.triggerModelDownload(
            intent,
            main,
            object : ModelDownloadListener {
                override fun onProgress(completedPercent: Int) {}

                override fun onSuccess() {
                    r.destroy()
                    onResult(true)
                }

                // The download is queued by the system; the user retries the mic once it has finished.
                override fun onScheduled() {
                    r.destroy()
                    onResult(false)
                }

                override fun onError(error: Int) {
                    r.destroy()
                    onResult(false)
                }
            },
        )
    }

    private fun release(r: SpeechRecognizer) {
        if (recognizer === r) recognizer = null
        r.setRecognitionListener(null)
        r.destroy()
    }
}
