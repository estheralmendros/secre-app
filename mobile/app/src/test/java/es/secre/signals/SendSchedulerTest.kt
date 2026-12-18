package es.secre.signals

import org.junit.Assert.assertEquals
import org.junit.Test

class SendSchedulerTest {
    @Test fun runningAppends() = assertEquals(KickPolicy.APPEND_OR_REPLACE, kickPolicy(WorkRunState.RUNNING))

    @Test fun everythingElseReplaces() {
        for (s in WorkRunState.entries.filter { it != WorkRunState.RUNNING }) {
            assertEquals(s.name, KickPolicy.REPLACE, kickPolicy(s))
        }
    }

    @Test fun kickReadsTheStateAndEnqueuesWithThePolicy() {
        val b = FakeWorkBackend(WorkRunState.ENQUEUED)
        val s = SendScheduler(b)
        s.kick()
        b.state = WorkRunState.RUNNING
        s.kick()
        assertEquals(listOf(KickPolicy.REPLACE, KickPolicy.APPEND_OR_REPLACE), b.policies)
    }
}
