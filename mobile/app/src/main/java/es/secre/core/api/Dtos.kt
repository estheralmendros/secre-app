@file:UseSerializers(InstantSerializer::class)

package es.secre.core.api

import java.time.Instant
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.UseSerializers
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.PrimitiveSerialDescriptor
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

/** Lenient JSON for every DTO: unknown keys ignored, defaults for fields an older Pi lacks (prd.md "Leniency"). */
val SecreJson: Json = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
    explicitNulls = false
    encodeDefaults = true
}

/** `2026-12-09T07:42:10Z` <-> [Instant]. */
object InstantSerializer : KSerializer<Instant> {
    override val descriptor: SerialDescriptor = PrimitiveSerialDescriptor("Instant", PrimitiveKind.STRING)
    override fun deserialize(decoder: Decoder): Instant = Instant.parse(decoder.decodeString())
    override fun serialize(encoder: Encoder, value: Instant) = encoder.encodeString(value.toString())
}


enum class Level(val wire: String) { VIP("vip"), NORMAL("normal"), NOISE("noise") }

enum class Kind(val wire: String) { DOC("doc"), EMAIL("email"), EVENT("event") }

// --- health, pairing ---

@Serializable
data class HealthRules(val loaded: Int = 0, val invalid: Int = 0)

/** `GET /api/health`; also decoded from the 503 body (`status == "error"`). */
@Serializable
data class Health(
    val status: String = "",
    val version: String = "",
    val db: Boolean = false,
    val scheduler: Boolean = false,
    val rules: HealthRules = HealthRules(),
) {
    val ok: Boolean get() = status == "ok" && db && scheduler
}

@Serializable
data class PairedDevice(val id: Long, val name: String, @SerialName("created_at") val createdAt: Instant)

@Serializable
data class PairResult(val device: PairedDevice, val token: String)

// --- inbox ---

@Serializable
data class LevelCounts(val vip: Int = 0, val normal: Int = 0, val noise: Int = 0)

@Serializable
data class EmailItem(
    val id: Long,
    val account: String = "",
    @SerialName("from_addr") val fromAddr: String = "",
    @SerialName("from_name") val fromName: String? = null,
    val subject: String = "",
    val level: String = "normal",
    val reason: String = "",
    @SerialName("received_at") val receivedAt: Instant? = null,
    val labels: List<String> = emptyList(),
    val folder: String? = null,
    @SerialName("archived_at") val archivedAt: Instant? = null,
    @SerialName("digest_at") val digestAt: Instant? = null,
    @SerialName("digested_at") val digestedAt: Instant? = null,
)

@Serializable
data class InboxPage(
    val emails: List<EmailItem> = emptyList(),
    @SerialName("next_before_id") val nextBeforeId: Long? = null,
    val counts: LevelCounts = LevelCounts(),
)

@Serializable
data class EmailFull(
    val id: Long,
    val account: String = "",
    @SerialName("from_addr") val fromAddr: String = "",
    @SerialName("from_name") val fromName: String? = null,
    val subject: String = "",
    val level: String = "normal",
    val reason: String = "",
    @SerialName("received_at") val receivedAt: Instant? = null,
    @SerialName("ingested_at") val ingestedAt: Instant? = null,
    val labels: List<String> = emptyList(),
    val folder: String? = null,
    @SerialName("archived_at") val archivedAt: Instant? = null,
    @SerialName("digest_at") val digestAt: Instant? = null,
    @SerialName("digested_at") val digestedAt: Instant? = null,
    @SerialName("duplicate_of") val duplicateOf: Long? = null,
)

@Serializable
data class ListMatch(val vip: List<String> = emptyList(), val muted: List<String> = emptyList())

@Serializable
data class EmailDetail(val email: EmailFull, val match: ListMatch = ListMatch())

// --- lists ---

@Serializable
data class ListDto(val name: String, val values: List<String> = emptyList())

