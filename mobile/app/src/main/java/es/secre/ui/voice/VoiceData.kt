package es.secre.ui.voice

import es.secre.core.api.ApiClient
import es.secre.core.api.VoiceAnswer

/** What the voice sheet sends; a seam so the ViewModel is tested without HTTP. */
interface VoiceData {
    suspend fun voice(text: String): VoiceAnswer
}

class ApiVoiceData(private val api: ApiClient) : VoiceData {
    override suspend fun voice(text: String) = api.voice(text)
}
