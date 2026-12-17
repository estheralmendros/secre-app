package es.secre.ui.settings

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PermissionChecklistTest {
    private val none = PermissionInputs(
        fineLocation = false, backgroundLocation = false, recordAudio = false, recordPermanentlyDenied = false,
        batteryExempt = false, speechOnDevice = false, tailscaleInstalled = false, ntfyInstalled = false,
    )
    private val all = PermissionInputs(true, true, true, false, true, true, true, true)

    private fun row(inputs: PermissionInputs, kind: PermissionKind) = PermissionChecklist.rows(inputs).single { it.kind == kind }

    @Test fun sixRowsInOrder() {
        assertEquals(
            listOf(
                PermissionKind.LOCATION, PermissionKind.MICROPHONE, PermissionKind.BATTERY,
                PermissionKind.SPEECH, PermissionKind.TAILSCALE, PermissionKind.NTFY,
            ),
            PermissionChecklist.rows(none).map { it.kind },
        )
    }

    @Test fun nothingGrantedEverythingNeedsAction() {
        val rows = PermissionChecklist.rows(none)
        assertEquals(List(6) { false }, rows.map { it.ok })
        assertEquals(
            listOf(
                PermissionAction.REQUEST_FINE_LOCATION, PermissionAction.REQUEST_MICROPHONE,
                PermissionAction.REQUEST_BATTERY_EXEMPTION, PermissionAction.DOWNLOAD_SPEECH_MODEL,
                PermissionAction.OPEN_STORE, PermissionAction.OPEN_STORE,
            ),
            rows.map { it.action },
        )
    }

    @Test fun locationNeedsBothGrantsAndAsksForTheMissingOne() {
        assertEquals(PermissionAction.REQUEST_BACKGROUND_LOCATION, row(none.copy(fineLocation = true), PermissionKind.LOCATION).action)
        assertEquals(false, row(none.copy(fineLocation = true), PermissionKind.LOCATION).ok)
        // Background without fine cannot work: still ask for fine first.
        assertEquals(PermissionAction.REQUEST_FINE_LOCATION, row(none.copy(backgroundLocation = true), PermissionKind.LOCATION).action)
        val ok = row(none.copy(fineLocation = true, backgroundLocation = true), PermissionKind.LOCATION)
        assertEquals(true, ok.ok)
        assertNull(ok.action)
    }

    @Test fun microphonePermanentlyDeniedGoesToAppSettings() {
        assertEquals(PermissionAction.OPEN_APP_SETTINGS, row(none.copy(recordPermanentlyDenied = true), PermissionKind.MICROPHONE).action)
        assertNull(row(none.copy(recordAudio = true), PermissionKind.MICROPHONE).action)
    }

    @Test fun installedAppsAreOkAndCanBeOpened() {
        val t = row(none.copy(tailscaleInstalled = true), PermissionKind.TAILSCALE)
        assertEquals(true, t.ok)
        assertEquals(PermissionAction.OPEN_APP, t.action)
        val n = row(none.copy(ntfyInstalled = true), PermissionKind.NTFY)
        assertEquals(true, n.ok)
        assertEquals(PermissionAction.OPEN_APP, n.action)
    }

    @Test fun allGoodMeansOnlyOpenButtons() {
        val rows = PermissionChecklist.rows(all)
        assertEquals(List(6) { true }, rows.map { it.ok })
        assertEquals(listOf(null, null, null, null, PermissionAction.OPEN_APP, PermissionAction.OPEN_APP), rows.map { it.action })
    }
}
