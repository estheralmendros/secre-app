package es.secre.core.net

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject

/** What the app knows about its path to the Pi (prd2 section 9). `CHECKING` shows no banner. */
enum class Conn { OK, NO_NETWORK, TAILSCALE_OFF, PI_UNREACHABLE, PI_ERROR, CHECKING }

sealed interface ConnInput {
    data class Network(val hasInternetNetwork: Boolean, val hasVpn: Boolean) : ConnInput
    data class Health(val result: HealthResult) : ConnInput

    /** An authenticated API call hit Unreachable/NoNetwork. */
    data object RequestFailed : ConnInput
    data object Foreground : ConnInput
    data object Background : ConnInput

    /** The scheduled probe time arrived. */
    data object Tick : ConnInput

    /** The user tapped "Reintentar". */
    data object Retry : ConnInput
}

/** New state plus the probing plan: probe right now, and/or the delay of the next scheduled probe (null = none). */
data class Decision(val state: Conn, val probeNow: Boolean, val nextProbeInMs: Long?)

/** Classification of `GET /api/health` (pure). */
sealed interface HealthResult {
    data object Ok : HealthResult

    /** 503 whose body is the health document: the Pi answers but `db` or `scheduler` is down. */
    data class Degraded(val db: Boolean, val scheduler: Boolean) : HealthResult

    /** Timeout, refused, TLS, 502 from `tailscale serve`, a 503 envelope, anything not the health document. */
    data class Failed(val reason: String) : HealthResult
}

private val healthJson = Json

fun classifyHealth(status: Int, body: String): HealthResult {
    val doc = try {
        healthJson.parseToJsonElement(body) as? JsonObject
    } catch (e: Exception) {
        null
    } ?: return HealthResult.Failed("HTTP $status without health document")
    fun bool(key: String): Boolean? = (doc[key] as? kotlinx.serialization.json.JsonPrimitive)?.content?.toBooleanStrictOrNull()
    val statusText = (doc["status"] as? kotlinx.serialization.json.JsonPrimitive)?.takeIf { it.isString }?.content
    return when {
        status == 200 && statusText == "ok" -> HealthResult.Ok
        status == 503 && statusText != null && bool("db") != null && bool("scheduler") != null ->
            HealthResult.Degraded(bool("db")!!, bool("scheduler")!!)
        else -> HealthResult.Failed("HTTP $status")
    }
}
