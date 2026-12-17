package es.secre.core.auth

import es.secre.core.api.ApiClient
import es.secre.core.api.SecreHttp
import es.secre.core.api.SecreJson
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class RePairTest {
    private lateinit var server: MockWebServer
    private lateinit var store: FakeTokenStore
    private lateinit var rePair: RePair
    private lateinit var payload: PairingPayload
    private val now = Instant.parse("2026-12-17T08:00:00Z")
    private val healthOk = """{"status":"ok","version":"0.6.0","db":true,"scheduler":true,"rules":{"loaded":5,"invalid":0}}"""
    private val newDevice = """{"device":{"id":9,"name":"pixel-2","created_at":"2026-12-17T07:59:00Z"},"token":"new_tok"}"""

    @Before fun setUp() {
        server = MockWebServer().apply { start() }
        val url = server.url("/").toString().trimEnd('/')
        store = FakeTokenStore(Pairing(url, "old_tok", 7, "pixel", Instant.parse("2026-12-01T00:00:00Z")))
        val api = ApiClient({ store.paired.value?.serverUrl?.toHttpUrlOrNull() }, store, SecreHttp.create(store, "1"), SecreJson)
        rePair = RePair(PairingRepository(api, store, store, Clock.fixed(now, ZoneOffset.UTC))) { api.revokeDevice(it) }
        payload = PairingPayload(url, "ABCD2345")
    }

    @After fun tearDown() { server.shutdown() }

    private fun json(body: String, code: Int = 200) =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    private fun envelope(code: String, msg: String, status: Int) =
        json("""{"error":{"code":"$code","message":"$msg","details":{}}}""", status)

    @Test fun revokesTheOldDeviceOnlyAfterThePairingSucceeded_usingTheNewToken() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(json(newDevice, 201))
        server.enqueue(MockResponse().setResponseCode(204))
        val r = rePair.pair(payload, "pixel-2", oldDeviceId = 7)
        assertTrue(r.outcome is PairOutcome.Paired)
        assertTrue(r.oldRevoked)
        assertEquals("new_tok", store.tokenBlocking())
        assertEquals(9L, store.paired.value!!.deviceId)
        assertEquals("/api/health", server.takeRequest().path)
        assertEquals("/api/v1/auth/pair", server.takeRequest().path)
        val delete = server.takeRequest()
        assertEquals("DELETE", delete.method)
        assertEquals("/api/v1/devices/7", delete.path)
        assertEquals("Bearer new_tok", delete.getHeader("Authorization"))
    }

    @Test fun nameTakenKeepsTheOldTokenAndRevokesNothing() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(envelope("DEVICE_NAME_TAKEN", "Ya hay un dispositivo activo con ese nombre.", 409))
        val r = rePair.pair(payload, "pixel", oldDeviceId = 7)
        assertEquals(PairOutcome.Failed(PairFailure.NameTaken("Ya hay un dispositivo activo con ese nombre.")), r.outcome)
        assertEquals(false, r.oldRevoked)
        assertEquals("old_tok", store.tokenBlocking())
        assertEquals(2, server.requestCount)
    }

    @Test fun unreachablePiKeepsTheOldToken() = runBlocking {
        server.shutdown()
        val r = rePair.pair(payload, "pixel-2", oldDeviceId = 7)
        assertTrue(r.outcome is PairOutcome.Failed)
        assertEquals("old_tok", store.tokenBlocking())
    }

    @Test fun failedRevokeStillKeepsTheNewPairing() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(json(newDevice, 201))
        server.enqueue(envelope("INTERNAL_ERROR", "boom", 500))
        val r = rePair.pair(payload, "pixel-2", oldDeviceId = 7)
        assertTrue(r.outcome is PairOutcome.Paired)
        assertEquals(false, r.oldRevoked)
        assertEquals("new_tok", store.tokenBlocking())
    }
}
