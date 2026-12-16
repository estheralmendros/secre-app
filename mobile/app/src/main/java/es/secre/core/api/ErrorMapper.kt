package es.secre.core.api

import java.net.NoRouteToHostException
import java.net.UnknownHostException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

const val DEFAULT_RETRY_AFTER_S = 30
private const val UNEXPECTED = "La Pi respondió algo inesperado (HTTP %d)."
private const val UNAUTHORIZED_FALLBACK = "El teléfono ya no está autorizado."
private const val FORBIDDEN_FALLBACK = "Tu cuenta de Tailscale no tiene acceso a la Pi."
private const val NOT_FOUND_FALLBACK = "No encontrado"
private const val BUSY_FALLBACK = "El asistente está ocupado; inténtalo de nuevo."

private val lenient = Json { ignoreUnknownKeys = true }

private class Envelope(val code: String?, val message: String?, val details: JsonObject)

private fun parseEnvelope(body: String?): Envelope? {
    if (body.isNullOrBlank()) return null
    return try {
        val root = lenient.parseToJsonElement(body) as? JsonObject ?: return null
        val err = root["error"] as? JsonObject ?: return null
        Envelope(
            code = (err["code"] as? JsonPrimitive)?.contentOrNull,
            message = (err["message"] as? JsonPrimitive)?.contentOrNull,
            details = err["details"] as? JsonObject ?: JsonObject(emptyMap()),
        )
    } catch (_: Exception) {
        null
    }
}

private fun isHealthBody(body: String?): Boolean = try {
    body != null && (lenient.parseToJsonElement(body).jsonObject["status"]?.jsonPrimitive?.contentOrNull != null)
} catch (_: Exception) {
    false
}

private fun retryAfter(headers: Map<String, String>): Int {
    val raw = headers.entries.firstOrNull { it.key.equals("Retry-After", ignoreCase = true) }?.value
    val n = raw?.trim()?.toIntOrNull()
    return if (n != null && n >= 0) n else DEFAULT_RETRY_AFTER_S
}

private fun fieldMap(details: JsonObject): Map<String, String> {
    val fields = details["fields"] as? JsonObject ?: return emptyMap()
    return fields.mapNotNull { (k, v) -> (v as? JsonPrimitive)?.contentOrNull?.let { k to it } }.toMap()
}

/**
 * Pure and total: transport failures (no [status]) map to [ApiError.NoNetwork]/[ApiError.Unreachable];
 * every HTTP status maps to exactly one variant. 401/403 specials require the server envelope, so a proxy
 * page can never unpair the phone.
 */
fun mapError(status: Int?, body: String?, headers: Map<String, String>, cause: Throwable?): ApiError {
    if (status == null) {
        return when (cause) {
            is UnknownHostException, is NoRouteToHostException -> ApiError.NoNetwork
            else -> ApiError.Unreachable
        }
    }
    val env = parseEnvelope(body)
    val code = env?.code
    val unexpected = UNEXPECTED.format(status)
    val message = env?.message ?: unexpected
    return when {
        status in 500..599 -> when {
            status == 503 && (code == "BUS_FULL" || (env == null && isHealthBody(body))) ->
                ApiError.Busy(env?.message ?: BUSY_FALLBACK)
            else -> ApiError.Server(status, code)
        }
        status == 401 && code == "UNAUTHORIZED" -> ApiError.Unauthorized(env?.message ?: UNAUTHORIZED_FALLBACK)
        status == 403 && code == "FORBIDDEN_IDENTITY" -> ApiError.ForbiddenIdentity(env?.message ?: FORBIDDEN_FALLBACK)
        status == 404 && env != null -> ApiError.NotFound(env.message ?: NOT_FOUND_FALLBACK)
        status == 422 && env != null ->
            ApiError.Validation(message, fieldMap(env.details), code ?: "VALIDATION_ERROR", env.details)
        status == 409 && env != null -> ApiError.Conflict(code ?: "CONFLICT", message, env.details)
        status == 400 && code == "PAIR_CODE_INVALID" -> ApiError.Conflict(code, message, env?.details ?: JsonObject(emptyMap()))
        status == 429 -> ApiError.RateLimited(retryAfter(headers), code, env?.message)
        status in 400..499 -> ApiError.ClientError(status, code, message)
        else -> ApiError.Server(status, code)
    }
}
