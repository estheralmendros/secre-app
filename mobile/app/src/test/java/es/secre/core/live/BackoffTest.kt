package es.secre.core.live

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class BackoffTest {
    @Test fun sequenceWithoutJitter() {
        val b = Backoff { 0.5 }
        assertEquals(listOf(1_000L, 2_000L, 5_000L, 10_000L, 30_000L, 30_000L, 30_000L), (0..6).map { b.delayMs(it) })
    }

    @Test fun jitterIsPlusMinus20Percent() {
        assertEquals(800L, Backoff { 0.0 }.delayMs(0))
        assertEquals(1_200L, Backoff { 0.999999999 }.delayMs(0))
        assertEquals(24_000L, Backoff { 0.0 }.delayMs(4))
        val r = java.util.Random(1)
        val b = Backoff { r.nextDouble() }
        repeat(200) { assertTrue(b.delayMs(2) in 4_000L..6_000L) }
    }
}
