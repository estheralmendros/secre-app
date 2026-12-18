package es.secre.signals

import java.time.Instant
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** 2026-12-09 at the given UTC time. */
fun at(h: Int, m: Int, s: Int = 0): Instant = Instant.parse("2026-12-09T%02d:%02d:%02dZ".format(h, m, s))

fun wifi(id: String, ssid: String, ts: Instant): QueuedSignal =
    QueuedSignal(id, SignalTypes.WIFI, ts, buildJsonObject { put("ssid", ssid) })

fun enter(id: String, place: String, ts: Instant): QueuedSignal =
    QueuedSignal(id, SignalTypes.GEOFENCE_ENTER, ts, buildJsonObject { put("place", place) })

fun exit(id: String, place: String, ts: Instant): QueuedSignal =
    QueuedSignal(id, SignalTypes.GEOFENCE_EXIT, ts, buildJsonObject { put("place", place) })

fun alarm(id: String, alarmAt: Instant, ts: Instant): QueuedSignal =
    QueuedSignal(id, SignalTypes.ALARM_DISMISSED, ts, buildJsonObject { put("alarm_at", alarmAt.toString()) })

@Suppress("unused") val emptyData: JsonObject = JsonObject(emptyMap())
