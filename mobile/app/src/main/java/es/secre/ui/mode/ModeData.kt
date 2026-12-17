package es.secre.ui.mode

import es.secre.core.api.ApiClient
import es.secre.core.api.ContextDto
import java.time.Instant

/** What the mode sheet reads and writes; a seam so the ViewModel is tested without HTTP. */
interface ModeData {
    suspend fun context(): ContextDto

    suspend fun setMode(mode: String, until: Instant?): ContextDto

    suspend fun clearMode(): ContextDto
}

class ApiModeData(private val api: ApiClient) : ModeData {
    override suspend fun context() = api.context()
    override suspend fun setMode(mode: String, until: Instant?) = api.setMode(mode, until)
    override suspend fun clearMode() = api.clearMode()
}
