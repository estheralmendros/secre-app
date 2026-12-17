package es.secre.core.api

import es.secre.core.auth.FakeTokenStore
import es.secre.core.auth.Pairing
import java.time.Instant
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test

class ApiClientTest {
    private lateinit var server: MockWebServer
    private val tokens = FakeTokenStore(Pairing("https://x", "tok123", 1, "pixel", Instant.EPOCH))
    private lateinit var api: ApiClient

    @Before fun setUp() {
        server = MockWebServer().apply { start() }
        api = ApiClient({ server.url("/") }, tokens, SecreHttp.create(tokens, "9.9.9"), SecreJson)
    }

    @After fun tearDown() { server.shutdown() }

    private fun json(body: String, code: Int = 200) =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    private fun apiError(block: suspend () -> Unit): ApiError = runBlocking {
        try {
            block()
            fail("expected ApiException")
            error("unreachable")
        } catch (e: ApiException) {
            e.error
        }
    }

    // --- headers ---

    @Test fun bearerAndUserAgentOnAuthenticatedCalls() = runBlocking {
        server.enqueue(json("""{"name":"vip","values":["a@b.es"]}"""))
        api.listValues("vip")
        val r = server.takeRequest()
        assertEquals("Bearer tok123", r.getHeader("Authorization"))
        assertEquals("Secre/9.9.9", r.getHeader("User-Agent"))
        assertNull(r.getHeader("Tailscale-User-Login"))
    }

    @Test fun healthAndPairCarryNoBearer() = runBlocking {
        server.enqueue(json("""{"status":"ok","version":"0.5.0","db":true,"scheduler":true,"rules":{"loaded":5,"invalid":0}}"""))
        server.enqueue(json("""{"device":{"id":3,"name":"pixel","created_at":"2026-12-16T08:00:00Z"},"token":"ast_x"}""", 201))
        val h = api.health()
        assertTrue(h.ok)
        assertEquals(5, h.rules.loaded)
        val p = api.pair("ABCD2345", null)
        assertEquals("ast_x", p.token)
        assertEquals(Instant.parse("2026-12-16T08:00:00Z"), p.device.createdAt)
        val health = server.takeRequest()
        val pair = server.takeRequest()
        assertEquals("/api/health", health.path)
        assertNull(health.getHeader("Authorization"))
        assertEquals("Secre/9.9.9", health.getHeader("User-Agent"))
        assertEquals("/api/v1/auth/pair", pair.path)
        assertNull(pair.getHeader("Authorization"))
        assertEquals("""{"code":"ABCD2345"}""", pair.body.readUtf8())
    }

    @Test fun pairSendsDeviceNameWhenGiven() = runBlocking {
        server.enqueue(json("""{"device":{"id":3,"name":"pixel-8","created_at":"2026-12-16T08:00:00Z"},"token":"t"}""", 201))
        api.pair("ABCD2345", "pixel-8")
        assertEquals("""{"code":"ABCD2345","device_name":"pixel-8"}""", server.takeRequest().body.readUtf8())
    }

    @Test fun explicitBaseUrlForHealthBeforePairing() = runBlocking {
        val unpaired = ApiClient({ null }, FakeTokenStore(), SecreHttp.create(FakeTokenStore(), "1"), SecreJson)
        server.enqueue(json("""{"status":"ok","version":"1","db":true,"scheduler":true,"rules":{"loaded":0,"invalid":0}}"""))
        assertTrue(unpaired.health(server.url("/")).ok)
        val e = apiError { unpaired.rules() }
        assertTrue(e is ApiError.ClientError && e.code == "NOT_PAIRED")
    }

    @Test fun health503DecodesBodyInsteadOfThrowing() = runBlocking {
        server.enqueue(json("""{"status":"error","version":"0.5.0","db":false,"scheduler":true,"rules":{"loaded":1,"invalid":0}}""", 503))
        val h = api.health()
        assertEquals("error", h.status)
        assertTrue(!h.ok && !h.db)
    }

    // --- DTO decoding with shapes of the real server ---