@Serializable
data class ListChangeResult(
    val name: String,
    val values: List<String> = emptyList(),
    val added: List<String> = emptyList(),
    val removed: List<String> = emptyList(),
)

// --- calendar ---

@Serializable
data class SyncInfo(
    @SerialName("last_success_at") val lastSuccessAt: Instant? = null,
    @SerialName("last_error") val lastError: String? = null,
)

@Serializable
data class CalendarEvent(
    @SerialName("event_id") val eventId: String,
    @SerialName("calendar_id") val calendarId: String = "",
    val title: String = "",
    val start: Instant,
    val end: Instant,
    @SerialName("start_local") val startLocal: String = "",
    @SerialName("end_local") val endLocal: String = "",
    val location: String? = null,
    val attendees: List<String> = emptyList(),
    val organizer: String? = null,
    @SerialName("html_link") val htmlLink: String? = null,
    val transparent: Boolean = false,
    @SerialName("starts_in_minutes") val startsInMinutes: Int? = null,
)

@Serializable
data class AllDayEvent(
    @SerialName("event_id") val eventId: String,
    @SerialName("calendar_id") val calendarId: String = "",
    val title: String = "",
    @SerialName("start_date") val startDate: String? = null,
    @SerialName("end_date") val endDate: String? = null,
)

@Serializable
data class FreeSlot(
    val start: Instant,
    val end: Instant,
    @SerialName("start_local") val startLocal: String = "",
    @SerialName("end_local") val endLocal: String = "",
    val minutes: Int = 0,
)

@Serializable
data class CalendarToday(
    val date: String = "",
    val timezone: String = "Europe/Madrid",
    val events: List<CalendarEvent> = emptyList(),
    @SerialName("all_day") val allDay: List<AllDayEvent> = emptyList(),
    @SerialName("working_hours") val workingHours: List<String> = emptyList(),
    @SerialName("min_free_minutes") val minFreeMinutes: Int = 0,
    @SerialName("free_slots") val freeSlots: List<FreeSlot> = emptyList(),
    val sync: SyncInfo = SyncInfo(),
)

@Serializable
data class RelatedEmail(
    val id: Long,
    @SerialName("from_name") val fromName: String? = null,
    @SerialName("from_addr") val fromAddr: String = "",
    val subject: String = "",
    @SerialName("received_at") val receivedAt: Instant? = null,
)

@Serializable
data class CalendarNext(
    val event: CalendarEvent? = null,
    val related: List<RelatedEmail> = emptyList(),
    val sync: SyncInfo = SyncInfo(),
)

// --- search ---

@Serializable
data class SearchHit(
    val kind: String,
    val id: Long,
    val title: String = "",
    /** Server-escaped HTML with `<mark>` highlights. */
    val snippet: String = "",
    val score: Double = 0.0,
    @SerialName("modified_at") val modifiedAt: String? = null,
    /** Signed relative file path for docs (use [ApiClient.absolute]), Google link for events. */
    val url: String? = null,
    val meta: JsonObject = JsonObject(emptyMap()),
)

@Serializable
data class SearchPage(
    val q: String = "",
    val kinds: List<String> = emptyList(),
    val limit: Int = 20,
    val offset: Int = 0,
    @SerialName("has_more") val hasMore: Boolean = false,
    val hits: List<SearchHit> = emptyList(),
)

// --- rules, runs ---

@Serializable
data class LastRun(
    val id: Long,
    val ts: Instant,
    val status: String,
    @SerialName("dry_run") val dryRun: Boolean = false,
)

@Serializable
data class RuleItem(
    val id: String,
    val description: String = "",
    val enabled: Boolean = false,
    @SerialName("dry_run") val dryRun: Boolean = false,
    val priority: Int = 0,
    val stop: Boolean = false,
    val `when`: String = "",
    val file: String = "",
    @SerialName("next_run") val nextRun: Instant? = null,
    val source: String = "",
    @SerialName("last_run") val lastRun: LastRun? = null,
)

