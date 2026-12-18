package es.secre.signals

import app.cash.turbine.test
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Test

class StoreSignalQueueTest {
    private val store = InMemorySignalStore()
    private val paired = MutableStateFlow(true)
    private var kicks = 0
    private val queue = StoreSignalQueue(store, paired) { kicks++ }

    @Test fun statusReflectsPendingOldestAndLastSent() = runBlocking {
        store.enqueueGeofence("casa", true, "a", at(11, 0))
        store.enqueueGeofence("casa", false, "b", at(11, 30))
        queue.status.test {
            val s = awaitItem()
            assertEquals(2, s.pending)
            assertEquals(at(11, 0), s.oldest)
            assertEquals(null, s.pause)
            store.recordSent(store.snapshot().queue.first(), at(12, 0))
            val s2 = awaitItem()
            assertEquals(1, s2.pending)
            assertEquals(LastSentSignal(SignalTypes.GEOFENCE_ENTER, "casa", at(12, 0)), s2.lastSent)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test fun unpairedPausesAsNotPaired() = runBlocking {
        paired.value = false
        queue.status.test {
            assertEquals(SignalPause.NOT_PAIRED, awaitItem().pause)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test fun noVpnOrRetryShowsWaitingForPi() = runBlocking {
        store.setLastError(SignalErrors.NO_VPN)
        queue.status.test {
            assertEquals(SignalPause.WAITING_FOR_PI, awaitItem().pause)
            store.setLastError(SignalErrors.RETRY)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test fun locationErrorsAreExposedForAjustes() = runBlocking {
        store.setLastError(SignalErrors.WIFI_SSID_UNREADABLE)
        queue.status.test {
            assertEquals(SignalErrors.WIFI_SSID_UNREADABLE, awaitItem().error)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test fun pairingAgainClearsAnUnauthorizedPauseAndKicks() = runBlocking {
        store.setLastError(SignalErrors.UNAUTHORIZED)
        queue.onSessionRestored()
        assertEquals(null, store.snapshot().lastError)
        assertEquals(1, kicks)
    }

    @Test fun restoringTheSessionKeepsUnrelatedErrors() = runBlocking {
        store.setLastError(SignalErrors.NO_VPN)
        queue.onSessionRestored()
        assertEquals(SignalErrors.NO_VPN, store.snapshot().lastError)
        assertEquals(1, kicks)
    }

    @Test fun sendNowKicks() {
        queue.sendNow()
        assertEquals(1, kicks)
    }
}