    @Test fun inboxDecodesCountsAndPaging() = runBlocking {
        server.enqueue(json("""{"emails":[{"id":812,"account":"personal","from_addr":"ana@ruiz.es","from_name":"Ana Ruiz",
            "subject":"Urgente: cifras","level":"vip","reason":"vip","received_at":"2026-12-16T07:12:00Z","labels":["trabajo"],
            "folder":null,"archived_at":null,"digest_at":null,"digested_at":null,"extra_new_field":1}],
            "next_before_id":811,"counts":{"vip":3,"normal":12,"noise":28}}"""))
        val page = api.inbox(Level.VIP, 900, 30)
        assertEquals(811L, page.nextBeforeId)
        assertEquals(28, page.counts.noise)
        assertEquals("Ana Ruiz", page.emails.single().fromName)
        assertEquals(listOf("trabajo"), page.emails.single().labels)
        assertEquals("/api/v1/inbox?level=vip&before_id=900&limit=30", server.takeRequest().path)
    }

    @Test fun inboxFromOlderPiWithoutCounts() = runBlocking {
        server.enqueue(json("""{"emails":[],"next_before_id":null}"""))
        val page = api.inbox(null, null)
        assertEquals(LevelCounts(), page.counts)
        assertEquals("/api/v1/inbox?limit=30", server.takeRequest().path)
    }

    @Test fun emailDetail() = runBlocking {
        server.enqueue(json("""{"email":{"id":812,"account":"personal","from_addr":"ana@ruiz.es","from_name":"Ana Ruiz",
            "subject":"s","level":"vip","reason":"vip","received_at":"2026-12-16T07:12:00Z","ingested_at":"2026-12-16T07:12:04Z",
            "labels":["trabajo"],"folder":null,"archived_at":null,"digest_at":null,"digested_at":null,"duplicate_of":null},
            "match":{"vip":["ana@ruiz.es"],"muted":[]}}"""))
        val d = api.email(812)
        assertEquals(listOf("ana@ruiz.es"), d.match.vip)
        assertEquals(Instant.parse("2026-12-16T07:12:04Z"), d.email.ingestedAt)
        assertEquals("/api/v1/inbox/812", server.takeRequest().path)
    }

    @Test fun listChange() = runBlocking {
        server.enqueue(json("""{"name":"muted","values":["ana@ruiz.es","spam.com"],"added":["ana@ruiz.es"],"removed":["ruiz.es"]}"""))
        val r = api.changeList("muted", listOf("ana@ruiz.es"), listOf("ruiz.es"))
        assertEquals(listOf("ruiz.es"), r.removed)
        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/api/v1/lists/muted/values", req.path)
        assertEquals("""{"add":["ana@ruiz.es"],"remove":["ruiz.es"]}""", req.body.readUtf8())
    }

    @Test fun calendarTodayAndNext() = runBlocking {
        server.enqueue(json("""{"date":"2026-12-16","timezone":"Europe/Madrid","events":[{"event_id":"abc","calendar_id":"primary",
            "title":"Revisión","start":"2026-12-16T09:30:00Z","end":"2026-12-16T10:30:00Z","start_local":"10:30","end_local":"11:30",
            "location":"Sala 2","attendees":["ana@ruiz.es"],"organizer":"marta@x.es","html_link":"https://calendar.google.com/x","transparent":false}],
            "all_day":[{"event_id":"d","calendar_id":"primary","title":"Festivo","start_date":"2026-12-16","end_date":"2026-12-17"}],
            "working_hours":["09:00-14:00","16:00-19:00"],"min_free_minutes":30,
            "free_slots":[{"start":"2026-12-16T10:30:00Z","end":"2026-12-16T11:30:00Z","start_local":"11:30","end_local":"12:30","minutes":60}],
            "sync":{"last_success_at":"2026-12-16T09:00:00Z","last_error":null}}"""))
        server.enqueue(json("""{"event":{"event_id":"abc","calendar_id":"primary","title":"Revisión","start":"2026-12-16T09:30:00Z",
            "end":"2026-12-16T10:30:00Z","start_local":"10:30","end_local":"11:30","location":"Sala 2","attendees":[],"organizer":null,
            "html_link":null,"starts_in_minutes":25},"related":[{"id":812,"from_name":"Ana","from_addr":"ana@ruiz.es","subject":"Cifras",
            "received_at":"2026-12-15T17:02:00Z"}],"sync":{"last_success_at":null,"last_error":"boom"}}"""))
        val today = api.calendarToday()
        assertEquals(60, today.freeSlots.single().minutes)
        assertEquals(listOf("09:00-14:00", "16:00-19:00"), today.workingHours)
        assertEquals("Festivo", today.allDay.single().title)
        val next = api.calendarNext()
        assertEquals(25, next.event?.startsInMinutes)
        assertEquals(812L, next.related.single().id)
        assertEquals("boom", next.sync.lastError)
    }

