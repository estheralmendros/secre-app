package es.secre.signals

import java.time.Clock
import java.time.ZoneOffset
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class GeofenceRequestsTest {
    private val casa = Geofence("casa", 40.4168, -3.7038, 200)
    private val oficina = Geofence("oficina", 40.45, -3.69, 300)

    @Test fun planUsesPlaceAsRequestIdAndTheSpecConstants() {
        val plan = GeofenceRequests.build(listOf(casa, oficina))
        assertEquals(listOf("casa", "oficina"), plan.fences.map { it.requestId })
        assertEquals(200f, plan.fences[0].radiusM, 0f)
        assertEquals(setOf(GeofenceTransition.ENTER, GeofenceTransition.EXIT), plan.fences[0].transitions)
        assertEquals(120_000, plan.fences[0].responsivenessMs)
        assertEquals(40.4168, plan.fences[0].lat, 0.0)
        assertEquals(-3.7038, plan.fences[0].lng, 0.0)
        assertEquals(true, plan.initialTriggerEnter)
        assertTrue(plan.fences.all { it.neverExpires })
    }

    @Test fun emptyGeofencesGiveAnEmptyPlan() {
        assertTrue(GeofenceRequests.build(emptyList()).fences.isEmpty())
    }

    // GeofenceManager over seams
    private class Registrar(var result: GeofenceRegistration = GeofenceRegistration.Ok) : GeofenceRegistrar {
        val plans = mutableListOf<GeofencePlan>()
        override suspend fun replaceAll(plan: GeofencePlan): GeofenceRegistration {
            plans += plan
            return result
        }
    }

    private val now = at(12, 0)
    private val clock = Clock.fixed(now, ZoneOffset.UTC)
    private val signals = InMemorySignalStore()
    private val fences = InMemoryGeofenceStore(listOf(casa))
    private val registrar = Registrar()
    private var granted = true
    private val manager = RegisteringGeofenceManager(fences, signals, registrar, { granted }, clock)

    @Test fun syncRegistersAndRecordsSyncedAt() = runBlocking {
        manager.sync()
        assertEquals(1, registrar.plans.single().fences.size)
        assertEquals(now, signals.snapshot().geofenceSyncedAt)
    }

    @Test fun syncWithoutPermissionIsANoOp() = runBlocking {
        granted = false
        manager.sync()
        assertTrue(registrar.plans.isEmpty())
        assertEquals(null, signals.snapshot().geofenceSyncedAt)
    }

    @Test fun notAvailableIsRecordedAsAnError() = runBlocking {
        registrar.result = GeofenceRegistration.NotAvailable
        manager.sync()
        assertEquals(SignalErrors.GEOFENCE_NOT_AVAILABLE, signals.snapshot().lastError)
    }

    @Test fun okClearsAStaleGeofenceError() = runBlocking {
        signals.setLastError(SignalErrors.GEOFENCE_NOT_AVAILABLE)
        manager.sync()
        assertEquals(null, signals.snapshot().lastError)
    }

    @Test fun okKeepsAnUnrelatedError() = runBlocking {
        signals.setLastError(SignalErrors.NO_VPN)
        manager.sync()
        assertEquals(SignalErrors.NO_VPN, signals.snapshot().lastError)
    }

    @Test fun savingOrDeletingAFenceClearsItsReplayEntry() = runBlocking {
        val store = ClearingGeofenceStore(fences, signals)
        signals.enqueueGeofence("casa", true, "a", now)
        signals.recordGeofenceSync(now)
        store.save(casa.copy(radiusM = 300))
        assertTrue(signals.enqueueGeofence("casa", true, "b", now.plusSeconds(10)))
        signals.recordGeofenceSync(now)
        store.delete("casa")
        assertTrue(signals.enqueueGeofence("casa", true, "c", now.plusSeconds(20)))
    }

    @Test fun renamingClearsBothPlaces() = runBlocking {
        val store = ClearingGeofenceStore(fences, signals)
        signals.enqueueGeofence("casa", true, "a", now)
        signals.recordGeofenceSync(now)
        store.save(casa.copy(place = "hogar"), replacing = "casa")
        assertTrue(signals.enqueueGeofence("casa", true, "b", now.plusSeconds(10)))
        assertEquals(listOf("hogar"), fences.current.value.map { it.place })
    }

    @Test fun aSecondSyncWithSameFencesWithin24hIsSkipped() = runBlocking {
        var t = now
        val ticking = object : Clock() {
            override fun getZone() = ZoneOffset.UTC
            override fun withZone(zone: java.time.ZoneId?) = this
            override fun instant() = t
        }
        val m = RegisteringGeofenceManager(fences, signals, registrar, { granted }, ticking)
        m.sync()
        t = now.plusSeconds(3600)
        m.sync()
        assertEquals(1, registrar.plans.size)
        assertEquals(now, signals.snapshot().geofenceSyncedAt) // the replay window is not slid by a skipped sync
        fences.save(oficina)
        m.sync()
        assertEquals(2, registrar.plans.size)
        t = now.plusSeconds(3600 * 26)
        m.sync()
        assertEquals(3, registrar.plans.size)
    }

    @Test fun aFailedRegistrationIsRetriedOnTheNextSync() = runBlocking {
        registrar.result = GeofenceRegistration.Failed
        manager.sync()
        registrar.result = GeofenceRegistration.Ok
        manager.sync()
        assertEquals(2, registrar.plans.size)
    }

    @Suppress("unused") private val unused = MutableStateFlow(0)
}
