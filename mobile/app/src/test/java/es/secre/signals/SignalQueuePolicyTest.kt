package es.secre.signals

import java.time.Duration
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class SignalQueuePolicyTest {
    private val now = at(12, 0)

    @Test fun appendsOtherTypesAndKeepsTsOrder() {
        val q = listOf(enter("a", "casa", at(11, 0)))
        val out = SignalQueuePolicy.enqueue(q, exit("b", "casa", at(10, 30)), null, now)
        assertEquals(listOf("b", "a"), out.map { it.id })
    }

    @Test fun wifiReplacesAQueuedWifiWithAnotherSsid() {
        val q = listOf(wifi("a", "Casa", at(11, 0)), enter("e", "casa", at(11, 5)))
        val out = SignalQueuePolicy.enqueue(q, wifi("b", "Oficina", at(11, 30)), null, now)
        assertEquals(listOf("e", "b"), out.map { it.id })
    }

    @Test fun wifiWithTheSameSsidAsAQueuedOneIsIgnored() {
        val q = listOf(wifi("a", "Casa", at(11, 0)))
        assertEquals(q, SignalQueuePolicy.enqueue(q, wifi("b", "Casa", at(11, 30)), null, now))
    }

    @Test fun wifiSameSsidAsLastSentWithinTenMinutesIsIgnored() {
        val last = LastSentSignal(SignalTypes.WIFI, "Casa", now.minus(Duration.ofMinutes(9)))
        assertTrue(SignalQueuePolicy.enqueue(emptyList(), wifi("b", "Casa", now), last, now).isEmpty())
    }

    @Test fun wifiSameSsidAsLastSentAfterTenMinutesIsKept() {
        val last = LastSentSignal(SignalTypes.WIFI, "Casa", now.minus(Duration.ofMinutes(10)))
        assertEquals(1, SignalQueuePolicy.enqueue(emptyList(), wifi("b", "Casa", now), last, now).size)
    }

    @Test fun wifiDifferentSsidThanLastSentIsKept() {
        val last = LastSentSignal(SignalTypes.WIFI, "Casa", now.minus(Duration.ofMinutes(1)))
        assertEquals(1, SignalQueuePolicy.enqueue(emptyList(), wifi("b", "Oficina", now), last, now).size)
    }

    @Test fun lastSentOfAnotherTypeDoesNotDedupeWifi() {
        val last = LastSentSignal(SignalTypes.GEOFENCE_ENTER, "Casa", now.minus(Duration.ofMinutes(1)))
        assertEquals(1, SignalQueuePolicy.enqueue(emptyList(), wifi("b", "Casa", now), last, now).size)
    }

    @Test fun pruneDropsSignalsOlderThanTwelveHours() {
        val q = listOf(enter("old", "casa", now.minus(Duration.ofHours(12)).minusSeconds(1)), enter("edge", "casa", now.minus(Duration.ofHours(12))))
        assertEquals(listOf("edge"), SignalQueuePolicy.prune(q, now).map { it.id })
    }

    @Test fun enqueueDropsStaleOnes() {
        val q = listOf(enter("old", "casa", now.minus(Duration.ofHours(13))))
        val out = SignalQueuePolicy.enqueue(q, enter("new", "casa", now), null, now)
        assertEquals(listOf("new"), out.map { it.id })
    }

    @Test fun capsAtFiftyDroppingTheOldest() {
        var q = emptyList<QueuedSignal>()
        for (i in 0 until 55) q = SignalQueuePolicy.enqueue(q, enter("s$i", "p", now.minusSeconds(100L - i)), null, now)
        assertEquals(50, q.size)
        assertEquals("s5", q.first().id)
        assertEquals("s54", q.last().id)
    }

    @Test fun orderIsStableForEqualTimestamps() {
        var q = emptyList<QueuedSignal>()
        q = SignalQueuePolicy.enqueue(q, enter("a", "p", now), null, now)
        q = SignalQueuePolicy.enqueue(q, exit("b", "p", now), null, now)
        assertEquals(listOf("a", "b"), q.map { it.id })
    }

    // outcome
    @Test fun outcomeMapping() {
        val o = SignalQueuePolicy::outcome
        assertEquals(SendOutcome.Sent, o(202, null, false))
        assertEquals(SendOutcome.Retry, o(null, null, true))
        assertEquals(SendOutcome.Retry, o(500, null, false))
        assertEquals(SendOutcome.Retry, o(502, "X", false))
        assertEquals(SendOutcome.Retry, o(503, "BUS_FULL", false))
        assertEquals(SendOutcome.Retry, o(429, "RATE_LIMITED", false))
        assertEquals(SendOutcome.Retry, o(403, "FORBIDDEN_IDENTITY", false))
        assertEquals(SendOutcome.Pause, o(401, "UNAUTHORIZED", false))
        assertEquals(SendOutcome.Drop, o(422, "EVENT_TYPE_RESERVED", false))
        assertEquals(SendOutcome.Drop, o(422, "VALIDATION_ERROR", false))
        assertEquals(SendOutcome.Drop, o(400, null, false))
        assertEquals(SendOutcome.Drop, o(404, null, false))
        assertEquals(SendOutcome.Drop, o(403, "OTHER", false))
    }
}