    @Test fun calendarNextWithoutEvent() = runBlocking {
        server.enqueue(json("""{"event":null,"related":[],"sync":{"last_success_at":null,"last_error":null}}"""))
        assertNull(api.calendarNext().event)
    }

    @Test fun searchQueryAndHits() = runBlocking {
        server.enqueue(json("""{"q":"cifras año","kinds":["doc","email"],"limit":20,"offset":0,"has_more":true,"hits":[
            {"kind":"doc","id":4,"title":"informe.pdf","snippet":"las <mark>cifras</mark>","score":-3.2,"modified_at":"2026-12-01T10:00:00Z",
             "url":"/api/v1/search/files/4?d=1&exp=1&sig=abc","meta":{"root":"docs","path":"a/informe.pdf"}},
            {"kind":"event","id":9,"title":"Reunión","snippet":"","score":1.0,"modified_at":null,"url":null,"meta":{}}]}"""))
        val page = api.search("cifras año", setOf(Kind.EMAIL, Kind.DOC), 0)
        assertTrue(page.hasMore)
        assertEquals(2, page.hits.size)
        assertEquals("/api/v1/search/files/4?d=1&exp=1&sig=abc", page.hits[0].url)
        val req = server.takeRequest()
        assertEquals("/api/v1/search?q=cifras%20a%C3%B1o&kinds=doc%2Cemail&offset=0&limit=20", req.path)
    }

    @Test fun absoluteResolvesSignedLinkAgainstServer() {
        val u = api.absolute("/api/v1/search/files/4?d=1&exp=1&sig=abc")
        assertEquals(server.url("/api/v1/search/files/4?d=1&exp=1&sig=abc"), u)
    }

    @Test fun rulesPutToggle() = runBlocking {
        val rule = """{"id":"correo-vip","description":"d","enabled":true,"dry_run":false,"priority":10,"stop":false,"when":"email.received",
            "file":"correo-vip.yml","next_run":null,"source":"id: correo-vip","last_run":{"id":4411,"ts":"2026-12-16T07:12:05Z","status":"ok","dry_run":false}}"""
        server.enqueue(json("""{"rules":[$rule],"invalid":[{"file":"mala.yml","error":"x","line":2,"source":"y"}]}"""))
        server.enqueue(json("""{"rule":$rule}""", 201))
        server.enqueue(json("""{"rule":$rule}"""))
        server.enqueue(json("""{"rule":$rule}"""))
        val page = api.rules()
        assertEquals(4411L, page.rules.single().lastRun?.id)
        assertEquals("email.received", page.rules.single().`when`)
        assertEquals("mala.yml", page.invalid.single().file)
        val put = api.putRule("correo-vip", "id: correo-vip\n")
        assertEquals("correo-vip", put.rule.id)
        assertTrue(put.created)
        assertTrue(!api.putRule("correo-vip", "id: correo-vip\n").created)
        api.toggleRule("correo-vip")
        server.takeRequest()
        val putReq = server.takeRequest()
        assertEquals("PUT", putReq.method)
        assertEquals("application/yaml; charset=utf-8", putReq.getHeader("Content-Type"))
        assertEquals("id: correo-vip\n", putReq.body.readUtf8())
        server.takeRequest()
        val toggle = server.takeRequest()
        assertEquals("POST", toggle.method)
        assertEquals("/api/v1/rules/correo-vip/toggle", toggle.path)
    }

