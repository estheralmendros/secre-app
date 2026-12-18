package es.secre.ui.settings

import es.secre.core.api.ContextConfigStatus
import es.secre.core.api.DeviceDto
import es.secre.core.api.NetworkDef
import es.secre.core.time.ClockTimes
import es.secre.core.time.RelativeTime
import es.secre.signals.Geofence
import es.secre.signals.LastSentSignal
import es.secre.signals.SignalPause
import es.secre.signals.SignalQueueStatus
import java.time.Clock
import java.time.Instant

data class DeviceRowUi(val id: Long, val name: String, val current: Boolean, val seen: String)

data class RevokedRowUi(val id: Long, val name: String, val revoked: String)

data class DevicesUi(val active: List<DeviceRowUi>, val revoked: List<RevokedRowUi>)

data class GeofenceRowUi(val place: String, val detail: String, val unknownToPi: Boolean)

data class NetworkRowUi(val ssid: String, val mapping: String)

data class QueueUi(val pending: String, val lastSent: String?, val pause: SignalPause?, val error: String? = null)

/** Copy of the Ajustes rows that depends on data (the static labels live in `strings.xml`). */
class SettingsPresenter(private val clock: Clock) {
    private val times = ClockTimes(clock)
    private val relative = RelativeTime(clock)

    fun pairedOn(at: Instant): String = "Emparejado el ${times.fullDate(at)}"

    /** Active devices first (this phone leading), then the revoked ones. */
    fun devices(list: List<DeviceDto>): DevicesUi {
        val (revoked, active) = list.partition { it.revokedAt != null }
        return DevicesUi(
            active = active.sortedByDescending { it.current }.map {
                DeviceRowUi(it.id, it.name, it.current, it.lastSeen?.let { seen -> "Visto ${relative.relative(seen)}" } ?: "Sin actividad todavía")
            },
            revoked = revoked.map { RevokedRowUi(it.id, it.name, "Revocado el ${times.dateLabel(times.dateOf(it.revokedAt!!))}") },
        )
    }

    /** [piPlaces] is null while the Pi's places are unknown (no warning then). */
    fun geofenceRows(geofences: List<Geofence>, piPlaces: List<String>?): List<GeofenceRowUi> = geofences.map {
        GeofenceRowUi(
            place = it.place,
            detail = "Radio ${it.radiusM} m · ${GeofenceRules.formatCoords(it.lat, it.lng)}",
            unknownToPi = piPlaces != null && it.place !in piPlaces,
        )
    }

    fun hintRows(geofences: List<Geofence>, piPlaces: List<String>?): List<String> {
        val local = geofences.map { it.place }.toSet()
        return piPlaces.orEmpty().filter { it !in local }.map { "$it: sin geovalla en este teléfono" }
    }

    fun networks(list: List<NetworkDef>): List<NetworkRowUi> = list.map { n ->
        val parts = listOfNotNull(n.name.takeIf { it.isNotBlank() }?.let { "red $it" }, n.location?.takeIf { it.isNotBlank() }?.let { "lugar $it" })
        NetworkRowUi(n.ssid, "→ " + parts.joinToString(" · "))
    }

    fun configError(status: ContextConfigStatus): String? {
        if (status.error == null) return null
        val where = status.line?.let { " (línea $it)" }.orEmpty()
        return "context.yml tiene un error$where; la Pi usa la última versión válida."
    }

    fun queue(status: SignalQueueStatus): QueueUi {
        val pending = if (status.pending <= 0) {
            "Nada pendiente"
        } else {
            val oldest = status.oldest?.let { " (la más antigua ${relative.relative(it)})" }.orEmpty()
            "Pendientes: ${status.pending}$oldest"
        }
        val last = status.lastSent?.let { "${lastSentWhat(it)} ${relative.relative(it.at)}" }
        return QueueUi(pending, last, status.pause, status.error)
    }

    private fun lastSentWhat(s: LastSentSignal): String = when (s.type) {
        "context.wifi_connected" -> "Wi-Fi «${s.key.orEmpty()}»"
        "context.geofence_enter" -> "Entrada en «${s.key.orEmpty()}»"
        "context.geofence_exit" -> "Salida de «${s.key.orEmpty()}»"
        "context.alarm_dismissed" -> "Alarma apagada"
        else -> "Señal"
    }
}
