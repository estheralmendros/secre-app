package es.secre.core.api

import es.secre.core.auth.TokenStore
import java.io.IOException
import java.net.URLEncoder
import java.time.Instant
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.serialization.KSerializer
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.builtins.serializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

/** What every call reports on [ApiClient.outcomes]; the connection monitor and the unpair trigger listen. */
sealed interface ApiOutcome {
    val path: String

    data class Success(override val path: String) : ApiOutcome

    /**
     * @property authenticated the call carries the bearer (everything but health/pair).
     * @property bearer the `Authorization` header actually sent, when a response arrived; lets the consumer
     *   ignore a 401 that belongs to a token that has since been replaced.
     */
    data class Failure(
        val error: ApiError,
        val authenticated: Boolean,
        override val path: String,
        val bearer: String? = null,
    ) : ApiOutcome {
        // `bearer` is the raw Authorization header: keep it out of logs.
        override fun toString(): String = "Failure(error=$error, authenticated=$authenticated, path=$path)"
    }
}

private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()
private val YAML_MEDIA = "application/yaml; charset=utf-8".toMediaType()
private val NOT_PAIRED = ApiError.ClientError(0, "NOT_PAIRED", "Este teléfono no está emparejado.")

/**
 * REST client (prd2 section 5). [baseUrl] is read on every call so the client works before and after pairing;
 * `health`/`pair` also accept an explicit base URL (the one being paired). Every method returns the DTO or
 * throws [ApiException]; no retries here.
 */