    @Test fun putRuleSendsUtf8AndReportsInvalidDetails() = runBlocking {
        server.enqueue(json("""{"rule":{"id":"café"}}""", 201))
        api.putRule("cafe", "description: «café»\n")
        val req = server.takeRequest()
        assertEquals("application/yaml; charset=utf-8", req.getHeader("Content-Type"))
        assertEquals("description: «café»\n", req.body.readUtf8())

        server.enqueue(json("""{"error":{"code":"RULE_INVALID","message":"La regla no es válida.","details":{"error":"bad key","line":4}}}""", 422))
        val invalid = apiError { api.putRule("x", "a: b") } as ApiError.Validation
        assertEquals("RULE_INVALID", invalid.code)
        assertEquals("4", invalid.details["line"].toString())
        assertEquals("\"bad key\"", invalid.details["error"].toString())

        server.enqueue(json("""{"error":{"code":"RULE_ID_MISMATCH","message":"El id no coincide.","details":{"error":"id 'a' must equal 'x'","line":null}}}""", 422))
        assertEquals("RULE_ID_MISMATCH", (apiError { api.putRule("x", "id: a") } as ApiError.Validation).code)
    }

    @Test fun runs() = runBlocking {
        server.enqueue(json("""{"runs":[{"id":10,"rule":"correo-vip","ts":"2026-12-16T07:12:05Z","status":"ok","dry_run":false,"late":false,
            "skipped_by":null,"error":null,"event":{"type":"email.received","data":{"id":1}},"result":{"actions":[{"notify":"ok"}]}}],"next_before":9}"""))
        val page = api.runs("correo-vip", setOf("ok", "error"), 20, 50)
        assertEquals(9L, page.nextBefore)
        assertEquals("email.received", (page.runs.single().event["type"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals("/api/v1/runs?rule=correo-vip&status=ok%2Cerror&before=20&limit=50", server.takeRequest().path)
    }

    @Test fun voiceUsesLongerReadTimeout() = runBlocking {
        server.enqueue(json("""{"matched":true,"command":"calendar.next","status":"ok","answer":{"title":"Próxima","body":"A las 10:30"},"suggestions":[],"run_id":77}"""))
        val v = api.voice("próxima reunión")
        assertEquals(77L, v.runId)
        assertEquals("A las 10:30", v.answer.body)
        assertEquals("""{"text":"próxima reunión"}""", server.takeRequest().body.readUtf8())
    }

    @Test fun contextAndMode() = runBlocking {
        val ctx = """{"mode":{"value":"trabajo","source":"manual","min_priority":"default","override":{"value":"trabajo","set_at":"2026-12-16T07:00:00Z","until":"2026-12-16T12:00:00Z","origin":"api","device":{"id":1,"name":"pixel"}},"auto":null},
            "location":{"value":"casa","last_value":"casa","stale":false,"set_at":"2026-12-16T06:00:00Z","expires_at":null,"origin":"wifi","device":null},
            "network":{"value":null,"last_value":null,"stale":false,"set_at":null,"expires_at":null,"origin":null,"device":null},
            "modes":[{"id":"trabajo","min_priority":"high","aliases":["curro"]}],
            "networks":[{"ssid":"MiCasa_5G","name":"casa","location":"casa"}],"places":["casa","oficina"],"override_max_hours":12,
            "config":{"file":"context.yml","present":true,"error":null,"line":null,"loaded_at":"2026-12-16T05:00:00Z"}}"""
        server.enqueue(json(ctx))
        server.enqueue(json(ctx.dropLast(1) + ""","capped":true}"""))
        server.enqueue(json(ctx))
        val c = api.context()
        assertEquals(listOf("casa", "oficina"), c.places)
        assertEquals("MiCasa_5G", c.networks.single().ssid)
        assertEquals(12, c.overrideMaxHours)
        assertEquals("high", c.modes.single().minPriority)
        assertEquals("default", c.mode.minPriority)
        assertEquals("pixel", c.mode.override?.device?.name)
        assertTrue(!c.capped)
        val until = Instant.parse("2026-12-16T12:00:00Z")
        assertTrue(api.setMode("trabajo", until).capped)
        api.clearMode()
        server.takeRequest()
        val put = server.takeRequest()
        assertEquals("PUT", put.method)
        assertEquals("""{"mode":"trabajo","until":"2026-12-16T12:00:00Z"}""", put.body.readUtf8())
        assertEquals("DELETE", server.takeRequest().method)
    }

    @Test fun devicesRevokeAndPostEvent() = runBlocking {
        server.enqueue(json("""{"devices":[{"id":2,"name":"pixel","created_at":"2026-12-01T00:00:00Z","last_seen":"2026-12-16T07:00:00Z","revoked_at":null,"current":true}]}"""))
        server.enqueue(MockResponse().setResponseCode(204))
        server.enqueue(json("""{"event":{"type":"context.wifi_connected"}}""", 202))
        assertTrue(api.devices().single().current)
        api.revokeDevice(2)
        api.postEvent("context.wifi_connected", Instant.parse("2026-12-16T07:00:00Z"), buildJsonObject { put("ssid", "MiCasa_5G") })
        server.takeRequest()
        val del = server.takeRequest()
        assertEquals("DELETE", del.method)
        assertEquals("/api/v1/devices/2", del.path)
        val ev = server.takeRequest()
        assertEquals("""{"type":"context.wifi_connected","ts":"2026-12-16T07:00:00Z","data":{"ssid":"MiCasa_5G"}}""", ev.body.readUtf8())
    }

    // --- errors ---

    @Test fun envelopeErrorsBecomeApiException() {
        server.enqueue(json("""{"error":{"code":"NOT_FOUND","message":"Correo no encontrado","details":{}}}""", 404))
        assertEquals(ApiError.NotFound("Correo no encontrado"), apiError { api.email(1) })
    }

    @Test fun nonJsonBodyOn502IsServer() {
        server.enqueue(MockResponse().setResponseCode(502).setBody("<html>bad gateway</html>"))
        assertEquals(ApiError.Server(502, null), apiError { api.rules() })
    }

    @Test fun undecodableSuccessBodyIsServerBadBody() {
        server.enqueue(json("""{"emails": "no"}"""))
        assertEquals(ApiError.Server(200, "BAD_BODY"), apiError { api.inbox(null, null) })
    }

    @Test fun unauthorizedOutcomeCarriesTheBearerUsed() = runBlocking {
        val seen = mutableListOf<ApiOutcome>()
        val job = kotlinx.coroutines.GlobalScope.launch(kotlinx.coroutines.Dispatchers.Unconfined) { api.outcomes.collect { seen += it } }
        server.enqueue(json("""{"error":{"code":"UNAUTHORIZED","message":"Token no válido","details":{}}}""", 401))
        server.enqueue(json("""{"error":{"code":"FORBIDDEN_IDENTITY","message":"No","details":{}}}""", 403))
        apiError { api.rules() }
        apiError { api.rules() }
        job.cancel()
        val f = seen.filterIsInstance<ApiOutcome.Failure>()
        assertTrue(f[0].error is ApiError.Unauthorized)
        assertTrue(f[0].authenticated)
        assertEquals("Bearer tok123", f[0].bearer)
        assertTrue(f[1].error is ApiError.ForbiddenIdentity)
    }

    @Test fun pairCallIsNotAuthenticatedInOutcome() = runBlocking {
        val seen = mutableListOf<ApiOutcome>()
        val job = kotlinx.coroutines.GlobalScope.launch(kotlinx.coroutines.Dispatchers.Unconfined) { api.outcomes.collect { seen += it } }
        server.enqueue(json("""{"error":{"code":"PAIR_CODE_INVALID","message":"no","details":{}}}""", 400))
        val e = apiError { api.pair("ABCD2345", null) }
        job.cancel()
        assertTrue(e is ApiError.Conflict)
        assertTrue(!(seen.single() as ApiOutcome.Failure).authenticated)
    }

    @Test fun connectionRefusedIsUnreachable() {
        val url = server.url("/")
        server.shutdown()
        val a = ApiClient({ url }, tokens, SecreHttp.create(tokens, "1"), SecreJson)
        assertEquals(ApiError.Unreachable, apiError { a.rules() })
    }

    @Test fun readTimeoutIsUnreachable() {
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE))
        val fast = SecreHttp.create(tokens, "1").newBuilder().readTimeout(300, TimeUnit.MILLISECONDS).build()
        val a = ApiClient({ server.url("/") }, tokens, fast, SecreJson)
        assertEquals(ApiError.Unreachable, apiError { a.rules() })
    }

    @Test fun clientPolicy() {
        val c: OkHttpClient = SecreHttp.create(tokens, "1")
        assertEquals(5_000, c.connectTimeoutMillis)
        assertEquals(10_000, c.readTimeoutMillis)
        assertEquals(25_000, c.callTimeoutMillis)
        assertTrue(!c.retryOnConnectionFailure)
    }
}
