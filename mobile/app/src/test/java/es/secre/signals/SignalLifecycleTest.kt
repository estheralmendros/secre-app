package es.secre.signals

import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SignalLifecycleTest {
    private val clock = Clock.fixed(at(12, 0), ZoneOffset.UTC)
    private val store = InMemorySignalStore()
    private var kicks = 0
    private val intake = SignalIntake(store, { true }, clock, { kicks++ }, AlarmDismissHeuristic()) { "id" }
    private val calls = mutableListOf<String>()
    private var nextAlarm: Instant? = at(13, 0)
    private val geofences = object : GeofenceManager {
        override suspend fun sync() {
            calls += "geofence"
        }
    }

    private var vpnUp = true

    private fun lifecycle(failing: Set<String> = emptySet()) = SignalLifecycle(
        registrations = listOf("wifi", "vpn", "refresh").map { name ->
            Registration {
                calls += name
                if (name in failing) error("boom")
            }
        },
        geofences = geofences,
        alarm = { nextAlarm },
        intake = intake,
        store = store,
        kicker = { kicks++ },
        vpn = { vpnUp },
    )

    @Test fun registersEverythingAndRelearnsTheAlarmWithoutSending() = runBlocking {
        lifecycle().registerAll()
        assertEquals(listOf("wifi", "vpn", "refresh", "geofence"), calls)
        assertEquals(at(13, 0), store.snapshot().alarm.tracked)
        assertEquals(emptyList<QueuedSignal>(), store.snapshot().queue)
        assertEquals(0, kicks)
    }

    @Test fun oneFailingRegistrationDoesNotStopTheOthers() = runBlocking {
        lifecycle(failing = setOf("wifi")).registerAll()
        assertEquals(listOf("wifi", "vpn", "refresh", "geofence"), calls)
        assertNull(store.snapshot().lastError)
    }

    @Test fun kicksTheSendWorkerOnlyWhenTheQueueIsNotEmpty() = runBlocking {
        store.enqueueGeofence("casa", true, "a", at(11, 0))
        lifecycle().registerAll()
        assertEquals(1, kicks)
    }

    @Test fun vpnComingUpReplaysAPendingQueue() = runBlocking {
        store.enqueueGeofence("casa", true, "a", at(11, 0))
        lifecycle().onVpnChanged()
        assertEquals(1, kicks)
    }

    @Test fun vpnEventsWithNothingPendingOrNoVpnDoNotKick() = runBlocking {
        lifecycle().onVpnChanged()
        store.enqueueGeofence("casa", true, "a", at(11, 0))
        vpnUp = false
        lifecycle().onVpnChanged()
        assertEquals(0, kicks)
    }
}