class ApiClient(
    private val baseUrl: () -> HttpUrl?,
    private val tokens: TokenStore,
    private val http: OkHttpClient,
    private val json: Json = SecreJson,
) {
    constructor(baseUrl: HttpUrl, tokens: TokenStore, http: OkHttpClient, json: Json = SecreJson) :
        this({ baseUrl }, tokens, http, json)

    private val _outcomes = MutableSharedFlow<ApiOutcome>(extraBufferCapacity = 32, onBufferOverflow = BufferOverflow.DROP_OLDEST)
    val outcomes: SharedFlow<ApiOutcome> = _outcomes.asSharedFlow()

    private val voiceHttp: OkHttpClient by lazy {
        http.newBuilder().readTimeout(SecreHttp.VOICE_READ_TIMEOUT_S, TimeUnit.SECONDS).build()
    }

    suspend fun health(base: HttpUrl? = null): Health {
        val url = urlFor(base, HEALTH_PATH) {}
        // A failing probe answers 503 with the same JSON body: decode it so callers see which part is down.
        return execute(Request.Builder().url(url).get().build(), http, Health.serializer(), acceptBodyOn = setOf(503))
    }

    suspend fun pair(code: String, deviceName: String?, base: HttpUrl? = null): PairResult {
        val body = buildJsonObject {
            put("code", code)
            if (deviceName != null) put("device_name", deviceName)
        }
        val request = Request.Builder().url(urlFor(base, PAIR_PATH) {}).post(body.toString().toRequestBody(JSON_MEDIA)).build()
        return execute(request, http, PairResult.serializer())
    }

    suspend fun inbox(level: Level?, beforeId: Long?, limit: Int = 30): InboxPage =
        get("/api/v1/inbox", InboxPage.serializer()) {
            level?.let { addQueryParameter("level", it.wire) }
            beforeId?.let { addQueryParameter("before_id", it.toString()) }
            addQueryParameter("limit", limit.toString())
        }

    suspend fun email(id: Long): EmailDetail = get("/api/v1/inbox/$id", EmailDetail.serializer())

    suspend fun listValues(name: String): ListDto = get("/api/v1/lists/${enc(name)}", ListDto.serializer())

    suspend fun changeList(name: String, add: List<String>, remove: List<String>): ListChangeResult {
        val body = buildJsonObject {
            putJsonArray("add") { add.forEach { add(JsonPrimitive(it)) } }
            putJsonArray("remove") { remove.forEach { add(JsonPrimitive(it)) } }
        }
        return send("POST", "/api/v1/lists/${enc(name)}/values", body.toString().toRequestBody(JSON_MEDIA), ListChangeResult.serializer())
    }

    suspend fun calendarToday(): CalendarToday = get("/api/v1/calendar/today", CalendarToday.serializer())

    suspend fun calendarNext(): CalendarNext = get("/api/v1/calendar/next", CalendarNext.serializer())

    suspend fun search(q: String, kinds: Set<Kind>, offset: Int, limit: Int = 20): SearchPage =
        get("/api/v1/search", SearchPage.serializer()) {
            addQueryParameter("q", q)
            if (kinds.isNotEmpty()) addQueryParameter("kinds", Kind.entries.filter { it in kinds }.joinToString(",") { it.wire })
            addQueryParameter("offset", offset.toString())
            addQueryParameter("limit", limit.toString())
        }

    suspend fun rules(): RulesPage = get("/api/v1/rules", RulesPage.serializer())

    /**
     * Saves the rule file as UTF-8 YAML. [RulePut.created] is true for 201 (new file), false for 200 (replaced).
     * 422 `RULE_INVALID` (`details.error`, `details.line`) and `RULE_ID_MISMATCH` arrive as [ApiError.Validation].
     */
    suspend fun putRule(id: String, yaml: String): RulePut {
        var status = 0
        val envelope = send(
            "PUT", "/api/v1/rules/${enc(id)}", yaml.toRequestBody(YAML_MEDIA), RuleEnvelope.serializer(),
            onStatus = { status = it },
        )
        return RulePut(envelope.rule, created = status == 201)
    }

    suspend fun toggleRule(id: String): RuleItem =
        send("POST", "/api/v1/rules/${enc(id)}/toggle", EMPTY_BODY, RuleEnvelope.serializer()).rule

    suspend fun runs(rule: String?, status: Set<String>?, before: Long?, limit: Int): RunsPage =
        get("/api/v1/runs", RunsPage.serializer()) {
            rule?.let { addQueryParameter("rule", it) }
            if (!status.isNullOrEmpty()) addQueryParameter("status", status.joinToString(","))
            before?.let { addQueryParameter("before", it.toString()) }
            addQueryParameter("limit", limit.toString())
        }

    suspend fun voice(text: String): VoiceAnswer {
        val body = buildJsonObject { put("text", text) }
        val request = Request.Builder().url(urlFor(null, "/api/v1/voice") {}).post(body.toString().toRequestBody(JSON_MEDIA)).build()
        return execute(request, voiceHttp, VoiceAnswer.serializer())
    }

    suspend fun context(): ContextDto = get("/api/v1/context", ContextDto.serializer())

    suspend fun setMode(mode: String, until: Instant?): ContextDto {
        val body = buildJsonObject {
            put("mode", mode)
            put("until", if (until == null) JsonNull else JsonPrimitive(until.toString()))
        }
        return send("PUT", "/api/v1/context/mode", body.toString().toRequestBody(JSON_MEDIA), ContextDto.serializer())
    }

    suspend fun clearMode(): ContextDto = send("DELETE", "/api/v1/context/mode", null, ContextDto.serializer())

    suspend fun devices(): List<DeviceDto> = get("/api/v1/devices", DevicesEnvelope.serializer()).devices

    suspend fun revokeDevice(id: Long) {
        send<Unit>("DELETE", "/api/v1/devices/$id", null, null)
    }

    suspend fun postEvent(type: String, ts: Instant, data: JsonObject) {
        val body = buildJsonObject {
            put("type", type)
            put("ts", ts.toString())
            put("data", data)
        }
        send<Unit>("POST", "/api/v1/events", body.toString().toRequestBody(JSON_MEDIA), null)
    }

    /** Resolves a server-relative path (e.g. a signed file link) against the paired server. */
    fun absolute(path: String): HttpUrl {
        val base = baseUrl() ?: throw ApiException(NOT_PAIRED)
        return base.resolve(path) ?: throw IllegalArgumentException("Not a valid path: $path")
    }

    // --- plumbing ---

    private fun enc(segment: String): String = URLEncoder.encode(segment, "UTF-8").replace("+", "%20")

    private fun urlFor(base: HttpUrl?, path: String, params: HttpUrl.Builder.() -> Unit): HttpUrl {
        val root = base ?: baseUrl() ?: throw ApiException(NOT_PAIRED)
        val builder = root.newBuilder().encodedPath(path).query(null)
        builder.params()
        return builder.build()
    }

    private suspend fun <T> get(path: String, serializer: KSerializer<T>, params: HttpUrl.Builder.() -> Unit = {}): T =
        execute(Request.Builder().url(urlFor(null, path, params)).get().build(), http, serializer)

    private suspend fun <T> send(
        method: String,
        path: String,
        body: RequestBody?,
        serializer: KSerializer<T>?,
        onStatus: (Int) -> Unit = {},
    ): T {
        val request = Request.Builder().url(urlFor(null, path) {}).method(method, body).build()
        @Suppress("UNCHECKED_CAST")
        return execute(request, http, serializer, onStatus = onStatus) as T
    }

    private suspend fun <T> execute(
        request: Request,
        client: OkHttpClient,
        serializer: KSerializer<T>?,
        acceptBodyOn: Set<Int> = emptySet(),
        onStatus: (Int) -> Unit = {},
    ): T {
        val path = request.url.encodedPath
        val authenticated = !isPublicPath(path)
        val raw = try {
            call(client.newCall(request))
        } catch (e: IOException) {
            val error = mapError(null, null, emptyMap(), e)
            fail(error, authenticated, path, null, e)
        }
        val code = raw.code
        onStatus(code)
        val bearer = raw.bearer
        if (code in 200..299 || code in acceptBodyOn) {
            if (serializer == null) {
                _outcomes.tryEmit(ApiOutcome.Success(path))
                @Suppress("UNCHECKED_CAST")
                return Unit as T
            }
            return try {
                val value = json.decodeFromString(serializer, raw.body)
                _outcomes.tryEmit(ApiOutcome.Success(path))
                value
            } catch (e: Exception) {
                fail(ApiError.Server(code, "BAD_BODY"), authenticated, path, bearer, e)
            }
        }
        val error = mapError(code, raw.body, raw.headers, null)
        fail(error, authenticated, path, bearer, null)
    }

    private fun fail(error: ApiError, authenticated: Boolean, path: String, bearer: String?, cause: Throwable?): Nothing {
        _outcomes.tryEmit(ApiOutcome.Failure(error, authenticated, path, bearer))
        throw ApiException(error, cause)
    }

    private class Raw(val code: Int, val body: String, val headers: Map<String, String>, val bearer: String?)

    private suspend fun call(call: Call): Raw = suspendCancellableCoroutine { cont ->
        cont.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (cont.isActive) cont.resumeWithException(e)
            }

            override fun onResponse(call: Call, response: Response) {
                response.use { r ->
                    try {
                        val text = r.body?.string().orEmpty()
                        val headers = r.headers.names().associateWith { r.header(it).orEmpty() }
                        cont.resume(Raw(r.code, text, headers, r.request.header("Authorization")))
                    } catch (e: IOException) {
                        if (cont.isActive) cont.resumeWithException(e)
                    }
                }
            }
        })
    }

    private companion object {
        val EMPTY_BODY: RequestBody = ByteArray(0).toRequestBody(null)
    }
}
