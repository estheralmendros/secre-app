package es.secre.ui.settings

import es.secre.R
import es.secre.core.api.ContextConfigStatus
import es.secre.core.api.DeviceDto
import es.secre.core.api.NetworkDef
import es.secre.core.time.ClockTimes
import es.secre.core.time.RelativeTime
import es.secre.signals.Geofence
import es.secre.signals.LastSentSignal
import es.secre.signals.SignalPause
import es.secre.signals.SignalQueueStatus
import es.secre.ui.common.UiText
import java.time.Clock
import java.time.Instant

data class DeviceRowUi(val id: Long, val name: String, val current: Boolean, val seen: UiText)

data class RevokedRowUi(val id: Long, val name: String, val revoked: UiText)

data class DevicesUi(val active: List<DeviceRowUi>, val revoked: List<RevokedRowUi>)

data class GeofenceRowUi(val place: String, val detail: UiText, val unknownToPi: Boolean)

data class NetworkRowUi(val ssid: String, val mapping: UiText)

data class QueueUi(val pending: UiText, val lastSent: UiText?, val pause: SignalPause?, val error: String? = null)

/** Copy of the Ajustes rows that depends on data, as [UiText] (the static labels live in `strings.xml`). */
class SettingsPresenter(private val clock: Clock) {
    private val times = ClockTimes(clock)
    private val relative = RelativeTime(clock)

    fun pairedOn(at: Instant): UiText = UiText.Res(R.string.settings_paired_on, times.fullDate(at))

    /** Active devices first (this phone leading), then the revoked ones. */
    fun devices(list: List<DeviceDto>): DevicesUi {
        val active = list.filter { it.revokedAt == null }.sortedByDescending { it.current }.map {
            val seen = it.lastSeen?.let { seen -> UiText.Res(R.string.settings_device_seen, relative.relative(seen)) }
                ?: UiText.Res(R.string.settings_device_no_activity)
            DeviceRowUi(it.id, it.name, it.current, seen)
        }
        val revoked = list.mapNotNull { d ->
            d.revokedAt?.let { RevokedRowUi(d.id, d.name, UiText.Res(R.string.settings_device_revoked_on, times.dateLabel(times.dateOf(it)))) }
        }
        return DevicesUi(active, revoked)
    }

    /** [piPlaces] is null while the Pi's places are unknown (no warning then). */
    fun geofenceRows(geofences: List<Geofence>, piPlaces: List<String>?): List<GeofenceRowUi> = geofences.map {
        GeofenceRowUi(
            place = it.place,
            detail = UiText.Res(R.string.settings_geofence_detail, it.radiusM, GeofenceRules.formatCoords(it.lat, it.lng)),
            unknownToPi = piPlaces != null && it.place !in piPlaces,
        )
    }

    fun hintRows(geofences: List<Geofence>, piPlaces: List<String>?): List<UiText> {
        val local = geofences.map { it.place }.toSet()
        return piPlaces.orEmpty().filter { it !in local }.map { UiText.Res(R.string.settings_geofence_hint, it) }
    }

    fun networks(list: List<NetworkDef>): List<NetworkRowUi> = list.map { n ->
        val name = n.name.takeIf { it.isNotBlank() }
        val place = n.location?.takeIf { it.isNotBlank() }
        val mapping = when {
            name != null && place != null -> UiText.Res(R.string.settings_network_mapping_both, name, place)
            name != null -> UiText.Res(R.string.settings_network_mapping_name, name)
            place != null -> UiText.Res(R.string.settings_network_mapping_place, place)
            else -> UiText.Res(R.string.settings_network_mapping_none)
        }
        NetworkRowUi(n.ssid, mapping)
    }

    fun configError(status: ContextConfigStatus): UiText? {
        if (status.error == null) return null
        return status.line?.let { UiText.Res(R.string.settings_config_error_line, it) } ?: UiText.Res(R.string.settings_config_error)
    }

    fun queue(status: SignalQueueStatus): QueueUi {
        val pending = when {
            status.pending <= 0 -> UiText.Res(R.string.settings_queue_none)
            status.oldest != null -> UiText.Res(R.string.settings_queue_pending_oldest, status.pending, relative.relative(status.oldest))
            else -> UiText.Res(R.string.settings_queue_pending, status.pending)
        }
        val last = status.lastSent?.let { UiText.Res(R.string.settings_last_sent_item, lastSentWhat(it), relative.relative(it.at)) }
        return QueueUi(pending, last, status.pause, status.error)
    }

    private fun lastSentWhat(s: LastSentSignal): UiText = when (s.type) {
        "context.wifi_connected" -> UiText.Res(R.string.settings_last_sent_wifi, s.key.orEmpty())
        "context.geofence_enter" -> UiText.Res(R.string.settings_last_sent_enter, s.key.orEmpty())
        "context.geofence_exit" -> UiText.Res(R.string.settings_last_sent_exit, s.key.orEmpty())
        "context.alarm_dismissed" -> UiText.Res(R.string.settings_last_sent_alarm)
        else -> UiText.Res(R.string.settings_last_sent_other)
    }
}