@Serializable
data class InvalidRule(
    val file: String,
    val error: String = "",
    val line: Int? = null,
    val source: String = "",
)

@Serializable
data class RulesPage(val rules: List<RuleItem> = emptyList(), val invalid: List<InvalidRule> = emptyList())

@Serializable
internal data class RuleEnvelope(val rule: RuleItem)

/** Result of `PUT /rules/{id}`: [created] = HTTP 201 (new file), false = 200 (replaced). */
data class RulePut(val rule: RuleItem, val created: Boolean)

@Serializable
data class RunItem(
    val id: Long,
    val rule: String,
    val ts: Instant,
    val status: String,
    @SerialName("dry_run") val dryRun: Boolean = false,
    val late: Boolean = false,
    @SerialName("skipped_by") val skippedBy: String? = null,
    val error: String? = null,
    val event: JsonObject = JsonObject(emptyMap()),
    val result: JsonElement? = null,
)

@Serializable
data class RunsPage(val runs: List<RunItem> = emptyList(), @SerialName("next_before") val nextBefore: Long? = null)

// --- voice ---

@Serializable
data class VoiceText(val title: String = "", val body: String = "")

@Serializable
data class VoiceAnswer(
    val matched: Boolean = false,
    val command: String? = null,
    val status: String = "",
    val answer: VoiceText = VoiceText(),
    val suggestions: List<String> = emptyList(),
    @SerialName("run_id") val runId: Long? = null,
)

// --- context ---

@Serializable
data class ContextRow(
    val value: String,
    @SerialName("set_at") val setAt: Instant? = null,
    val until: Instant? = null,
    val origin: String? = null,
    val device: ContextDevice? = null,
)

@Serializable
data class ContextDevice(val id: Long, val name: String? = null)

@Serializable
data class ContextMode(
    val value: String? = null,
    val source: String? = null,
    /** ntfy priority name: `min|low|default|high|max` (a string on the wire). */
    @SerialName("min_priority") val minPriority: String? = null,
    val override: ContextRow? = null,
    val auto: ContextRow? = null,
)

@Serializable
data class ContextKey(
    val value: String? = null,
    @SerialName("last_value") val lastValue: String? = null,
    val stale: Boolean = false,
    @SerialName("set_at") val setAt: Instant? = null,
    @SerialName("expires_at") val expiresAt: Instant? = null,
    val origin: String? = null,
    val device: ContextDevice? = null,
)

@Serializable
data class ModeDef(
    val id: String,
    @SerialName("min_priority") val minPriority: String = "min",
    val aliases: List<String> = emptyList(),
)

@Serializable
data class NetworkDef(val ssid: String, val name: String = "", val location: String? = null)

@Serializable
data class ContextConfigStatus(
    val file: String? = null,
    val present: Boolean = false,
    val error: String? = null,
    val line: Int? = null,
    @SerialName("loaded_at") val loadedAt: Instant? = null,
)

@Serializable
data class ContextDto(
    val mode: ContextMode = ContextMode(),
    val location: ContextKey = ContextKey(),
    val network: ContextKey = ContextKey(),
    val modes: List<ModeDef> = emptyList(),
    val networks: List<NetworkDef> = emptyList(),
    val places: List<String> = emptyList(),
    @SerialName("override_max_hours") val overrideMaxHours: Int = 12,
    val config: ContextConfigStatus = ContextConfigStatus(),
    /** Only on `PUT /context/mode`: the requested `until` was capped to `override_max_hours`. */
    val capped: Boolean = false,
)

// --- devices ---

@Serializable
data class DeviceDto(
    val id: Long,
    val name: String,
    @SerialName("created_at") val createdAt: Instant? = null,
    @SerialName("last_seen") val lastSeen: Instant? = null,
    @SerialName("revoked_at") val revokedAt: Instant? = null,
    val current: Boolean = false,
)

@Serializable
internal data class DevicesEnvelope(val devices: List<DeviceDto> = emptyList())
