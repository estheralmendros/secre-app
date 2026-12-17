package es.secre.ui.settings

import es.secre.core.api.DeviceDto

/** Suggested device name for a re-pairing: the old device still holds its name until it is revoked. */
object RePairName {
    fun suggest(current: String, devices: List<DeviceDto>): String {
        val taken = devices.filter { it.revokedAt == null }.map { it.name.lowercase() }.toSet()
        var n = 2
        while ("$current-$n".lowercase() in taken) n++
        return "$current-$n"
    }
}
