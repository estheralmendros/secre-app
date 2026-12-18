package es.secre.signals

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import java.time.Duration
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SignalStoreTest {
    private class MemoryPrefs : DataStore<Preferences> {
        private val flow = MutableStateFlow(emptyPreferences())
        private val mutex = Mutex()
        override val data: Flow<Preferences> = flow
        override suspend fun updateData(transform: suspend (Preferences) -> Preferences): Preferences =
            mutex.withLock { transform(flow.value).also { flow.value = it } }
    }

    private val heuristic = AlarmDismissHeuristic()
    private val now = at(12, 0)

    // Replay filters, run against both implementations.
    private fun stores(): List<SignalStore> = listOf(InMemorySignalStore(), DataStoreSignalStore(MemoryPrefs()))

    @Test fun wifiSameSsidAndHandleIsADroppedReplay() = runBlocking {
        for (s in stores()) {
            assertTrue(s.enqueueWifi("Casa", 42, "a", now))
            assertFalse(s.enqueueWifi("Casa", 42, "b", now.plusSeconds(5)))
            assertEquals(listOf("a"), s.snapshot().queue.map { it.id })
        }
    }

    @Test fun wifiNewHandleIsACandidateAndQueuePolicyDecides() = runBlocking {
        for (s in stores()) {
            s.enqueueWifi("Casa", 42, "a", now)
            // Real reconnect to the same SSID: new handle passes the replay filter, then the queue dedupes the SSID.
            assertFalse(s.enqueueWifi("Casa", 43, "b", now.plusSeconds(60)))
            assertEquals(1, s.snapshot().queue.size)
            // And after the new handle was seen, replaying it is dropped before the queue too.
            assertEquals(43L, s.snapshot().lastWifi?.handle)
        }
    }

    @Test fun wifiOtherSsidReplacesTheQueuedOne() = runBlocking {
        for (s in stores()) {
            s.enqueueWifi("Casa", 42, "a", now)
            assertTrue(s.enqueueWifi("Oficina", 50, "b", now.plusSeconds(60)))
            val q = s.snapshot().queue
            assertEquals(listOf("b"), q.map { it.id })
            assertEquals("Oficina", q.single().data["ssid"].toString().trim('"'))
        }
    }

    @Test fun geofenceRepeatInsideFiveMinutesOfSyncIsDropped() = runBlocking {
        for (s in stores()) {
            assertTrue(s.enqueueGeofence("casa", true, "a", now))
            s.recordGeofenceSync(now.plusSeconds(60))
            assertFalse(s.enqueueGeofence("casa", true, "b", now.plusSeconds(120)))
            assertEquals(listOf("a"), s.snapshot().queue.map { it.id })
        }
    }

    @Test fun geofenceRepeatOutsideTheWindowIsSent() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            s.recordGeofenceSync(now)
            assertTrue(s.enqueueGeofence("casa", true, "b", now.plus(Duration.ofMinutes(5))))
            assertEquals(listOf("a", "b"), s.snapshot().queue.map { it.id })
        }
    }

    @Test fun geofenceDifferentTransitionInsideTheWindowIsSent() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            s.recordGeofenceSync(now)
            assertTrue(s.enqueueGeofence("casa", false, "b", now.plusSeconds(30)))
        }
    }

    @Test fun geofenceRepeatWithoutAnySyncIsSent() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            assertTrue(s.enqueueGeofence("casa", true, "b", now.plusSeconds(30)))
        }
    }

    @Test fun geofenceFilterIsPerPlace() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            s.recordGeofenceSync(now)
            assertTrue(s.enqueueGeofence("oficina", true, "b", now.plusSeconds(30)))
        }
    }

    @Test fun clearingAPlaceMakesItsNextEnterAlwaysSend() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            s.recordGeofenceSync(now)
            s.clearGeofence("casa")
            assertTrue(s.enqueueGeofence("casa", true, "b", now.plusSeconds(30)))
        }
    }

    @Test fun alarmChangeEnqueuesTheDismissalOnceAndPersistsMemory() = runBlocking {
        for (s in stores()) {
            s.alarmRefresh(at(7, 0), at(6, 0), heuristic)
            assertTrue(s.alarmChanged(null, at(7, 2), heuristic, "a"))
            assertFalse(s.alarmChanged(null, at(7, 3), heuristic, "b"))
            val q = s.snapshot().queue
            assertEquals(1, q.size)
            assertEquals(SignalTypes.ALARM_DISMISSED, q.single().type)
            assertEquals("2026-12-09T07:00:00Z", q.single().data["alarm_at"].toString().trim('"'))
            assertEquals(at(7, 2), q.single().ts)
        }
    }

    @Test fun sentRemovalAndLastSent() = runBlocking {
        for (s in stores()) {
            s.enqueueWifi("Casa", 1, "a", now)
            s.recordSent(s.snapshot().queue.single(), now.plusSeconds(3))
            val st = s.snapshot()
            assertTrue(st.queue.isEmpty())
            assertEquals(LastSentSignal(SignalTypes.WIFI, "Casa", now.plusSeconds(3)), st.lastSent)
        }
    }

    @Test fun lastSentKeyForGeofenceIsThePlaceAndNullForAlarm() {
        assertEquals("casa", enter("a", "casa", now).key)
        assertNull(alarm("b", at(7, 0), now).key)
    }

    @Test fun errorsAreKept() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            s.setLastError("RETRY")
            val st = s.snapshot()
            assertEquals(1, st.queue.size)
            assertEquals("RETRY", st.lastError)
        }
    }

    @Test fun pruneRemovesStaleSignals() = runBlocking {
        for (s in stores()) {
            s.enqueueGeofence("casa", true, "a", now)
            s.prune(now.plus(Duration.ofHours(13)))
            assertTrue(s.snapshot().queue.isEmpty())
        }
    }

    @Test fun concurrentMutationsAreAtomic() = runBlocking {
        for (s in stores()) {
            (0 until 30).map { i -> async { s.enqueueGeofence("p$i", true, "id$i", now.plusSeconds(i.toLong())) } }.awaitAll()
            assertEquals(30, s.snapshot().queue.size)
        }
    }

    @Test fun dataStoreSurvivesAReloadAndDamagedJsonReadsAsEmpty() = runBlocking {
        val ds = MemoryPrefs()
        DataStoreSignalStore(ds).apply {
            enqueueGeofence("casa", true, "a", now)
            recordGeofenceSync(now)
            setLastError("NO_VPN")
        }
        val again = DataStoreSignalStore(ds).snapshot()
        assertEquals(listOf("a"), again.queue.map { it.id })
        assertEquals(now, again.geofenceSyncedAt)
        assertEquals("NO_VPN", again.lastError)

        ds.updateData { p ->
            p.toMutablePreferences().also { it[androidx.datastore.preferences.core.stringPreferencesKey("signal_state")] = "{broken" }
        }
        assertEquals(SignalState(), DataStoreSignalStore(ds).snapshot())
    }

    @Test fun aBadTimestampReadsAsEmptyInsteadOfCrashing() = runBlocking {
        val ds = MemoryPrefs()
        ds.updateData { p ->
            p.toMutablePreferences().also {
                it[androidx.datastore.preferences.core.stringPreferencesKey("signal_state")] = """{"geofenceSyncedAt":"not-a-date"}"""
            }
        }
        assertEquals(SignalState(), DataStoreSignalStore(ds).snapshot())
    }
}
