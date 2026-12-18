package es.secre.signals

import kotlinx.coroutines.CancellationException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class SignalLifecycleCancellationTest {
    @Test fun failuresAreCaptured() {
        val r = runCatchingCancellable { error("boom") }
        assertTrue(r.isFailure)
    }

    @Test fun successIsReturned() {
        assertEquals(3, runCatchingCancellable { 3 }.getOrNull())
    }

    @Test fun cancellationIsRethrown() {
        try {
            runCatchingCancellable { throw CancellationException("stop") }
            fail("expected CancellationException")
        } catch (_: CancellationException) {
        }
    }
}
