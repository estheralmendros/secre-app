package es.secre.signals

import es.secre.core.api.ApiError
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Test

class PostResultTest {
    private fun outcome(e: ApiError) = PostResult.from(e).let { SignalQueuePolicy.outcome(it.httpStatus, it.errorCode, it.io) }

    @Test fun transportFailuresRetry() {
        assertEquals(SendOutcome.Retry, outcome(ApiError.NoNetwork))
        assertEquals(SendOutcome.Retry, outcome(ApiError.Unreachable))
    }

    @Test fun serverSideFailuresRetry() {
        assertEquals(SendOutcome.Retry, outcome(ApiError.Busy("x")))
        assertEquals(SendOutcome.Retry, outcome(ApiError.Server(500, null)))
        assertEquals(SendOutcome.Retry, outcome(ApiError.RateLimited(5, "RATE_LIMITED")))
        assertEquals(SendOutcome.Retry, outcome(ApiError.ForbiddenIdentity("x")))
    }

    @Test fun unauthorizedAndNotPairedPause() {
        assertEquals(SendOutcome.Pause, outcome(ApiError.Unauthorized("x")))
        assertEquals(SendOutcome.Pause, outcome(ApiError.ClientError(0, "NOT_PAIRED", "x")))
    }

    @Test fun otherClientErrorsDrop() {
        assertEquals(SendOutcome.Drop, outcome(ApiError.Validation("x", emptyMap(), "EVENT_TYPE_RESERVED", JsonObject(emptyMap()))))
        assertEquals(SendOutcome.Drop, outcome(ApiError.ClientError(400, null, "x")))
        assertEquals(SendOutcome.Drop, outcome(ApiError.NotFound("x")))
        assertEquals(SendOutcome.Drop, outcome(ApiError.Conflict("C", "x", JsonObject(emptyMap()))))
    }
}
