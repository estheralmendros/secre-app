package es.secre.core.auth

import app.cash.turbine.test
import es.secre.core.api.ApiError
import es.secre.core.api.ApiOutcome
import java.time.Instant
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class SessionGateTest {
    private val pairing = Pairing("https://x", "tok", 1, "pixel", Instant.EPOCH)
    private fun failure(e: ApiError, bearer: String? = "Bearer tok", authenticated: Boolean = true) =
        ApiOutcome.Failure(e, authenticated, "/api/v1/rules", bearer)

    @Test fun unauthorizedClearsTokenAndEmitsReason() = runTest {
        val store = FakeTokenStore(pairing)
        val gate = SessionGate(store, TestScope(UnconfinedTestDispatcher(testScheduler)))
        gate.unpairEvents.test {
            gate.onOutcome(failure(ApiError.Unauthorized("no")))
            assertEquals(UnpairReason.UNAUTHORIZED, awaitItem())
            assertEquals(listOf(UnpairReason.UNAUTHORIZED), store.clears)
            assertNull(store.paired.value)
        }
    }

    @Test fun secondUnauthorizedWhileUnpairedIsIgnored() = runTest {
        val store = FakeTokenStore(pairing)
        val gate = SessionGate(store, TestScope(UnconfinedTestDispatcher(testScheduler)))
        gate.unpairEvents.test {
            gate.onOutcome(failure(ApiError.Unauthorized("no")))
            gate.onOutcome(failure(ApiError.Unauthorized("no")))
            assertEquals(UnpairReason.UNAUTHORIZED, awaitItem())
            expectNoEvents()
        }
        assertEquals(1, store.clears.size)
    }

    @Test fun unauthorizedForReplacedTokenIsIgnored() = runTest {
        val store = FakeTokenStore(pairing)
        val gate = SessionGate(store, TestScope(UnconfinedTestDispatcher(testScheduler)))
        gate.onOutcome(failure(ApiError.Unauthorized("no"), bearer = "Bearer old"))
        assertEquals(pairing, store.paired.value)
    }

    @Test fun unauthenticatedFailuresNeverUnpair() = runTest {
        val store = FakeTokenStore(pairing)
        val gate = SessionGate(store, TestScope(UnconfinedTestDispatcher(testScheduler)))
        gate.onOutcome(failure(ApiError.Unauthorized("no"), authenticated = false))
        assertEquals(pairing, store.paired.value)
    }

    @Test fun forbiddenIdentityKeepsTokenAndExposesMessageUntilSuccess() = runTest {
        val store = FakeTokenStore(pairing)
        val gate = SessionGate(store, TestScope(UnconfinedTestDispatcher(testScheduler)))
        gate.onOutcome(failure(ApiError.ForbiddenIdentity("Sin acceso")))
        assertEquals("Sin acceso", gate.forbiddenIdentity.value)
        assertEquals(pairing, store.paired.value)
        gate.onOutcome(ApiOutcome.Success("/api/v1/rules"))
        assertNull(gate.forbiddenIdentity.value)
    }

    @Test fun explicitUnpairWithReason() = runTest {
        val store = FakeTokenStore(pairing)
        val gate = SessionGate(store, TestScope(UnconfinedTestDispatcher(testScheduler)))
        gate.unpairEvents.test {
            gate.unpair(UnpairReason.REVOKED)
            assertEquals(UnpairReason.REVOKED, awaitItem())
        }
    }
}
