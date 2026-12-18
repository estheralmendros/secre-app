package es.secre.ui.pairing

import es.secre.core.api.ApiClient
import es.secre.core.api.SecreHttp
import es.secre.core.api.SecreJson
import es.secre.core.auth.FakeTokenStore
import es.secre.core.auth.Pairing
import es.secre.core.auth.PairingRepository
import es.secre.core.auth.RePair
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class PairingViewModelTest {
    private class MutableClock(var now: Instant) : Clock() {
        override fun getZone(): ZoneId = ZoneOffset.UTC
        override fun withZone(zone: ZoneId?): Clock = this
        override fun instant(): Instant = now
    }

    private lateinit var server: MockWebServer
    private val store = FakeTokenStore()
    private val clock = MutableClock(Instant.parse("2026-12-16T08:00:00Z"))
    private lateinit var vm: PairingViewModel
    private val healthOk = """{"status":"ok","version":"1","db":true,"scheduler":true,"rules":{"loaded":0,"invalid":0}}"""

    @Before fun setUp() {
        Dispatchers.setMain(StandardTestDispatcher())
        server = MockWebServer().apply { start() }
        val api = ApiClient({ null }, store, SecreHttp.create(store, "1"), SecreJson)
        vm = PairingViewModel(PairingRepository(api, store, store, clock), store, clock)
    }

    @After fun tearDown() {
        server.shutdown()
        Dispatchers.resetMain()
    }

    private fun json(body: String, code: Int = 200) =
        MockResponse().setResponseCode(code).setHeader("Content-Type", "application/json").setBody(body)

    private fun qr() = """{"v":1,"url":"${server.url("/").toString().trimEnd('/').replace("http://", "https://")}","code":"ABCD2345"}"""

    /** Real sockets finish on OkHttp threads: pump the test dispatcher until the ViewModel is idle. */
    private fun TestScope.settle() {
        val deadline = System.currentTimeMillis() + 5_000
        do {
            advanceUntilIdle()
            Thread.sleep(10)
        } while (vm.state.value.busy && System.currentTimeMillis() < deadline)
        advanceUntilIdle()
    }

    @Test fun aFailedPairingEmitsNoPairedEvent() = runTest {
        val seen = mutableListOf<PairingEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { seen += it } }
        server.shutdown()
        vm.onScanned(qr())
        settle()
        assertEquals(PairingError.Unreachable, vm.state.value.error)
        assertTrue(seen.isEmpty())
    }

    @Test fun invalidManualInputShowsParserMessageWithoutNetwork() = runTest {
        vm.onServerChange("http://pi.ts.net")
        vm.onCodeChange("ABCD-2345")
        vm.submitManual()
        advanceUntilIdle()
        assertEquals(PairingError.Message("La dirección del servidor debe empezar por https://."), vm.state.value.error)
        assertEquals(0, server.requestCount)
    }

    @Test fun badQrShowsMessage() = runTest {
        vm.onScanned("""{"v":2,"url":"https://a.ts.net","code":"ABCD2345"}""")
        advanceUntilIdle()
        assertEquals(PairingError.Message("Este código es de otra versión del asistente."), vm.state.value.error)
    }

    @Test fun lockedStateDisablesButtons() = runTest {
        val s = PairingUiState(server = "x", code = "y", lockedSeconds = 900)
        assertTrue(s.locked)
        assertFalse(s.canSubmit)
        assertFalse(s.canScan)
        assertEquals(15, s.lockedMinutes)
        assertEquals(1, PairingUiState(lockedSeconds = 1).lockedMinutes)
        assertTrue(PairingUiState(server = "x", code = "y").canSubmit)
        assertFalse(PairingUiState(server = "x", code = "y", busy = true).canSubmit)
    }

    @Test fun unreachableShowsNetworkErrorAndKeepsForm() = runTest {
        server.shutdown()
        vm.onScanned(qr())
        settle()
        // https to a closed port: unreachable, and the scanned values stay in the manual form for a retry
        assertEquals(PairingError.Unreachable, vm.state.value.error)
        assertTrue(vm.state.value.manualVisible)
        assertEquals("ABCD-2345", vm.state.value.code)
        assertFalse(vm.state.value.busy)
    }

    @Test fun rePairPrefillsTheSuggestedNameAndKeepsTheOldTokenWhenItFails() = runTest {
        store.save(Pairing("https://pi.ts.net", "old_tok", 7, "pixel", Instant.parse("2026-12-01T00:00:00Z")))
        val api = ApiClient({ null }, store, SecreHttp.create(store, "1"), SecreJson)
        val repo = PairingRepository(api, store, store, clock)
        val plan = RePairPlan(7, "pixel-2", RePair(repo) { api.revokeDevice(it) })
        val rePairVm = PairingViewModel(repo, store, clock, plan)
        advanceUntilIdle()
        assertEquals("pixel-2", rePairVm.state.value.deviceName)
        assertTrue(rePairVm.state.value.rePair)
        server.shutdown()
        rePairVm.onScanned(qr())
        val deadline = System.currentTimeMillis() + 5_000
        do {
            advanceUntilIdle()
            Thread.sleep(10)
        } while (rePairVm.state.value.busy && System.currentTimeMillis() < deadline)
        advanceUntilIdle()
        assertEquals(PairingError.Unreachable, rePairVm.state.value.error)
        assertEquals("old_tok", store.tokenBlocking())
        assertEquals("pixel-2", rePairVm.state.value.deviceName)
    }
}
