package es.secre.signals

import es.secre.core.api.InstantSerializer
import java.time.Duration
import java.time.Instant
import kotlinx.serialization.Serializable

/** prd5 section 4: what the heuristic remembers between `NEXT_ALARM_CLOCK_CHANGED` broadcasts (persisted). */
@Serializable
data class AlarmMemory(
    @Serializable(with = InstantSerializer::class) val tracked: Instant? = null, // next alarm time last seen
    @Serializable(with = InstantSerializer::class) val original: Instant? = null, // first alarm of a snooze chain
    @Serializable(with = InstantSerializer::class) val sentFor: Instant? = null, // alarm a signal was sent for
    @Serializable(with = InstantSerializer::class) val sentAt: Instant? = null, // when that signal was enqueued
)

/** Pure decision table of prd5 section 4: did a wake-up just happen? Rows are evaluated top to bottom. */
class AlarmDismissHeuristic(
    val window: Duration = Duration.ofMinutes(30),
    val snoozeMax: Duration = Duration.ofMinutes(30),
    val earlyWindow: Duration = Duration.ofMinutes(60),
) {
    /** [send] = the alarm time to report, or null. */
    data class Result(val memory: AlarmMemory, val send: Instant?)

    fun onChange(memory: AlarmMemory, now: Instant, next: Instant?): Result {
        val prev = memory.tracked
        val key = memory.original ?: prev
        val nearNext = next != null && next.isAfter(now) && !next.isAfter(now + snoozeMax)
        val inWindow = prev != null && !prev.isAfter(now) && !now.isAfter(prev + window)
        val sentAt = memory.sentAt

        // 1. New near alarm right after a send: the snooze chain belongs to the alarm already reported.
        if (sentAt != null && !now.isAfter(sentAt + window) && nearNext && next != prev) {
            return Result(memory.copy(tracked = next, original = memory.sentFor), null)
        }
        // 2. Rang and was dismissed.
        if (inWindow && key != null && (next == null || next.isAfter(now + snoozeMax))) {
            return reported(memory, key, next, now)
        }
        // 3. Snoozed.
        if (inWindow && nearNext) return Result(memory.copy(tracked = next, original = key), null)
        // 4. Snoozed alarm dismissed early.
        val original = memory.original
        if (original != null && prev != null && now.isBefore(prev) && !now.isAfter(original + window.multipliedBy(2)) && next != prev) {
            return reported(memory, original, next, now)
        }
        // 5. Upcoming alarm dismissed early (from its notification).
        if (original == null && prev != null && now.isBefore(prev) && !prev.isAfter(now + earlyWindow) && next != prev) {
            return reported(memory, prev, next, now)
        }
        // 6. Changed or cancelled well ahead.
        if (prev != null && prev.isAfter(now + earlyWindow)) return Result(memory.copy(tracked = next), null)
        // 7. Stale: the phone was off at alarm time.
        if (prev != null && now.isAfter(prev + window)) return Result(memory.copy(tracked = next, original = null), null)
        // 8. No previous alarm.
        if (prev == null) return Result(memory.copy(tracked = next), null)
        return Result(memory.copy(tracked = next, original = null), null)
    }

    /**
     * Boot / app start: re-learns the current next alarm and never sends. While the tracked alarm has just rung
     * (`tracked <= now <= tracked + window`) it is kept, so a cold start by the alarm broadcast cannot lose the dismissal.
     */
    fun onRefresh(memory: AlarmMemory, now: Instant, next: Instant?): AlarmMemory {
        val original = memory.original?.takeIf { !now.isAfter(it + window.multipliedBy(2)) }
        val prev = memory.tracked
        val justRang = prev != null && !prev.isAfter(now) && !now.isAfter(prev + window)
        return memory.copy(tracked = if (justRang) prev else next, original = original)
    }

    // Every match counts as sent-for-key (sentAt slides); the signal itself goes out once per alarm.
    private fun reported(memory: AlarmMemory, key: Instant, next: Instant?, now: Instant): Result =
        Result(
            AlarmMemory(tracked = next, original = null, sentFor = key, sentAt = now),
            send = key.takeIf { memory.sentFor != key },
        )
}
