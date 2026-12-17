package es.secre.core.live

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.auth.FakeTokenStore
import es.secre.core.auth.Pairing
import es.secre.core.auth.SessionGate
import es.secre.core.auth.UnpairReason
import java.time.Instant
import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class LiveUpdatesTest {
    private lateinit var server: MockWebServer
    private lateinit var scope: CoroutineScope
    private val store = FakeTokenStore(Pairing("https://x", "tok123", 7, "pixel", Instant.EPOCH))
    private lateinit var session: SessionGate
    private val invalidated = CopyOnWriteArrayList<Set<Topic>>()
    private val refreshAlls = CopyOnWriteArrayList<Unit>()
    private val sleeps = CopyOnWriteArrayList<Long>()
    private val requestFailed = CopyOnWriteArrayList<Unit>()
    private val active = MutableStateFlow(true)
    private var restCheck: suspend () -> Unit = {}
    private var restChecks = 0

    private val sink = object : RefreshSink {
        override fun invalidate(topics: Set<Topic>) { invalidated += topics }
        override fun refreshAll() { refreshAlls += Unit }
    }

    @Before fun setUp() {
        server = MockWebServer().apply { start() }
        scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        session = SessionGate(store, scope)
    }

    @After fun tearDown() {
        scope.cancel()
        Thread.sleep(100)
        try {
            server.shutdown()
        } catch (e: java.io.IOException) {
            // a socket still closing; irrelevant to the assertions
        }
    }

    /** [onAuth] runs on the server socket right after it received the auth message and sent `auth_ok`. */
    private fun serveWs(onAuth: (WebSocket) -> Unit = {}, authMessages: MutableList<String>? = null) {
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                authMessages?.add(text)
                webSocket.send("""{"type":"auth_ok","device_id":7}""")
                onAuth(webSocket)
            }
        }))
    }

    private fun live(sleeper: suspend (Long) -> Unit = { ms -> sleeps += ms; awaitCancellation() }) = LiveUpdates(
        scope = scope,
        http = OkHttpClient(),
        tokens = store,
        baseUrl = { server.url("/") },
        session = session,
        refresh = sink,
        confirmUnauthorized = { restChecks++; restCheck() },
        onRequestFailed = { requestFailed += Unit },
        backoff = Backoff { 0.5 },
        authTimeoutMs = 2_000,
        sleeper = sleeper,
    ).also { it.start(active) }

    private fun waitUntil(what: String, cond: () -> Boolean) = runBlocking {
        try {
            withTimeout(5_000) { while (!cond()) delay(10) }
        } catch (e: Exception) {
            throw AssertionError("timeout waiting for $what")
        }
    }

    @Test fun sendsAuthFirstThenDispatchesChangedAndNotification() {
        val auth = CopyOnWriteArrayList<String>()
        serveWs(authMessages = auth, onAuth = {
            it.send("""{"type":"ping"}""")
            it.send("""{"type":"changed","ts":"2026-12-16T07:12:06Z","topics":["inbox","runs"]}""")
            it.send("""{"type":"notification","title":"t"}""")
        })
        live()
        waitUntil("notification dispatch") { invalidated.size >= 2 }
        assertEquals("""{"type":"auth","token":"tok123"}""", auth.first())
        assertEquals(1, refreshAlls.size) // refresh all on connect, after auth_ok
        assertEquals(listOf(setOf(Topic.INBOX, Topic.RUNS), setOf(Topic.RUNS)), invalidated.toList())
        val upgrade = server.takeRequest()
        assertEquals("/ws", upgrade.path)
        assertEquals("websocket", upgrade.getHeader("Upgrade")?.lowercase())
    }

    @Test fun close4403UnpairsAsRevoked() {
        serveWs(onAuth = { it.close(4403, "revoked") })
        live()
        waitUntil("unpair") { store.clears.isNotEmpty() }
        assertEquals(listOf(UnpairReason.REVOKED), store.clears)
    }

    @Test fun close4403AfterRePairingKeepsTheNewPairingAndReconnectsWithIt() {
        val auth = CopyOnWriteArrayList<String>()
        serveWs(onAuth = {
            // The old device was revoked after a re-pairing: the socket still held the old token.
            runBlocking { store.save(Pairing("https://x", "new_tok", 9, "pixel-2", Instant.EPOCH)) }
            it.close(4403, "revoked")
        })
        serveWs(authMessages = auth)
        live()
        waitUntil("reconnect") { auth.isNotEmpty() }
        assertEquals("""{"type":"auth","token":"new_tok"}""", auth.first())
        assertTrue(store.clears.isEmpty())
    }

    @Test fun close4401ThenRest401Unpairs() {
        serveWs(onAuth = { it.close(4401, "unauthorized") })
        restCheck = { throw ApiException(ApiError.Unauthorized("no")) }
        live()
        waitUntil("unpair") { store.clears.isNotEmpty() }
        assertEquals(listOf(UnpairReason.UNAUTHORIZED), store.clears)
        assertEquals(1, restChecks)
        assertTrue(sleeps.isEmpty())
    }

    @Test fun close4401WithRestOkRetriesWithBackoffAndKeepsToken() {
        serveWs(onAuth = { it.close(4401, "auth timed out") })
        live()
        waitUntil("backoff sleep") { sleeps.isNotEmpty() }
        assertEquals(listOf(1_000L), sleeps.toList())
        assertEquals(1, restChecks)
        assertTrue(store.clears.isEmpty())
    }

    @Test fun close4401WithRestNetworkErrorRetriesWithBackoff() {
        serveWs(onAuth = { it.close(4401, "x") })
        restCheck = { throw ApiException(ApiError.Unreachable) }
        live()
        waitUntil("backoff sleep") { sleeps.isNotEmpty() }
        assertTrue(store.clears.isEmpty())
    }

    @Test fun close1013WaitsThirtySeconds() {
        serveWs(onAuth = { it.close(1013, "too many sockets") })
        live()
        waitUntil("sleep") { sleeps.isNotEmpty() }
        assertEquals(listOf(30_000L), sleeps.toList())
    }

    @Test fun close1011AndOthersUseNormalBackoff() {
        serveWs(onAuth = { it.close(1011, "send failed") })
        live()
        waitUntil("sleep") { sleeps.isNotEmpty() }
        assertEquals(listOf(1_000L), sleeps.toList())
    }

    @Test fun backoffGrowsAcrossConsecutiveFailuresAndReconnects() {
        // every upgrade gets a 404 (a handshake failure with another status than 403)
        server.dispatcher = object : okhttp3.mockwebserver.Dispatcher() {
            override fun dispatch(request: okhttp3.mockwebserver.RecordedRequest) = MockResponse().setResponseCode(404)
        }
        val sleeper: suspend (Long) -> Unit = { ms -> sleeps += ms }
        live(sleeper)
        waitUntil("5 sleeps") { sleeps.size >= 6 }
        assertEquals(listOf(1_000L, 2_000L, 5_000L, 10_000L, 30_000L, 30_000L), sleeps.take(6))
        assertTrue(requestFailed.size >= 6)
    }

    @Test fun handshake403ShowsForbiddenAndRetriesEveryFiveMinutes() {
        server.enqueue(MockResponse().setResponseCode(403))
        live()
        waitUntil("sleep") { sleeps.isNotEmpty() }
        assertEquals(listOf(300_000L), sleeps.toList())
        assertNotNull(session.forbiddenIdentity.value)
        assertTrue(store.clears.isEmpty())
        assertTrue(requestFailed.isEmpty())
    }

    @Test fun handshakeOtherStatusSignalsRequestFailedAndBacksOff() {
        server.enqueue(MockResponse().setResponseCode(502).setBody("<html>Bad Gateway</html>"))
        live()
        waitUntil("sleep") { sleeps.isNotEmpty() }
        assertEquals(listOf(1_000L), sleeps.toList())
        assertEquals(1, requestFailed.size)
        assertEquals(null, session.forbiddenIdentity.value)
    }

    @Test fun successfulConnectClearsForbiddenBanner() {
        session.markForbidden("")
        serveWs()
        live()
        waitUntil("refresh all") { refreshAlls.isNotEmpty() }
        assertEquals(null, session.forbiddenIdentity.value)
    }

    @Test fun noAuthOkWithinTimeoutFailsAndBacksOff() {
        server.enqueue(MockResponse().withWebSocketUpgrade(object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) = Unit
        }))
        live()
        waitUntil("sleep") { sleeps.isNotEmpty() }
        assertEquals(listOf(1_000L), sleeps.toList())
        assertTrue(refreshAlls.isEmpty())
    }

    @Test fun staysDisconnectedWhileInactive() {
        active.value = false
        serveWs()
        live()
        Thread.sleep(300)
        assertEquals(0, server.requestCount)
        active.value = true
        waitUntil("connect") { refreshAlls.isNotEmpty() }
    }

    @Test fun notPairedDoesNotConnect() {
        val unpaired = FakeTokenStore(null)
        val l = LiveUpdates(scope, OkHttpClient(), unpaired, { server.url("/") }, session, sink, {}, sleeper = { sleeps += it; awaitCancellation() })
        l.start(active)
        Thread.sleep(300)
        assertEquals(0, server.requestCount)
    }
}
