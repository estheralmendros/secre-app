package es.secre.signals

import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SignalIntakeTest {
    private val clock = Clock.fixed(at(12, 0), ZoneOffset.UTC)
    private val store = InMemorySignalStore()
    private var open = true
    private var kicks = 0
    private var n = 0
    private val intake = SignalIntake(store, { open }, clock, { kicks++ }, AlarmDismissHeuristic()) { "id${n++}" }

    @Test fun wifiIsNormalizedQueuedAndKicks() = runBlocking {
        intake.onWifi("\"MiCasa_5G\"", 7)
        val q = store.snapshot().queue
        assertEquals(SignalTypes.WIFI, q.single().type)
        assertEquals("MiCasa_5G", q.single().key)
        assertEquals(at(12, 0), q.single().ts)
        assertEquals(1, kicks)
    }

    @Test fun unreadableSsidSendsNothingAndRecordsTheFailure() = runBlocking {
        intake.onWifi("<unknown ssid>", 7)
        intake.onWifi(null, 8)
        val st = store.snapshot()
        assertEquals(emptyList<QueuedSignal>(), st.queue)
        assertEquals(SignalErrors.WIFI_SSID_UNREADABLE, st.lastError)
        assertEquals(0, kicks)
    }

    @Test fun replayedWifiDoesNotKick() = runBlocking {
        intake.onWifi("Casa", 7)
        intake.onWifi("Casa", 7)
        assertEquals(1, kicks)
    }

    @Test fun geofenceEventsBecomeEnterAndExit() = runBlocking {
        intake.onGeofence("casa", true)
        intake.onGeofence("casa", false)
        assertEquals(listOf(SignalTypes.GEOFENCE_ENTER, SignalTypes.GEOFENCE_EXIT), store.snapshot().queue.map { it.type })
        assertEquals(2, kicks)
    }

    @Test fun closedGateDropsEverythingAndNeverKicks() = runBlocking {
        open = false
        intake.onWifi("Casa", 1)
        intake.onGeofence("casa", true)
        intake.onAlarmChanged(null)
        assertEquals(emptyList<QueuedSignal>(), store.snapshot().queue)
        assertEquals(0, kicks)
    }

    @Test fun closedGateStillTracksTheAlarmSoNothingStaleIsSentLater() = runBlocking {
        open = false
        intake.onAlarmChanged(at(9, 0))
        assertEquals(at(9, 0), store.snapshot().alarm.tracked)
    }

    @Test fun alarmDismissalIsQueuedOnce() = runBlocking {
        store.alarmRefresh(at(11, 59), at(6, 0), AlarmDismissHeuristic())
        intake.onAlarmChanged(null)
        intake.onAlarmChanged(null)
        assertEquals(listOf(SignalTypes.ALARM_DISMISSED), store.snapshot().queue.map { it.type })
        assertEquals(1, kicks)
    }

    @Test fun alarmRefreshNeverSends() = runBlocking {
        store.alarmRefresh(at(10, 0), at(6, 0), AlarmDismissHeuristic())
        intake.onAlarmRefresh(null)
        assertEquals(emptyList<QueuedSignal>(), store.snapshot().queue)
        assertNull(store.snapshot().alarm.tracked)
    }

    @Test fun refreshAtColdStartThenChangeRightAfterTheRingStillSendsTheDismissal() = runBlocking {
        store.alarmRefresh(at(11, 59), at(6, 0), AlarmDismissHeuristic())
        intake.onAlarmRefresh(at(18, 0)) // process cold-started by the alarm broadcast, next alarm already tomorrow's
        intake.onAlarmChanged(at(18, 0))
        assertEquals(listOf(SignalTypes.ALARM_DISMISSED), store.snapshot().queue.map { it.type })
    }

    @Suppress("unused") private val unused: Instant? = null
}
