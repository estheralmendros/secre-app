package es.secre.core.api

import java.io.IOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.SocketTimeoutException
import java.net.UnknownHostException
import javax.net.ssl.SSLHandshakeException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ErrorMapperTest {
    private fun envelope(code: String, message: String, details: String = "{}") =
        """{"error":{"code":"$code","message":"$message","details":$details}}"""

    private fun map(status: Int, body: String?, headers: Map<String, String> = emptyMap()) =
        mapError(status, body, headers, null)

    @Test fun unknownHostIsNoNetwork() {
        assertEquals(ApiError.NoNetwork, mapError(null, null, emptyMap(), UnknownHostException("pi")))
        assertEquals(ApiError.NoNetwork, mapError(null, null, emptyMap(), NoRouteToHostException()))
    }

    @Test fun otherTransportFailuresAreUnreachable() {
        listOf(SocketTimeoutException(), ConnectException(), SSLHandshakeException("x"), IOException("boom")).forEach {
            assertEquals(ApiError.Unreachable, mapError(null, null, emptyMap(), it))
        }
        assertEquals(ApiError.Unreachable, mapError(null, null, emptyMap(), null))
    }

    @Test fun unauthorized() {
        assertEquals(
            ApiError.Unauthorized("Token no válido"),
            map(401, envelope("UNAUTHORIZED", "Token no válido")),
        )
    }

    @Test fun forbiddenIdentity() {
        val e = map(403, envelope("FORBIDDEN_IDENTITY", "Acceso no permitido para esta identidad de Tailscale."))
        assertEquals(ApiError.ForbiddenIdentity("Acceso no permitido para esta identidad de Tailscale."), e)
    }

    @Test fun nonJsonUnauthorizedNeverUnpairs() {
        val e = map(401, "<html>proxy</html>")
        assertTrue(e is ApiError.ClientError)
    }

    @Test fun notFound() {
        assertEquals(ApiError.NotFound("Correo no encontrado"), map(404, envelope("NOT_FOUND", "Correo no encontrado")))
    }

    @Test fun validationCarriesFields() {
        val e = map(422, envelope("VALIDATION_ERROR", "Datos no válidos", """{"fields":{"add.0":"expresión regular no válida"}}"""))
        e as ApiError.Validation
        assertEquals("VALIDATION_ERROR", e.code)
        assertEquals(mapOf("add.0" to "expresión regular no válida"), e.fields)
    }

    @Test fun ruleInvalidKeepsCodeAndDetails() {
        val e = map(422, envelope("RULE_INVALID", "La regla no es válida.", """{"error":"x","line":3}"""))
        e as ApiError.Validation
        assertEquals("RULE_INVALID", e.code)
        assertEquals("x", (e.details["error"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("RULE_ID_MISMATCH", (map(422, envelope("RULE_ID_MISMATCH", "m")) as ApiError.Validation).code)
    }

    @Test fun conflictCodes() {
        listOf("DEVICE_NAME_TAKEN", "CALENDAR_DISABLED", "SEARCH_DISABLED", "RULE_INVALID_FILE").forEach {
            val e = map(409, envelope(it, "msg"))
            assertEquals(it, (e as ApiError.Conflict).code)
            assertEquals("msg", e.message)
        }
    }

    @Test fun pairCodeInvalidIsConflict() {
        val e = map(400, envelope("PAIR_CODE_INVALID", "Código de emparejamiento no válido o caducado."))
        assertEquals("PAIR_CODE_INVALID", (e as ApiError.Conflict).code)
    }

    @Test fun other400IsClientError() {
        assertEquals(ApiError.ClientError(400, "BAD_REQUEST", "Petición no válida"), map(400, envelope("BAD_REQUEST", "Petición no válida")))
    }

    @Test fun rateLimitedUsesRetryAfter() {
        val e = map(429, envelope("PAIR_LOCKED", "Demasiados intentos."), mapOf("retry-after" to "900"))
        assertEquals(ApiError.RateLimited(900, "PAIR_LOCKED", "Demasiados intentos."), e)
    }

    @Test fun missingOrBadRetryAfterIsThirty() {
        assertEquals(30, (map(429, envelope("RATE_LIMITED", "m")) as ApiError.RateLimited).retryAfterS)
        assertEquals(30, (map(429, null, mapOf("Retry-After" to "soon")) as ApiError.RateLimited).retryAfterS)
        assertEquals(30, (map(429, null, mapOf("Retry-After" to "-4")) as ApiError.RateLimited).retryAfterS)
    }

    @Test fun busyOnBusFullAndHealth503() {
        assertEquals(ApiError.Busy("ocupado"), map(503, envelope("BUS_FULL", "ocupado")))
        assertTrue(map(503, """{"status":"error","version":"1","db":false,"scheduler":true}""") is ApiError.Busy)
    }

    @Test fun other503IsServer() {
        assertEquals(ApiError.Server(503, null), map(503, "<html>Bad gateway</html>"))
    }

    @Test fun serverErrors() {
        assertEquals(ApiError.Server(500, "INTERNAL_ERROR"), map(500, envelope("INTERNAL_ERROR", "x")))
        assertEquals(ApiError.Server(502, null), map(502, "<html>"))
        assertEquals(ApiError.Server(500, null), map(500, null))
    }

    @Test fun bodyTooLargeKeepsCodeAndMessage() {
        assertEquals(
            ApiError.ClientError(413, "BODY_TOO_LARGE", "La petición supera el tamaño máximo permitido"),
            map(413, envelope("BODY_TOO_LARGE", "La petición supera el tamaño máximo permitido")),
        )
    }

    @Test fun nonJson4xxGivesUnexpectedMessage() {
        assertEquals(
            ApiError.ClientError(405, null, "La Pi respondió algo inesperado (HTTP 405)."),
            map(405, "Method Not Allowed"),
        )
    }

    @Test fun mappingIsTotalOver400To599() {
        for (status in 400..599) {
            for (body in listOf(null, "", "not json", "{}", envelope("X", "m"), envelope("UNAUTHORIZED", "m"))) {
                val e = map(status, body)
                if (status >= 500) assertTrue("$status", e is ApiError.Server || e is ApiError.Busy)
                else assertTrue("$status", e !is ApiError.Server && e !is ApiError.NoNetwork && e !is ApiError.Unreachable && e !is ApiError.Busy)
            }
        }
    }
}
