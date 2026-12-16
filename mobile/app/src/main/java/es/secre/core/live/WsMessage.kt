package es.secre.core.live

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** Server topics of a `changed` message (`app/changes.py` TOPICS); each maps to the REST calls that show it. */
enum class Topic(val wire: String) {
    INBOX("inbox"), CALENDAR("calendar"), RULES("rules"), RUNS("runs"), CONTEXT("context"), LISTS("lists");

    companion object {
        fun fromWire(s: String): Topic? = entries.firstOrNull { it.wire == s }
    }
}

sealed interface WsMessage {
    data object AuthOk : WsMessage
    data object Notification : WsMessage
    data class Changed(val topics: Set<Topic>) : WsMessage

    /** `ping`, unknown types and malformed frames: ignored by the client (public contract). */
    data object Ignored : WsMessage

    companion object {
        fun parse(text: String): WsMessage {
            val obj = try {
                Json.parseToJsonElement(text) as? JsonObject
            } catch (e: Exception) {
                null
            } ?: return Ignored
            return when ((obj["type"] as? JsonPrimitive)?.takeIf { it.isString }?.content) {
                "auth_ok" -> AuthOk
                "notification" -> Notification
                "changed" -> {
                    val topics = (obj["topics"] as? JsonArray).orEmpty()
                        .mapNotNull { (it as? JsonPrimitive)?.takeIf { p -> p.isString }?.content?.let(Topic::fromWire) }
                        .toSet()
                    if (topics.isEmpty()) Ignored else Changed(topics)
                }
                else -> Ignored
            }
        }
    }
}
