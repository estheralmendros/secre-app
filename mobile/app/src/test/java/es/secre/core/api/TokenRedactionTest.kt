package es.secre.core.api

import org.junit.Assert.assertFalse
import org.junit.Test

class TokenRedactionTest {
    @Test fun failureOutcomeDoesNotPrintTheBearer() {
        val f = ApiOutcome.Failure(ApiError.Unauthorized("no"), true, "/api/v1/inbox", bearer = "Bearer s3cret-token")
        assertFalse(f.toString().contains("s3cret"))
    }
}
