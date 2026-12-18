package es.secre.core.live

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ApiOutcome
import kotlin.math.ceil
import kotlin.math.max
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** What `LiveUpdates` talks to. */
interface RefreshSink {
    fun invalidate(topics: Set<Topic>)

    /** On (re)connect: changes may have been missed. */
    fun refreshAll() = invalidate(Topic.entries.toSet())
}

/** Pure token bucket (refill is continuous); [tryTake] returns 0 when a token was taken, else ms until one is. */
class TokenBucket(private val capacity: Int, private val perMinute: Int, start: Long) {
    private var tokens = capacity.toDouble()
    private var last = start

    fun tryTake(now: Long): Long {
        tokens = minOf(capacity.toDouble(), tokens + (now - last) * perMinute / 60_000.0)
        last = now
        if (tokens >= 1.0) {
            tokens -= 1.0
            return 0
        }
        return ceil((1.0 - tokens) * 60_000.0 / perMinute).toLong().coerceAtLeast(1)
    }
}

/** Handle a screen keeps while it is composed (prd2 section 10). */
interface RefreshRegistration {
    /** Call with the screen's visibility (e.g. from the lifecycle/back stack). Becoming visible reloads stale topics. */
    fun setVisible(visible: Boolean)

    /** A user action (pull-to-refresh, save): runs the loaders right now, bypassing debounce, interval and budget. */
    suspend fun reloadNow(topics: Set<Topic> = emptySet())

    /** True while an invalidation of [topic] has not been reloaded yet. */
    fun isStale(topic: Topic): Boolean

    fun close()
}

/**
 * Turns server `changed` hints into per-topic reloads without exceeding the server rate budget:
 * 500 ms debounce, at most one reload per (screen, topic) per 10 s (later invalidations merge into one trailing
 * reload), a shared bucket of 30 automatic reloads per minute, a pause after a 429. Invisible screens are only
 * marked stale. Time comes from [now] (ms, monotonic); delays use the scope's dispatcher, so tests run in virtual time.
 *
 * Screens: `val reg = coordinator.register("today", mapOf(Topic.INBOX to { vm.loadInbox() }, ...))`, then
 * `reg.setVisible(true/false)` as it shows/hides and `reg.close()` when it goes away. The first load of a screen
 * is the screen's own business; registration does not trigger one.
 */
class RefreshCoordinator(
    private val scope: CoroutineScope,
    private val now: () -> Long,
    private val config: Config = Config(),
) : RefreshSink {
    data class Config(
        val debounceMs: Long = 500,
        val minIntervalMs: Long = 10_000,
        val bucketCapacity: Int = 30,
        val bucketPerMinute: Int = 30,
    )

    private class Slot(val loader: suspend () -> Unit) {
        var dirty = false
        var lastRun = Long.MIN_VALUE / 4

        /** When the topic was last loaded by anyone (the screen's first load, a user reload, a coordinator run). */
        var loadedAt = Long.MIN_VALUE / 4
        var job: Job? = null
    }

    private val lock = Any()
    private val registrations = LinkedHashSet<Registration>()
    private var pausedUntil = Long.MIN_VALUE / 4
    private val bucket = TokenBucket(config.bucketCapacity, config.bucketPerMinute, now())

    fun register(name: String, loaders: Map<Topic, suspend () -> Unit>): RefreshRegistration {
        // The screen runs its own first load around registration: a `refreshAll` right after must not repeat it.
        val reg = Registration(name, loaders.mapValues { Slot(it.value).also { s -> s.loadedAt = now() } })
        synchronized(lock) { registrations += reg }
        return reg
    }

    override fun invalidate(topics: Set<Topic>) {
        synchronized(lock) {
            for (reg in registrations) for (topic in topics) {
                val slot = reg.slots[topic] ?: continue
                slot.dirty = true
                if (reg.shown) schedule(slot, config.debounceMs)
            }
        }
    }

    /** On (re)connect: marks every topic stale except those loaded within [Config.minIntervalMs] (the first load). */
    override fun refreshAll() {
        synchronized(lock) {
            val t = now()
            for (reg in registrations) for (slot in reg.slots.values) {
                if (t - slot.loadedAt < config.minIntervalMs) continue
                slot.dirty = true
                if (reg.shown) schedule(slot, config.debounceMs)
            }
        }
    }

    /** A 429 from any call pauses automatic reloads for its `Retry-After`. */
    fun onOutcome(outcome: ApiOutcome) {
        val error = (outcome as? ApiOutcome.Failure)?.error as? ApiError.RateLimited ?: return
        pause(error.retryAfterS)
    }

    private fun pause(seconds: Int) {
        synchronized(lock) { pausedUntil = max(pausedUntil, now() + seconds * 1000L) }
    }

    private inner class Registration(val name: String, val slots: Map<Topic, Slot>) : RefreshRegistration {
        var shown = false
        var closed = false

        override fun setVisible(visible: Boolean) {
            synchronized(lock) {
                shown = visible
                if (visible) slots.values.filter { it.dirty }.forEach { schedule(it, 0) }
            }
        }

        override suspend fun reloadNow(topics: Set<Topic>) {
            val chosen = slots.filterKeys { topics.isEmpty() || it in topics }.values
            synchronized(lock) { chosen.forEach { it.dirty = false } }
            for (slot in chosen) {
                try {
                    slot.loader()
                    synchronized(lock) { slot.loadedAt = now() }
                } catch (e: ApiException) {
                    synchronized(lock) { slot.dirty = true }
                    throw e
                }
            }
        }

        override fun isStale(topic: Topic): Boolean = synchronized(lock) { slots[topic]?.dirty == true }

        override fun close() {
            synchronized(lock) {
                closed = true
                registrations -= this
            }
        }
    }

    /** Caller holds [lock]. One job per slot; invalidations while it runs or waits merge into the same job. */
    private fun schedule(slot: Slot, firstDelayMs: Long) {
        if (slot.job != null) return
        val owner = registrations.firstOrNull { reg -> reg.slots.values.any { it === slot } } ?: return
        val job = scope.launch(start = CoroutineStart.LAZY) {
            var initial = firstDelayMs
            while (true) {
                val wait = synchronized(lock) {
                    if (owner.closed || !owner.shown || !slot.dirty) {
                        slot.job = null
                        return@launch
                    }
                    val t = now()
                    var w = max(initial, max(slot.lastRun + config.minIntervalMs - t, pausedUntil - t))
                    if (w <= 0) w = bucket.tryTake(t)
                    if (w <= 0) {
                        slot.dirty = false
                        slot.lastRun = t
                    }
                    w
                }
                if (wait > 0) {
                    initial = 0
                    delay(wait)
                    continue
                }
                try {
                    slot.loader()
                    synchronized(lock) { slot.loadedAt = now() }
                } catch (e: CancellationException) {
                    synchronized(lock) { slot.job = null }
                    throw e
                } catch (e: ApiException) {
                    val rate = e.error as? ApiError.RateLimited
                    synchronized(lock) {
                        slot.dirty = true
                        if (rate != null) pausedUntil = max(pausedUntil, now() + rate.retryAfterS * 1000L)
                    }
                    // Rate limited: keep trying after the pause. Any other failure leaves the topic stale
                    // (reloads on the next invalidation or when shown again) instead of hammering a broken Pi.
                    if (rate == null) {
                        synchronized(lock) { slot.job = null }
                        return@launch
                    }
                } catch (e: Exception) {
                    synchronized(lock) {
                        slot.dirty = true
                        slot.job = null
                    }
                    return@launch
                }
            }
        }
        slot.job = job
        job.start()
    }
}
