package es.secre.core.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class HealthResultTest {
    private val okBody = """{"status":"ok","version":"0.5.0","db":true,"scheduler":true,"rules":{"loaded":5,"invalid":0}}"""

    @Test fun okOn200WithStatusOk() = assertEquals(HealthResult.Ok, classifyHealth(200, okBody))

    @Test fun degradedOn503WithHealthDocument() {
        val r = classifyHealth(503, """{"status":"error","version":"0.5.0","db":false,"scheduler":true}""")
        assertEquals(HealthResult.Degraded(db = false, scheduler = true), r)
    }

    @Test fun busFull503EnvelopeIsFailed() {
        assertTrue(classifyHealth(503, """{"error":{"code":"BUS_FULL","message":"x","details":{}}}""") is HealthResult.Failed)
    }

    @Test fun nonJson502IsFailed() {
        assertTrue(classifyHealth(502, "<html>Bad Gateway</html>") is HealthResult.Failed)
        assertTrue(classifyHealth(503, "<html>") is HealthResult.Failed)
    }

    @Test fun unparsable200IsFailed() {
        assertTrue(classifyHealth(200, "garbage") is HealthResult.Failed)
        assertTrue(classifyHealth(200, "") is HealthResult.Failed)
        assertTrue(classifyHealth(200, """{"status":"error","db":false,"scheduler":false}""") is HealthResult.Failed)
        assertTrue(classifyHealth(200, "[1]") is HealthResult.Failed)
    }

    @Test fun degradedNeedsAllThreeKeys() {
        assertTrue(classifyHealth(503, """{"status":"error","db":false}""") is HealthResult.Failed)
    }
}
