package es.secre.ui.settings

import es.secre.core.api.DeviceDto
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Test

class RePairNameTest {
    private fun d(name: String, revoked: Boolean = false) =
        DeviceDto(id = name.hashCode().toLong(), name = name, revokedAt = if (revoked) Instant.parse("2026-12-01T00:00:00Z") else null)

    @Test fun firstFreeSuffixIsTwo() {
        assertEquals("pixel-2", RePairName.suggest("pixel", listOf(d("pixel"), d("tablet"))))
    }

    @Test fun skipsTakenSuffixes() {
        assertEquals("pixel-3", RePairName.suggest("pixel", listOf(d("pixel"), d("pixel-2"))))
        assertEquals("pixel-4", RePairName.suggest("pixel", listOf(d("pixel"), d("pixel-2"), d("pixel-3"))))
    }

    @Test fun revokedDevicesDoNotHoldNames() {
        assertEquals("pixel-2", RePairName.suggest("pixel", listOf(d("pixel"), d("pixel-2", revoked = true))))
    }

    @Test fun namesAreComparedIgnoringCase() {
        assertEquals("pixel-3", RePairName.suggest("pixel", listOf(d("Pixel-2"))))
    }

    @Test fun worksWithoutDeviceList() {
        assertEquals("pixel-8-2", RePairName.suggest("pixel-8", emptyList()))
    }
}
