package es.secre.ui.settings

import es.secre.core.api.ApiClient
import es.secre.core.api.ContextDto
import es.secre.core.api.DeviceDto
import es.secre.core.api.Health

/** What Ajustes reads and writes on the Pi; a seam so the ViewModel is tested without HTTP. */
interface SettingsData {
    suspend fun health(): Health

    suspend fun devices(): List<DeviceDto>

    suspend fun context(): ContextDto

    /** `DELETE /devices/{id}` (204, idempotent). */
    suspend fun revokeDevice(id: Long)
}

class ApiSettingsData(private val api: ApiClient) : SettingsData {
    override suspend fun health() = api.health()
    override suspend fun devices() = api.devices()
    override suspend fun context() = api.context()
    override suspend fun revokeDevice(id: Long) = api.revokeDevice(id)
}

/** A one-shot position fix; [accuracyM] is the radius of 68 % confidence. */
data class LocationFix(val lat: Double, val lng: Double, val accuracyM: Float)

/** "Usar mi ubicación actual": null when there is no fix (timeout, location off, no permission). */
fun interface CurrentLocation {
    suspend fun fix(): LocationFix?
}
