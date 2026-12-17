package es.secre.ui.settings

enum class PermissionKind { LOCATION, MICROPHONE, BATTERY, SPEECH, TAILSCALE, NTFY }

enum class PermissionAction {
    REQUEST_FINE_LOCATION, REQUEST_BACKGROUND_LOCATION, REQUEST_MICROPHONE, OPEN_APP_SETTINGS,
    REQUEST_BATTERY_EXEMPTION, DOWNLOAD_SPEECH_MODEL, OPEN_APP, OPEN_STORE,
}

data class PermissionInputs(
    val fineLocation: Boolean,
    val backgroundLocation: Boolean,
    val recordAudio: Boolean,
    val recordPermanentlyDenied: Boolean,
    val batteryExempt: Boolean,
    val speechOnDevice: Boolean,
    val tailscaleInstalled: Boolean,
    val ntfyInstalled: Boolean,
)

data class PermissionRow(val kind: PermissionKind, val ok: Boolean, val action: PermissionAction?)

object PermissionChecklist {
    fun rows(i: PermissionInputs): List<PermissionRow> {
        val locationOk = i.fineLocation && i.backgroundLocation
        return listOf(
            PermissionRow(
                PermissionKind.LOCATION,
                locationOk,
                when {
                    locationOk -> null
                    !i.fineLocation -> PermissionAction.REQUEST_FINE_LOCATION
                    else -> PermissionAction.REQUEST_BACKGROUND_LOCATION
                },
            ),
            PermissionRow(
                PermissionKind.MICROPHONE,
                i.recordAudio,
                when {
                    i.recordAudio -> null
                    i.recordPermanentlyDenied -> PermissionAction.OPEN_APP_SETTINGS
                    else -> PermissionAction.REQUEST_MICROPHONE
                },
            ),
            PermissionRow(PermissionKind.BATTERY, i.batteryExempt, if (i.batteryExempt) null else PermissionAction.REQUEST_BATTERY_EXEMPTION),
            PermissionRow(PermissionKind.SPEECH, i.speechOnDevice, if (i.speechOnDevice) null else PermissionAction.DOWNLOAD_SPEECH_MODEL),
            PermissionRow(PermissionKind.TAILSCALE, i.tailscaleInstalled, openOrStore(i.tailscaleInstalled)),
            PermissionRow(PermissionKind.NTFY, i.ntfyInstalled, openOrStore(i.ntfyInstalled)),
        )
    }

    private fun openOrStore(installed: Boolean) = if (installed) PermissionAction.OPEN_APP else PermissionAction.OPEN_STORE
}
