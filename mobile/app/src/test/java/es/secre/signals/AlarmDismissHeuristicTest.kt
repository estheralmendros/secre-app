package es.secre.signals

import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AlarmDismissHeuristicTest {
    private val h = AlarmDismissHeuristic()
    private val empty = AlarmMemory(null, null, null, null)

    private fun mem(tracked: Instant? = null, original: Instant? = null, sentFor: Instant? = null, sentAt: Instant? = null) =
        AlarmMemory(tracked, original, sentFor, sentAt)

    // Row 8
    @Test fun noPreviousAlarmOnlyTracks() {
        val r = h.onChange(empty, at(7, 0), at(8, 0))
        assertNull(r.send)
        assertEquals(mem(tracked = at(8, 0)), r.memory)
    }

    @Test fun nothingChangedIsANoOp() {
        val m = mem(tracked = at(8, 0))
        val r = h.onChange(m, at(7, 0), at(8, 0))
        assertNull(r.send)
        assertEquals(m, r.memory)
    }

    // Row 2
    @Test fun ringedAndDismissedWithNoNextAlarmSends() {
        val r = h.onChange(mem(tracked = at(7, 0)), at(7, 2), null)
        assertEquals(at(7, 0), r.send)
        assertEquals(mem(null, null, at(7, 0), at(7, 2)), r.memory)
    }

    @Test fun ringedAndDismissedWithFarNextAlarmSends() {
        val r = h.onChange(mem(tracked = at(7, 0)), at(7, 29), at(7, 0).plusSeconds(86_400))
        assertEquals(at(7, 0), r.send)
        assertEquals(at(7, 0).plusSeconds(86_400), r.memory.tracked)
    }

    @Test fun dismissExactlyAtTheWindowEdgesStillCounts() {
        assertEquals(at(7, 0), h.onChange(mem(tracked = at(7, 0)), at(7, 0), null).send)
        assertEquals(at(7, 0), h.onChange(mem(tracked = at(7, 0)), at(7, 30), null).send)
    }

    @Test fun rowTwoWithSentForEqualToKeyDoesNotSendButSlidesSentAt() {
        val m = mem(tracked = at(7, 0), sentFor = at(7, 0), sentAt = at(6, 0))
        val r = h.onChange(m, at(7, 5), null)
        assertNull(r.send)
        assertEquals(mem(null, null, at(7, 0), at(7, 5)), r.memory)
    }

    // Row 3
    @Test fun snoozeOnlyTracksTheNewTimeAndRemembersTheOriginal() {
        val r = h.onChange(mem(tracked = at(7, 0)), at(7, 1), at(7, 10))
        assertNull(r.send)
        assertEquals(mem(tracked = at(7, 10), original = at(7, 0)), r.memory)
    }

    @Test fun secondSnoozeKeepsTheFirstOriginal() {
        val r = h.onChange(mem(tracked = at(7, 10), original = at(7, 0)), at(7, 11), at(7, 20))
        assertNull(r.send)
        assertEquals(mem(tracked = at(7, 20), original = at(7, 0)), r.memory)
    }

    // Row 4
    @Test fun snoozedAlarmDismissedEarlySendsTheOriginal() {
        val m = mem(tracked = at(7, 10), original = at(7, 0))
        val r = h.onChange(m, at(7, 5), at(7, 0).plusSeconds(86_400))
        assertEquals(at(7, 0), r.send)
        assertEquals(mem(at(7, 0).plusSeconds(86_400), null, at(7, 0), at(7, 5)), r.memory)
    }

    @Test fun snoozedEarlyDismissSendsOnlyOnce() {
        val m = mem(tracked = at(7, 10), original = at(7, 0), sentFor = at(7, 0), sentAt = at(7, 0))
        val r = h.onChange(m, at(7, 5), null)
        assertNull(r.send)
    }

    @Test fun snoozedEarlyDismissTooLateAfterTheOriginalIsStale() {
        // now > original + 2*window and now < prev: row 4 does not match.
        val m = mem(tracked = at(8, 30), original = at(7, 0))
        val r = h.onChange(m, at(8, 5), null)
        assertNull(r.send)
    }

    // Row 5
    @Test fun upcomingAlarmDismissedFromItsNotificationSends() {
        val r = h.onChange(mem(tracked = at(7, 0)), at(6, 30), at(7, 0).plusSeconds(86_400))
        assertEquals(at(7, 0), r.send)
        assertEquals(mem(at(7, 0).plusSeconds(86_400), null, at(7, 0), at(6, 30)), r.memory)
    }

    @Test fun upcomingEarlyDismissSendsOnce() {
        val m = mem(tracked = at(7, 0), sentFor = at(7, 0), sentAt = at(5, 0))
        assertNull(h.onChange(m, at(6, 30), null).send)
    }

    @Test fun upcomingExactlyAtEarlyWindowEdge() {
        assertEquals(at(7, 0), h.onChange(mem(tracked = at(7, 0)), at(6, 0), null).send)
    }

    // Row 6
    @Test fun alarmChangedWellAheadDoesNotSend() {
        val r = h.onChange(mem(tracked = at(7, 0)), at(5, 59), at(9, 0))
        assertNull(r.send)
        assertEquals(mem(tracked = at(9, 0)), r.memory)
    }

    @Test fun alarmCancelledWellAheadDoesNotSend() {
        val r = h.onChange(mem(tracked = at(7, 0)), at(3, 0), null)
        assertNull(r.send)
        assertNull(r.memory.tracked)
    }

    // Row 7
    @Test fun staleAlarmAfterThePhoneWasOffDoesNotSend() {
        val r = h.onChange(mem(tracked = at(7, 0), original = at(6, 50)), at(7, 31), at(9, 0))
        assertNull(r.send)
        assertEquals(mem(tracked = at(9, 0)), r.memory)
    }

    // Row 1
    @Test fun newNearAlarmRightAfterASendBelongsToTheReportedAlarm() {
        val m = mem(tracked = at(8, 0), sentFor = at(7, 0), sentAt = at(7, 0))
        val r = h.onChange(m, at(7, 1), at(7, 11))
        assertNull(r.send)
        assertEquals(mem(tracked = at(7, 11), original = at(7, 0), sentFor = at(7, 0), sentAt = at(7, 0)), r.memory)
    }

    @Test fun rowOneNeedsNextStrictlyAfterNowOtherwiseFallsThrough() {
        val m = mem(tracked = at(8, 0), sentFor = at(7, 0), sentAt = at(7, 0))
        // next == now is not a new near alarm; the upcoming 08:00 alarm is treated as dismissed early (row 5).
        assertEquals(at(8, 0), h.onChange(m, at(7, 1), at(7, 1)).send)
    }

    @Test fun rowOneExpiresAfterTheWindow() {
        val m = mem(tracked = at(9, 0), sentFor = at(7, 0), sentAt = at(7, 0))
        val r = h.onChange(m, at(7, 31), at(7, 40))
        // Falls to row 6 (prev well ahead): tracked only, original not set.
        assertNull(r.send)
        assertEquals(mem(tracked = at(7, 40), sentFor = at(7, 0), sentAt = at(7, 0)), r.memory)
    }

    // Sequences
    private fun run(start: AlarmMemory, vararg steps: Pair<Instant, Instant?>): Pair<AlarmMemory, List<Instant>> {
        var m = start
        val sends = mutableListOf<Instant>()
        for ((now, next) in steps) {
            val r = h.onChange(m, now, next)
            r.send?.let(sends::add)
            m = r.memory
        }
        return m to sends
    }

    private val tomorrow = at(7, 0).plusSeconds(86_400)

    @Test fun ringThenSnoozeThenSnoozeRingsThenDismissSendsOnce() {
        val (_, sends) = run(
            mem(tracked = at(7, 0)),
            at(7, 0) to tomorrow, // clock app updates at ring time -> send
            at(7, 1) to at(7, 11), // snooze 10 min
            at(7, 11) to tomorrow, // snooze rings, clock app moves on
            at(7, 12) to at(7, 22), // snooze again
            at(7, 22) to tomorrow,
            at(7, 23) to at(7, 33),
            at(7, 33) to tomorrow, // final ring / dismiss
        )
        assertEquals(listOf(at(7, 0)), sends)
    }


    // PRD section 4 example (10-min snooze): the documented row is hit at every step.
    @Test fun prdExampleHitsTheDocumentedRowAtEachStep() {
        var m = mem(tracked = at(7, 0))
        fun step(now: Instant, next: Instant?, send: Instant?, expected: AlarmMemory) {
            val r = h.onChange(m, now, next)
            assertEquals(send, r.send)
            assertEquals(expected, r.memory)
            m = r.memory
        }
        step(at(7, 0), tomorrow, at(7, 0), mem(tomorrow, null, at(7, 0), at(7, 0))) // row 2
        step(at(7, 1), at(7, 11), null, mem(at(7, 11), at(7, 0), at(7, 0), at(7, 0))) // row 1
        step(at(7, 11), tomorrow, null, mem(tomorrow, null, at(7, 0), at(7, 11))) // row 2, sentAt slides
        step(at(7, 12), at(7, 22), null, mem(at(7, 22), at(7, 0), at(7, 0), at(7, 11))) // row 1
        step(at(7, 22), tomorrow, null, mem(tomorrow, null, at(7, 0), at(7, 22))) // row 2
        step(at(7, 23), at(7, 33), null, mem(at(7, 33), at(7, 0), at(7, 0), at(7, 22))) // row 1
        step(at(7, 33), tomorrow, null, mem(tomorrow, null, at(7, 0), at(7, 33))) // row 2, final dismiss
    }

    @Test fun ringThenFourSnoozesLongerThanTheWindowSendsOnce() {
        val steps = mutableListOf<Pair<Instant, Instant?>>(at(7, 0) to tomorrow)
        var t = at(7, 1)
        repeat(4) {
            steps += t to t.plusSeconds(600)
            steps += t.plusSeconds(600) to tomorrow
            t = t.plusSeconds(660)
        }
        val (_, sends) = run(mem(tracked = at(7, 0)), *steps.toTypedArray())
        assertEquals(listOf(at(7, 0)), sends)
    }

    @Test fun clockAppThatOnlyUpdatesOnDismissAfterFourSnoozesSendsOnce() {
        val (_, sends) = run(
            mem(tracked = at(7, 0)),
            at(7, 1) to at(7, 11),
            at(7, 12) to at(7, 22),
            at(7, 23) to at(7, 33),
            at(7, 34) to at(7, 44),
            at(7, 45) to tomorrow, // dismissed for good
        )
        assertEquals(listOf(at(7, 0)), sends)
    }

    @Test fun repeatedIdenticalChangesSendOnce() {
        val (_, sends) = run(mem(tracked = at(7, 0)), at(7, 1) to null, at(7, 2) to null, at(7, 3) to null)
        assertEquals(listOf(at(7, 0)), sends)
    }

    // onRefresh
    @Test fun refreshNeverSendsAndTracksTheCurrentAlarm() {
        val m = h.onRefresh(mem(tracked = at(7, 0)), at(8, 2), at(9, 0))
        assertEquals(at(9, 0), m.tracked)
    }

    @Test fun refreshRightAfterTheRingKeepsTrackedSoTheDismissalIsStillDetected() {
        // Cold start by AlarmReceiver: the refresh must not overwrite the alarm that just rang.
        val refreshed = h.onRefresh(mem(tracked = at(7, 0)), at(7, 2), at(9, 0))
        assertEquals(at(7, 0), refreshed.tracked)
        val r = h.onChange(refreshed, at(7, 2), null)
        assertEquals(at(7, 0), r.send)
    }

    @Test fun refreshOutsideTheRingWindowRelearns() {
        assertEquals(at(9, 0), h.onRefresh(mem(tracked = at(7, 0)), at(7, 31), at(9, 0)).tracked)
        assertEquals(at(9, 0), h.onRefresh(mem(tracked = at(8, 0)), at(7, 59), at(9, 0)).tracked)
    }

    @Test fun staleOriginalDoesNotLeaveTrackedStale() {
        // Rows 4/5 blocked by a stale original: the last fallback must still re-learn the alarm.
        val r = h.onChange(mem(tracked = at(8, 0), original = at(5, 0)), at(7, 50), at(8, 5))
        assertNull(r.send)
        assertEquals(mem(tracked = at(8, 5)), r.memory)
    }

    @Test fun refreshDropsAStaleChain() {
        val m = h.onRefresh(mem(tracked = at(7, 10), original = at(7, 0), sentFor = at(7, 0), sentAt = at(7, 0)), at(10, 0), at(11, 0))
        assertNull(m.original)
        assertEquals(at(11, 0), m.tracked)
        assertEquals(at(7, 0), m.sentFor)
    }

    @Test fun refreshKeepsALiveSnoozeChain() {
        val m = h.onRefresh(mem(tracked = at(7, 10), original = at(7, 0)), at(7, 5), at(7, 10))
        assertEquals(at(7, 0), m.original)
    }
}
