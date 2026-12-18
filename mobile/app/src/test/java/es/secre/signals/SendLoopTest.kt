package es.secre.signals

import java.time.Clock
import java.time.ZoneOffset
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SendLoopTest {
    private val now = at(12, 0)
    private val clock = Clock.fixed(now, ZoneOffset.UTC)
    private val store = InMemorySignalStore()
    private var vpn = true
    private var open = true
    private val posted = mutableListOf<String>()
    private var results = mutableMapOf<String, PostResult>()
    private val poster = SignalPoster { s ->
        posted += s.id
        results[s.id] ?: PostResult.Accepted
    }
    private val loop = SendLoop(store, poster, { vpn }, { open }, clock)

    private suspend fun seed(vararg s: QueuedSignal) {
        for (x in s) store.mutate { st -> Mutation(st.copy(queue = st.queue + x), Unit) }
    }

    @Test fun sendsOldestFirstAndEmptiesTheQueue() = runBlocking {
        seed(enter("a", "casa", at(11, 0)), exit("b", "casa", at(11, 30)))
        assertEquals(SendLoopResult.DONE, loop.run())
        assertEquals(listOf("a", "b"), posted)
        val st = store.snapshot()
        assertEquals(emptyList<QueuedSignal>(), st.queue)
        assertEquals(LastSentSignal(SignalTypes.GEOFENCE_EXIT, "casa", now), st.lastSent)
        assertNull(st.lastError)
    }

    @Test fun prunesStaleSignalsFirst() = runBlocking {
        seed(enter("old", "casa", at(11, 0).minusSeconds(13 * 3600L)), enter("new", "casa", at(11, 0)))
        loop.run()
        assertEquals(listOf("new"), posted)
    }

    @Test fun stopsOnRetryKeepingOrderAndCountsTheAttempt() = runBlocking {
        seed(enter("a", "casa", at(11, 0)), exit("b", "casa", at(11, 30)))
        results["a"] = PostResult.Failed(null, null, io = true)
        assertEquals(SendLoopResult.RETRY, loop.run())
        assertEquals(listOf("a"), posted)
        val st = store.snapshot()
        assertEquals(listOf("a", "b"), st.queue.map { it.id })
        assertEquals(1, st.queue.first().attempts)
        assertEquals(SignalErrors.RETRY, st.lastError)
    }

    @Test fun dropsAndContinues() = runBlocking {
        seed(enter("a", "casa", at(11, 0)), exit("b", "casa", at(11, 30)))
        results["a"] = PostResult.Failed(422, "EVENT_TYPE_RESERVED", io = false)
        assertEquals(SendLoopResult.DONE, loop.run())
        assertEquals(listOf("a", "b"), posted)
        assertEquals(emptyList<QueuedSignal>(), store.snapshot().queue)
        assertEquals(SignalTypes.GEOFENCE_EXIT, store.snapshot().lastSent?.type)
    }

    @Test fun pausesOn401KeepingTheQueue() = runBlocking {
        seed(enter("a", "casa", at(11, 0)), exit("b", "casa", at(11, 30)))
        results["a"] = PostResult.Failed(401, "UNAUTHORIZED", io = false)
        assertEquals(SendLoopResult.DONE, loop.run())
        assertEquals(listOf("a"), posted)
        assertEquals(2, store.snapshot().queue.size)
        assertEquals(SignalErrors.UNAUTHORIZED, store.snapshot().lastError)
    }

    @Test fun noVpnExitsWithoutPostingOrCountingAFailure() = runBlocking {
        seed(enter("a", "casa", at(11, 0)))
        vpn = false
        assertEquals(SendLoopResult.DONE, loop.run())
        assertEquals(emptyList<String>(), posted)
        val st = store.snapshot()
        assertEquals(0, st.queue.single().attempts)
        assertEquals(SignalErrors.NO_VPN, st.lastError)
    }

    @Test fun vpnIsCheckedBeforeEveryPost() = runBlocking {
        seed(enter("a", "casa", at(11, 0)), exit("b", "casa", at(11, 30)))
        var checks = 0
        val l = SendLoop(store, poster, { checks++ < 1 }, { true }, clock)
        l.run()
        assertEquals(listOf("a"), posted)
        assertEquals(1, store.snapshot().queue.size)
    }

    @Test fun emptyQueueDoesNotTouchTheVpnCheckOrErrors() = runBlocking {
        store.setLastError(SignalErrors.NO_VPN)
        var checked = false
        val l = SendLoop(store, poster, { checked = true; true }, { true }, clock)
        assertEquals(SendLoopResult.DONE, l.run())
        assertEquals(false, checked)
    }

    @Test fun closedGateDoesNothing() = runBlocking {
        seed(enter("a", "casa", at(11, 0)))
        open = false
        assertEquals(SendLoopResult.DONE, loop.run())
        assertEquals(emptyList<String>(), posted)
        assertEquals(1, store.snapshot().queue.size)
    }

    @Test fun aSignalWrittenWhileTheLoopFinishedEmptyIsSentByTheFollowUpRun() = runBlocking {
        // First run reads an empty queue; the signal lands afterwards and its kick finds the work RUNNING.
        assertEquals(SendLoopResult.DONE, loop.run())
        seed(enter("late", "casa", at(11, 59)))
        val backend = FakeWorkBackend(WorkRunState.RUNNING)
        SendScheduler(backend).kick()
        assertEquals(KickPolicy.APPEND_OR_REPLACE, backend.policies.single())
        // The appended follow-up run re-reads the queue.
        loop.run()
        assertEquals(listOf("late"), posted)
    }
}

class FakeWorkBackend(var state: WorkRunState) : WorkBackend {
    val policies = mutableListOf<KickPolicy>()
    override fun state(): WorkRunState = state
    override fun enqueue(policy: KickPolicy) {
        policies += policy
    }
}
