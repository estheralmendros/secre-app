package es.secre.ui.settings

import es.secre.core.api.ContextConfigStatus
import es.secre.core.api.DeviceDto
import es.secre.core.api.NetworkDef
import es.secre.signals.Geofence
import es.secre.signals.LastSentSignal
import es.secre.signals.SignalPause
import es.secre.signals.SignalQueueStatus
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SettingsPresenterTest {
    private val now = Instant.parse("2026-12-17T11:00:00Z")
    private val p = SettingsPresenter(Clock.fixed(now, ZoneOffset.UTC))
    private fun at(s: String) = Instant.parse(s)

    @Test fun pairedOnAlwaysShowsTheYear() = assertEquals("Emparejado el 12 dic 2026", p.pairedOn(at("2026-12-12T09:00:00Z")))

    @Test fun activeFirstThenRevokedWithDates() {
        val ui = p.devices(
            listOf(
                DeviceDto(1, "tablet", lastSeen = at("2026-12-14T10:00:00Z")),
                DeviceDto(2, "viejo", revokedAt = at("2026-12-03T10:00:00Z")),
                DeviceDto(3, "pixel", lastSeen = at("2026-12-17T10:57:00Z"), current = true),
                DeviceDto(4, "nuevo"),
            ),
        )
        assertEquals(listOf("pixel", "tablet", "nuevo"), ui.active.map { it.name })
        assertEquals("Visto hace 3 min", ui.active[0].seen)
        assertEquals(true, ui.active[0].current)
        assertEquals("Visto el 14 dic a las 11:00", ui.active[1].seen)
        assertEquals("Sin actividad todavía", ui.active[2].seen)
        assertEquals(listOf(RevokedRowUi(2, "viejo", "Revocado el 3 dic")), ui.revoked)
    }

    private val geofences = listOf(Geofence("casa", 40.4168, -3.7038, 200), Geofence("vieja", 41.0, 2.5, 300))

    @Test fun geofenceRowsWarnWhenThePiForgotThePlace() {
        val rows = p.geofenceRows(geofences, listOf("casa", "oficina"))
        assertEquals(listOf("casa", "vieja"), rows.map { it.place })
        assertEquals("Radio 200 m · 40,4168, 3,7038".replace("168, 3", "168, −3"), rows[0].detail)
        assertEquals(listOf(false, true), rows.map { it.unknownToPi })
        assertEquals("Radio 300 m · 41,0000, 2,5000", rows[1].detail)
    }

    @Test fun noWarningWhenThePlacesCouldNotBeLoaded() {
        assertEquals(listOf(false, false), p.geofenceRows(geofences, null).map { it.unknownToPi })
        assertEquals(emptyList<String>(), p.hintRows(geofences, null))
    }

    @Test fun hintsForPiPlacesWithoutGeofence() {
        assertEquals(listOf("oficina: sin geovalla en este teléfono"), p.hintRows(geofences, listOf("casa", "oficina")))
    }

    @Test fun networksShowNameAndPlace() {
        val rows = p.networks(listOf(NetworkDef("MiCasa_5G", "casa", "casa"), NetworkDef("Bar", "bar"), NetworkDef("X", "", "oficina")))
        assertEquals(
            listOf("→ red casa · lugar casa", "→ red bar", "→ lugar oficina"),
            rows.map { it.mapping },
        )
        assertEquals("MiCasa_5G", rows[0].ssid)
    }

    @Test fun configErrorLine() {
        assertNull(p.configError(ContextConfigStatus(present = true)))
        assertEquals(
            "context.yml tiene un error (línea 7); la Pi usa la última versión válida.",
            p.configError(ContextConfigStatus(error = "bad", line = 7)),
        )
        assertEquals(
            "context.yml tiene un error; la Pi usa la última versión válida.",
            p.configError(ContextConfigStatus(error = "bad")),
        )
    }

    @Test fun emptyQueue() {
        val q = p.queue(SignalQueueStatus())
        assertEquals("Nada pendiente", q.pending)
        assertNull(q.lastSent)
        assertNull(q.pause)
    }

    @Test fun queueCarriesTheLastError() {
        assertEquals("GEOFENCE_NOT_AVAILABLE", p.queue(SignalQueueStatus(error = "GEOFENCE_NOT_AVAILABLE")).error)
    }

    @Test fun pendingQueueShowsTheOldest() {
        val q = p.queue(SignalQueueStatus(pending = 3, oldest = at("2026-12-17T10:48:00Z")))
        assertEquals("Pendientes: 3 (la más antigua hace 12 min)", q.pending)
    }

    @Test fun lastSentPhrases() {
        fun last(type: String, key: String?) =
            p.queue(SignalQueueStatus(lastSent = LastSentSignal(type, key, at("2026-12-17T10:55:00Z")))).lastSent
        assertEquals("Wi-Fi «MiCasa_5G» hace 5 min", last("context.wifi_connected", "MiCasa_5G"))
        assertEquals("Entrada en «casa» hace 5 min", last("context.geofence_enter", "casa"))
        assertEquals("Salida de «casa» hace 5 min", last("context.geofence_exit", "casa"))
        assertEquals("Alarma apagada hace 5 min", last("context.alarm_dismissed", null))
        assertEquals("Señal hace 5 min", last("context.other", null))
    }

    @Test fun pauseIsPassedThrough() {
        assertEquals(SignalPause.WAITING_FOR_PI, p.queue(SignalQueueStatus(pause = SignalPause.WAITING_FOR_PI)).pause)
    }
}
