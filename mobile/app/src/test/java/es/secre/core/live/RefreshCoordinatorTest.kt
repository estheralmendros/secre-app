package es.secre.core.live

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ApiOutcome
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class RefreshCoordinatorTest {
    private fun TestScope.coordinator(config: RefreshCoordinator.Config = RefreshCoordinator.Config()) =
        RefreshCoordinator(backgroundScope, { testScheduler.currentTime }, config)

    private class Counter {
        val calls = mutableListOf<String>()
        fun loader(name: String): suspend () -> Unit = { calls += name }
        fun count(name: String) = calls.count { it == name }
    }

    @Test fun visibleScreenReloadsAfterDebounce() = runTest {
        val c = coordinator(); val k = Counter()
        val reg = c.register("today", mapOf(Topic.INBOX to k.loader("inbox")))
        reg.setVisible(true)
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(499); runCurrent()
        assertEquals(0, k.count("inbox"))
        advanceTimeBy(2)
        assertEquals(1, k.count("inbox"))
    }

    @Test fun invalidationsInsideDebounceMergeIntoOne() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("today", mapOf(Topic.INBOX to k.loader("inbox"))).setVisible(true)
        repeat(5) { c.invalidate(setOf(Topic.INBOX)); advanceTimeBy(50) }
        advanceTimeBy(1_000)
        assertEquals(1, k.count("inbox"))
    }

    @Test fun onlyInvalidatedTopicsReload() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("today", mapOf(Topic.INBOX to k.loader("inbox"), Topic.CALENDAR to k.loader("calendar"), Topic.CONTEXT to k.loader("context")))
            .setVisible(true)
        c.invalidate(setOf(Topic.CALENDAR))
        advanceTimeBy(600)
        assertEquals(listOf("calendar"), k.calls)
    }

    @Test fun topicsOfOtherScreensAreIgnored() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("settings", mapOf(Topic.CONTEXT to k.loader("context"))).setVisible(true)
        c.invalidate(setOf(Topic.RULES))
        advanceTimeBy(60_000)
        assertTrue(k.calls.isEmpty())
    }

    @Test fun invisibleScreenIsStaleAndReloadsWhenShown() = runTest {
        val c = coordinator(); val k = Counter()
        val reg = c.register("inbox", mapOf(Topic.INBOX to k.loader("inbox")))
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(30_000)
        assertEquals(0, k.count("inbox"))
        assertTrue(reg.isStale(Topic.INBOX))
        reg.setVisible(true)
        runCurrent()
        assertEquals(1, k.count("inbox"))
        assertFalse(reg.isStale(Topic.INBOX))
        reg.setVisible(false); reg.setVisible(true)
        advanceTimeBy(30_000)
        assertEquals(1, k.count("inbox")) // nothing stale
    }

    @Test fun hiddenWhileWaitingCancelsTheReloadButKeepsStale() = runTest {
        val c = coordinator(); val k = Counter()
        val reg = c.register("inbox", mapOf(Topic.INBOX to k.loader("inbox")))
        reg.setVisible(true)
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(100)
        reg.setVisible(false)
        advanceTimeBy(5_000)
        assertEquals(0, k.count("inbox"))
        assertTrue(reg.isStale(Topic.INBOX))
    }

    @Test fun atMostOneReloadPerTopicEvery10sWithMergedTrailingReload() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("today", mapOf(Topic.INBOX to k.loader("inbox"))).setVisible(true)
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(600)
        assertEquals(1, k.count("inbox"))
        repeat(5) { advanceTimeBy(1_000); c.invalidate(setOf(Topic.INBOX)) }
        assertEquals(1, k.count("inbox"))
        advanceTimeBy(10_000)
        assertEquals(2, k.count("inbox")) // one trailing reload for the five invalidations
        advanceTimeBy(60_000)
        assertEquals(2, k.count("inbox"))
    }

    @Test fun burstOf50ChangedInboxInAMinuteCausesAtMost6Reloads() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("today", mapOf(Topic.INBOX to k.loader("inbox"))).setVisible(true)
        repeat(50) {
            c.invalidate(setOf(Topic.INBOX))
            advanceTimeBy(1_200)
        }
        val n = k.count("inbox")
        assertTrue("reloads=$n", n in 1..6)
    }

    @Test fun tokenBucketCapsAutomaticReloadsAtThirtyPerMinute() = runTest {
        // 40 distinct screens each reload their own topic: the shared bucket (30/min) throttles them all.
        val c = coordinator(); val k = Counter()
        repeat(40) { i -> c.register("s$i", mapOf(Topic.LISTS to k.loader("l$i"))).setVisible(true) }
        c.invalidate(setOf(Topic.LISTS))
        advanceTimeBy(1_000)
        assertEquals(30, k.calls.size)
        advanceTimeBy(25_000)
        assertEquals(40, k.calls.size) // tokens refill at 0.5/s
    }

    @Test fun refreshAllCountsAgainstTheBucket() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("a", Topic.entries.associateWith { k.loader(it.wire) }).setVisible(true)
        advanceTimeBy(10_000)
        c.refreshAll()
        advanceTimeBy(1_000)
        assertEquals(6, k.calls.size)
    }

    @Test fun refreshAllSkipsTopicsJustLoadedByTheScreen() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("a", mapOf(Topic.INBOX to k.loader("inbox"))).setVisible(true)
        advanceTimeBy(500)
        c.refreshAll() // auth_ok half a second after the screen's own first load
        advanceTimeBy(1_000)
        assertEquals(0, k.count("inbox"))
    }

    @Test fun userActionsBypassBudgetAndInterval() = runTest {
        val c = coordinator(RefreshCoordinator.Config(bucketCapacity = 1, bucketPerMinute = 1)); val k = Counter()
        val reg = c.register("a", mapOf(Topic.INBOX to k.loader("inbox")))
        reg.setVisible(true)
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(600)
        assertEquals(1, k.count("inbox"))
        reg.reloadNow(); reg.reloadNow(setOf(Topic.INBOX))
        assertEquals(3, k.count("inbox"))
    }

    @Test fun rateLimitedPausesAutomaticReloads() = runTest {
        val c = coordinator(); val k = Counter()
        c.register("a", mapOf(Topic.INBOX to k.loader("inbox"))).setVisible(true)
        c.onOutcome(ApiOutcome.Failure(ApiError.RateLimited(retryAfterS = 40), true, "/api/v1/inbox"))
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(39_000)
        assertEquals(0, k.count("inbox"))
        advanceTimeBy(1_500)
        assertEquals(1, k.count("inbox"))
    }

    @Test fun rateLimitedLoaderIsRetriedAfterRetryAfter() = runTest {
        val c = coordinator()
        var n = 0
        c.register("a", mapOf(Topic.INBOX to { if (n++ == 0) throw ApiException(ApiError.RateLimited(30)) }))
            .setVisible(true)
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(1_000)
        assertEquals(1, n)
        advanceTimeBy(29_000)
        assertEquals(1, n)
        advanceTimeBy(2_000)
        assertEquals(2, n)
    }

    @Test fun otherFailureLeavesTopicStaleWithoutRetryLoop() = runTest {
        val c = coordinator()
        var n = 0
        val reg = c.register("a", mapOf(Topic.INBOX to { n++; throw ApiException(ApiError.Unreachable) }))
        reg.setVisible(true)
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(120_000)
        assertEquals(1, n)
        assertTrue(reg.isStale(Topic.INBOX))
    }

    @Test fun closedRegistrationNoLongerReloads() = runTest {
        val c = coordinator(); val k = Counter()
        val reg = c.register("a", mapOf(Topic.INBOX to k.loader("inbox")))
        reg.setVisible(true)
        reg.close()
        c.invalidate(setOf(Topic.INBOX))
        advanceTimeBy(5_000)
        assertEquals(0, k.count("inbox"))
    }

    @Test fun tokenBucketMath() {
        val b = TokenBucket(2, 60, 0)
        assertEquals(0L, b.tryTake(0)); assertEquals(0L, b.tryTake(0))
        assertEquals(1000L, b.tryTake(0))
        assertEquals(0L, b.tryTake(1000))
    }
}
