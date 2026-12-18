package es.secre.core.auth

import es.secre.core.api.ApiClient
import es.secre.core.api.ApiError
import es.secre.core.api.SecreHttp
import es.secre.core.api.SecreJson
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class PairingRepositoryTest {
    private lateinit var server: MockWebServer
    private val store = FakeTokenStore()
    private lateinit var repo: PairingRepository
    private lateinit var payload: PairingPayload
    private val now = Instant.parse("2026-12-16T08:00:00Z")

    private val healthOk = """{"status":"ok","version":"0.5.0","db":true,"scheduler":true,"rules":{"loaded":5,"invalid":0}}"""

    @Before fun setUp() {
        server = MockWebServer().apply { start() }
        val api = ApiClient({ null }, store, SecreHttp.create(store, "1"), SecreJson)
        repo = PairingRepository(api, store, store, Clock.fixed(now, ZoneOffset.UTC))
        payload = PairingPayload(server.url("/").toString().trimEnd('/'), "ABCD2345")
    }

    @After fun tearDown() { server.shutdown() }

    private fun json(body: String, code: Int = 200) =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    private fun envelope(code: String, msg: String, status: Int) =
        json("""{"error":{"code":"$code","message":"$msg","details":{}}}""", status)

    private fun failure(o: PairOutcome) = (o as PairOutcome.Failed).failure

    @Test fun healthThenPairSavesToken() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(json("""{"device":{"id":5,"name":"mi-movil","created_at":"2026-12-16T07:59:00Z"},"token":"ast_abc"}""", 201))
        val out = repo.pair(payload, null) as PairOutcome.Paired
        assertEquals(Pairing(payload.url, "ast_abc", 5, "mi-movil", now), out.pairing)
        assertEquals("ast_abc", store.tokenBlocking())
        assertEquals(payload.url, store.lastServerUrl.value)
        assertEquals("/api/health", server.takeRequest().path)
        assertEquals("/api/v1/auth/pair", server.takeRequest().path)
    }

    @Test fun aKeystoreFailureWhileSavingIsAPairFailureNotACrash() = runBlocking {
        store.failSave = java.security.GeneralSecurityException("keystore")
        server.enqueue(json(healthOk))
        server.enqueue(json("""{"device":{"id":5,"name":"x","created_at":"2026-12-16T07:59:00Z"},"token":"t"}""", 201))
        assertEquals(PairFailure.StorageFailed, failure(repo.pair(payload, null)))
        assertNull(store.paired.value)
    }

    @Test fun anIoFailureWhileSavingIsAPairFailureToo() = runBlocking {
        store.failSave = java.io.IOException("disk")
        server.enqueue(json(healthOk))
        server.enqueue(json("""{"device":{"id":5,"name":"x","created_at":"2026-12-16T07:59:00Z"},"token":"t"}""", 201))
        assertEquals(PairFailure.StorageFailed, failure(repo.pair(payload, null)))
    }

    @Test fun blankNameIsNotSent() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(json("""{"device":{"id":5,"name":"x","created_at":"2026-12-16T07:59:00Z"},"token":"t"}""", 201))
        repo.pair(payload, "   ")
        server.takeRequest()
        assertEquals("""{"code":"ABCD2345"}""", server.takeRequest().body.readUtf8())
    }

    @Test fun unreachableHealthDoesNotSpendTheCode() = runBlocking {
        server.shutdown()
        val f = failure(repo.pair(payload, null))
        assertEquals(PairFailure.Network(ApiError.Unreachable), f)
        assertNull(store.paired.value)
    }

    @Test fun unhealthyPiDoesNotSpendTheCode() = runBlocking {
        server.enqueue(json("""{"status":"error","version":"1","db":false,"scheduler":true,"rules":{"loaded":0,"invalid":0}}""", 503))
        assertEquals(PairFailure.PiUnhealthy, failure(repo.pair(payload, null)))
        assertEquals(1, server.requestCount)
    }

    @Test fun invalidCode() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(envelope("PAIR_CODE_INVALID", "Código de emparejamiento no válido o caducado.", 400))
        assertEquals(PairFailure.CodeInvalid("Código de emparejamiento no válido o caducado."), failure(repo.pair(payload, null)))
    }

    @Test fun deviceNameTaken() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(envelope("DEVICE_NAME_TAKEN", "Ya hay un dispositivo activo con ese nombre.", 409))
        assertEquals(PairFailure.NameTaken("Ya hay un dispositivo activo con ese nombre."), failure(repo.pair(payload, "pixel")))
    }

    @Test fun pairLockedUsesRetryAfter() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(envelope("PAIR_LOCKED", "Demasiados intentos.", 429).setHeader("Retry-After", "900"))
        assertEquals(PairFailure.Locked("Demasiados intentos.", 900), failure(repo.pair(payload, null)))
        assertTrue(store.paired.value == null)
    }

    @Test fun pairLockedWithoutRetryAfterDefaultsTo30() = runBlocking {
        server.enqueue(json(healthOk))
        server.enqueue(envelope("PAIR_LOCKED", "Demasiados intentos.", 429))
        assertEquals(30, (failure(repo.pair(payload, null)) as PairFailure.Locked).retryAfterS)
    }
}
