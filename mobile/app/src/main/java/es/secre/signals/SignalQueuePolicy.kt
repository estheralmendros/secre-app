package es.secre.signals

import es.secre.core.api.InstantSerializer
import java.time.Duration
import java.time.Instant
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive

object SignalTypes {
    const val WIFI = "context.wifi_connected"
    const val GEOFENCE_ENTER = "context.geofence_enter"
    const val GEOFENCE_EXIT = "context.geofence_exit"
    const val ALARM_DISMISSED = "context.alarm_dismissed"
}

/** Machine codes of the last background error (Ajustes maps them to Spanish text). */
object SignalErrors {
    const val RETRY = "RETRY"
    const val NO_VPN = "NO_VPN"
    const val UNAUTHORIZED = "UNAUTHORIZED"
    const val WIFI_SSID_UNREADABLE = "WIFI_SSID_UNREADABLE"
    const val GEOFENCE_NOT_AVAILABLE = "GEOFENCE_NOT_AVAILABLE"
}

@Serializable
data class QueuedSignal(
    val id: String,
    val type: String,
    @Serializable(with = InstantSerializer::class) val ts: Instant,
    val data: JsonObject,
    val attempts: Int = 0,
)

/** `LastSent.key`: the ssid for Wi-Fi, the place for geofences, null otherwise. */
val QueuedSignal.key: String?
    get() = when (type) {
        SignalTypes.WIFI -> data["ssid"]?.jsonPrimitive?.content
        SignalTypes.GEOFENCE_ENTER, SignalTypes.GEOFENCE_EXIT -> data["place"]?.jsonPrimitive?.content
        else -> null
    }

sealed interface SendOutcome {
    data object Sent : SendOutcome
    data object Retry : SendOutcome
    data object Drop : SendOutcome
    data object Pause : SendOutcome
}

/** prd5 section 5, pure. */
object SignalQueuePolicy {
    const val CAP = 50
    val TTL: Duration = Duration.ofHours(12)
    val WIFI_DEDUPE: Duration = Duration.ofMinutes(10)

    fun enqueue(queue: List<QueuedSignal>, s: QueuedSignal, last: LastSentSignal?, now: Instant): List<QueuedSignal> {
        val base = prune(queue, now)
        val next = if (s.type == SignalTypes.WIFI) {
            val ssid = s.key
            if (base.any { it.type == SignalTypes.WIFI && it.key == ssid }) return base
            if (last != null && last.type == SignalTypes.WIFI && last.key == ssid && now < last.at + WIFI_DEDUPE) return base
            base.filter { it.type != SignalTypes.WIFI } + s
        } else {
            base + s
        }
        return next.sortedBy { it.ts }.takeLast(CAP) // sortedBy is stable
    }

    fun prune(queue: List<QueuedSignal>, now: Instant): List<QueuedSignal> =
        queue.filter { !it.ts.isBefore(now - TTL) }

    fun outcome(httpStatus: Int?, errorCode: String?, io: Boolean): SendOutcome = when {
        io -> SendOutcome.Retry
        httpStatus == null -> SendOutcome.Retry
        httpStatus in 200..299 -> SendOutcome.Sent
        httpStatus == 401 -> SendOutcome.Pause
        httpStatus >= 500 || httpStatus == 429 -> SendOutcome.Retry
        httpStatus == 403 && errorCode == "FORBIDDEN_IDENTITY" -> SendOutcome.Retry
        else -> SendOutcome.Drop
    }
}
