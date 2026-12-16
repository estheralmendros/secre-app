package es.secre.core.api

import kotlinx.serialization.json.JsonObject

/** Typed failure of a REST call (prd2 section 5.1). */
sealed interface ApiError {
    /** UnknownHost / no route: the phone has no usable network path to the Pi. */
    data object NoNetwork : ApiError

    /** Connect or read timeout, connection refused, TLS failure, any other transport failure. */
    data object Unreachable : ApiError

    /** 401 UNAUTHORIZED: token unknown or revoked. */
    data class Unauthorized(val message: String) : ApiError

    /** 403 FORBIDDEN_IDENTITY: a Tailscale account problem; never clears the token. */
    data class ForbiddenIdentity(val message: String) : ApiError

    data class NotFound(val message: String) : ApiError

    /** 422; [code] is `VALIDATION_ERROR`, `RULE_INVALID`, `RULE_ID_MISMATCH`, ... */
    data class Validation(
        val message: String,
        val fields: Map<String, String>,
        val code: String = "VALIDATION_ERROR",
        val details: JsonObject = JsonObject(emptyMap()),
    ) : ApiError

    /** 409 and 400 `PAIR_CODE_INVALID`. */
    data class Conflict(val code: String, val message: String, val details: JsonObject) : ApiError

    /** 429; [code] is `RATE_LIMITED` or `PAIR_LOCKED`. */
    data class RateLimited(val retryAfterS: Int, val code: String? = null, val message: String? = null) : ApiError

    /** 503 `BUS_FULL` or a failing health probe. */
    data class Busy(val message: String) : ApiError

    /** Any other 4xx. */
    data class ClientError(val status: Int, val code: String?, val message: String) : ApiError

    /** Any other 5xx, non-JSON bodies on 5xx, undecodable 2xx bodies. */
    data class Server(val status: Int, val code: String?) : ApiError
}

/** Thrown by every [ApiClient] call; ViewModels map [error] to UI state. */
class ApiException(val error: ApiError, cause: Throwable? = null) : Exception(error.toString(), cause)
