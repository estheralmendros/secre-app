package es.secre.ui.common

import es.secre.core.api.ApiError
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LoadErrorTest {
    @Test fun serverMessagesArePassedThrough() {
        assertEquals(LoadError.Message("Ocupado"), ApiError.Busy("Ocupado").toLoadError())
        assertEquals(LoadError.Message("x"), ApiError.ClientError(400, "C", "x").toLoadError())
        assertEquals(LoadError.Message("m"), ApiError.Conflict("C", "m", JsonObject(emptyMap())).toLoadError())
    }

    @Test fun transportAndServerErrorsMapToTypedErrors() {
        assertEquals(LoadError.NoNetwork, ApiError.NoNetwork.toLoadError())
        assertEquals(LoadError.Unreachable, ApiError.Unreachable.toLoadError())
        assertEquals(LoadError.Unexpected, ApiError.Server(500, null).toLoadError())
        assertEquals(LoadError.Unexpected, ApiError.RateLimited(5).toLoadError())
    }

    @Test fun onlyWebLinksAreOpened() {
        assertTrue(isWebUrl("https://calendar.google.com/e"))
        assertTrue(isWebUrl(" http://x"))
        assertFalse(isWebUrl("intent://x"))
        assertFalse(isWebUrl("javascript:alert(1)"))
        assertFalse(isWebUrl(""))
    }
}
