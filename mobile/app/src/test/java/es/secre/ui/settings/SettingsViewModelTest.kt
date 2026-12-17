package es.secre.ui.settings

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ContextConfigStatus
import es.secre.core.api.ContextDto
import es.secre.core.api.DeviceDto
import es.secre.core.api.Health
import es.secre.core.api.NetworkDef
import es.secre.core.auth.Pairing
import es.secre.core.auth.UnpairReason
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.signals.Geofence
import es.secre.signals.GeofenceManager
import es.secre.signals.InMemoryGeofenceStore
import es.secre.signals.InMemorySignalSettings
import es.secre.signals.SignalQueue
import es.secre.signals.SignalQueueStatus
import es.secre.ui.common.LoadError
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SettingsViewModelTest {
    private val now = Instant.parse("2026-12-17T11:00:00Z")
    private val clock = Clock.fixed(now, ZoneOffset.UTC)

    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private val calls = mutableListOf<String>()

    private class FakeData(private val calls: MutableList<String>) : SettingsData {
        var health: suspend () -> Health = { Health(status = "ok", version = "0.6.0", db = true, scheduler = true) }
        var devices: suspend () -> List<DeviceDto> = { emptyList() }
        var context: suspend () -> ContextDto = { ContextDto() }
        var revoke: suspend (Long) -> Unit = {}
        override suspend fun health() = health.invoke()
        override suspend fun devices() = devices.invoke()
        override suspend fun context() = context.invoke()
        override suspend fun revokeDevice(id: Long) {
            calls += "revoke:$id"
            revoke(id)
        }
    }

    private class FakeRegistration : RefreshRegistration {
        var visible: Boolean? = null
        var closed = false
        override fun setVisible(visible: Boolean) { this.visible = visible }
        override suspend fun reloadNow(topics: Set<Topic>) {}
        override fun isStale(topic: Topic) = false
        override fun close() { closed = true }
    }

    private class FakeQueue : SignalQueue {
        val flow = MutableStateFlow(SignalQueueStatus())
        var sent = 0
        override val status = flow
        override fun sendNow() { sent++ }
    }

    private val data = FakeData(calls)
    private val pairing = Pairing("https://pi.ts.net", "tok", 7, "pixel", Instant.parse("2026-12-12T09:00:00Z"))
    private val paired = MutableStateFlow<Pairing?>(pairing)
    private val store = InMemoryGeofenceStore()
    private val signalSettings = InMemorySignalSettings()
    private val queue = FakeQueue()
    private val registration = FakeRegistration()
    private var registered: Map<Topic, suspend () -> Unit> = emptyMap()
    private var syncs = 0
    private val manager = object : GeofenceManager {
        override suspend fun sync() { syncs++; calls += "sync" }
    }
    private var fix: LocationFix? = LocationFix(40.41680, -3.70380, 14.6f)
    private val unpairs = mutableListOf<UnpairReason>()
    private val offline = mutableListOf<String>()

    private fun vm() = SettingsViewModel(
        data, paired, store, manager, queue, signalSettings, { fix }, clock, "0.6.0",
        unpair = { calls += "unpair"; unpairs += it },
        onUnpairedOffline = { offline += it },
    ) { loaders ->
        registered = loaders
        registration
    }

    private fun device(id: Long, name: String, current: Boolean = false, revoked: Boolean = false) =
        DeviceDto(id, name, lastSeen = Instant.parse("2026-12-17T10:57:00Z"), current = current, revokedAt = if (revoked) Instant.parse("2026-12-03T10:00:00Z") else null)

    private val ctx = ContextDto(
        places = listOf("casa", "oficina"),
        networks = listOf(NetworkDef("MiCasa_5G", "casa", "casa")),
        config = ContextConfigStatus(present = true),
    )

    private fun apiError(e: ApiError) = ApiException(e)

    @Test fun loadsEverySection() = runTest {
        data.devices = { listOf(device(7, "pixel", current = true), device(8, "tablet"), device(9, "viejo", revoked = true)) }
        data.context = { ctx }
        store.save(Geofence("casa", 40.4168, -3.7038, 200))
        val vm = vm()
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertEquals(PairingUi("pixel", "https://pi.ts.net", "Emparejado el 12 dic 2026"), s.pairing)
        assertEquals(listOf("pixel", "tablet"), s.devices!!.active.map { it.name })
        assertEquals(listOf("viejo"), s.devices!!.revoked.map { it.name })
        assertEquals(listOf("MiCasa_5G"), s.networks.map { it.ssid })
        assertEquals(listOf("casa"), s.geofences.map { it.place })
        assertEquals(listOf("oficina: sin geovalla en este teléfono"), s.hints)
        assertEquals("0.6.0", s.piVersion)
        assertFalse(s.versionMismatch)
        assertTrue(s.signalsEnabled)
        assertEquals("Nada pendiente", s.queue.pending)
    }

    @Test fun versionMismatchIsFlagged() = runTest {
        data.health = { Health(status = "ok", version = "0.5.0", db = true, scheduler = true) }
        val vm = vm()
        advanceUntilIdle()
        assertTrue(vm.state.value.versionMismatch)
    }

    @Test fun firstLoadFailureOfEverythingShowsError() = runTest {
        data.health = { throw apiError(ApiError.Unreachable) }
        data.devices = { throw apiError(ApiError.Unreachable) }
        data.context = { throw apiError(ApiError.Unreachable) }
        val vm = vm()
        advanceUntilIdle()
        assertEquals(LoadError.Unreachable, vm.state.value.error)
    }

    @Test fun partialFailureKeepsTheRest() = runTest {
        data.devices = { throw apiError(ApiError.Unreachable) }
        data.context = { ctx }
        val vm = vm()
        advanceUntilIdle()
        assertNull(vm.state.value.error)
        assertNull(vm.state.value.devices)
        assertEquals(1, vm.state.value.networks.size)
    }

    @Test fun contextTopicReloadsAndQueueAndSwitchFollowTheirSources() = runTest {
        val vm = vm()
        advanceUntilIdle()
        data.context = { ctx }
        registered.getValue(Topic.CONTEXT).invoke()
        assertEquals(1, vm.state.value.networks.size)
        queue.flow.value = SignalQueueStatus(pending = 2, oldest = Instant.parse("2026-12-17T10:50:00Z"))
        advanceUntilIdle()
        assertEquals("Pendientes: 2 (la más antigua hace 10 min)", vm.state.value.queue.pending)
        vm.setSignalsEnabled(false)
        advanceUntilIdle()
        assertFalse(vm.state.value.signalsEnabled)
        assertFalse(signalSettings.enabled.first())
        vm.sendNow()
        assertEquals(1, queue.sent)
    }

    // --- revoke other device

    @Test fun revokeOtherDeviceAsksThenDeletesAndReloads() = runTest {
        data.devices = { listOf(device(7, "pixel", current = true), device(8, "tablet")) }
        val vm = vm()
        advanceUntilIdle()
        vm.askRevoke(8)
        assertEquals(RevokeTarget(8, "tablet"), vm.state.value.confirmRevoke)
        vm.askRevoke(7) // this phone is not revocable from the list
        assertEquals(RevokeTarget(8, "tablet"), vm.state.value.confirmRevoke)
        data.devices = { listOf(device(7, "pixel", current = true), device(8, "tablet", revoked = true)) }
        vm.confirmRevoke()
        advanceUntilIdle()
        assertEquals(listOf("revoke:8"), calls)
        assertNull(vm.state.value.confirmRevoke)
        assertEquals(listOf("tablet"), vm.state.value.devices!!.revoked.map { it.name })
        assertEquals(SettingsEvent.Revoked("tablet"), vm.events.first())
    }

    @Test fun cancelRevokeDoesNothing() = runTest {
        data.devices = { listOf(device(7, "pixel", current = true), device(8, "tablet")) }
        val vm = vm()
        advanceUntilIdle()
        vm.askRevoke(8)
        vm.cancelRevoke()
        vm.confirmRevoke()
        advanceUntilIdle()
        assertTrue(calls.isEmpty())
    }

    @Test fun revokeFailureIsReported() = runTest {
        data.devices = { listOf(device(7, "pixel", current = true), device(8, "tablet")) }
        data.revoke = { throw apiError(ApiError.Unreachable) }
        val vm = vm()
        advanceUntilIdle()
        vm.askRevoke(8)
        vm.confirmRevoke()
        advanceUntilIdle()
        assertEquals(SettingsEvent.RevokeFailed(LoadError.Unreachable), vm.events.first())
        assertFalse(vm.state.value.busy)
    }

    // --- unpair

    @Test fun unpairOnlineRevokesOwnDeviceThenClears() = runTest {
        val vm = vm()
        advanceUntilIdle()
        vm.askUnpair()
        assertTrue(vm.state.value.confirmUnpair)
        vm.confirmUnpair()
        advanceUntilIdle()
        assertEquals(listOf("revoke:7", "unpair"), calls)
        assertEquals(listOf(UnpairReason.USER), unpairs)
        assertTrue(offline.isEmpty())
    }

    @Test fun unpairOfflineClearsLocallyAndSaysSo() = runTest {
        data.revoke = { throw apiError(ApiError.NoNetwork) }
        val vm = vm()
        advanceUntilIdle()
        vm.askUnpair()
        vm.confirmUnpair()
        advanceUntilIdle()
        assertEquals(listOf(UnpairReason.USER), unpairs)
        assertEquals(listOf("pixel"), offline)
    }

    @Test fun unpairWithUnreachablePiAlsoClearsLocally() = runTest {
        data.revoke = { throw apiError(ApiError.Unreachable) }
        val vm = vm()
        advanceUntilIdle()
        vm.confirmUnpairAfterAsk()
        advanceUntilIdle()
        assertEquals(listOf("pixel"), offline)
        assertEquals(listOf(UnpairReason.USER), unpairs)
    }

    @Test fun unpairWithAnAlreadyRevokedTokenJustClears() = runTest {
        data.revoke = { throw apiError(ApiError.Unauthorized("no")) }
        val vm = vm()
        advanceUntilIdle()
        vm.confirmUnpairAfterAsk()
        advanceUntilIdle()
        assertEquals(listOf(UnpairReason.USER), unpairs)
        assertTrue(offline.isEmpty())
    }

    @Test fun unpairRejectedByThePiKeepsThePairing() = runTest {
        data.revoke = { throw apiError(ApiError.Busy("busy")) }
        val vm = vm()
        advanceUntilIdle()
        vm.confirmUnpairAfterAsk()
        advanceUntilIdle()
        assertTrue(unpairs.isEmpty())
        assertEquals(SettingsEvent.UnpairFailed(LoadError.Message("busy")), vm.events.first())
        assertFalse(vm.state.value.busy)
    }

    private fun SettingsViewModel.confirmUnpairAfterAsk() {
        askUnpair()
        confirmUnpair()
    }

    // --- re-pair

    @Test fun rePairSuggestsTheNextFreeName() = runTest {
        data.devices = { listOf(device(7, "pixel", current = true), device(8, "pixel-2")) }
        val vm = vm()
        advanceUntilIdle()
        vm.rePair()
        assertEquals(SettingsEvent.RePair(7, "pixel-3"), vm.events.first())
    }

    @Test fun rePairWithoutADeviceListStillSuggestsAName() = runTest {
        data.devices = { throw apiError(ApiError.Unreachable) }
        val vm = vm()
        advanceUntilIdle()
        vm.rePair()
        assertEquals(SettingsEvent.RePair(7, "pixel-2"), vm.events.first())
    }

    // --- geofences

    @Test fun editorOffersOnlyUnusedPlacesAndKeepsItsOwn() = runTest {
        data.context = { ctx }
        store.save(Geofence("casa", 40.4168, -3.7038, 300))
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        assertEquals(listOf("oficina"), vm.state.value.editor!!.available)
        vm.closeEditor()
        vm.openEditor("casa")
        val e = vm.state.value.editor!!
        assertEquals(listOf("casa", "oficina"), e.available)
        assertEquals("casa", e.place)
        assertEquals("40,41680", e.lat)
        assertEquals("−3,70380", e.lng)
        assertEquals(300, e.radius)
        assertTrue(e.canSave)
    }

    @Test fun noPiPlacesMeansNoSave() = runTest {
        data.context = { ContextDto() }
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        vm.setLat("40"); vm.setLng("-3")
        assertTrue(vm.state.value.editor!!.available.isEmpty())
        assertFalse(vm.state.value.editor!!.canSave)
        vm.saveGeofence()
        advanceUntilIdle()
        assertTrue(store.current.value.isEmpty())
    }

    @Test fun saveStoresLocallyAndSyncs() = runTest {
        data.context = { ctx }
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        assertFalse(vm.state.value.editor!!.canSave)
        vm.selectPlace("oficina")
        vm.setLat("40,4168")
        vm.setLng("-3.7038")
        vm.setRadius(300)
        assertTrue(vm.state.value.editor!!.canSave)
        vm.saveGeofence()
        advanceUntilIdle()
        assertEquals(listOf(Geofence("oficina", 40.4168, -3.7038, 300)), store.current.value)
        assertEquals(1, syncs)
        assertNull(vm.state.value.editor)
        assertEquals(listOf("oficina"), vm.state.value.geofences.map { it.place })
        assertEquals(SettingsEvent.GeofenceSaved, vm.events.first())
    }

    @Test fun invalidInputDoesNotSave() = runTest {
        data.context = { ctx }
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        vm.selectPlace("casa")
        vm.setLat("95")
        vm.setLng("-3")
        assertTrue(vm.state.value.editor!!.latInvalid)
        vm.saveGeofence()
        advanceUntilIdle()
        assertTrue(store.current.value.isEmpty())
        assertNotNull(vm.state.value.editor)
        assertEquals(0, syncs)
    }

    @Test fun editingReplacesAndRadiusIsSnapped() = runTest {
        data.context = { ctx }
        store.save(Geofence("casa", 40.0, -3.0, 200))
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor("casa")
        vm.selectPlace("oficina")
        vm.setRadius(1234)
        assertEquals(1000, vm.state.value.editor!!.radius)
        vm.saveGeofence()
        advanceUntilIdle()
        assertEquals(listOf("oficina"), store.current.value.map { it.place })
        assertEquals(1000, store.current.value.single().radiusM)
    }

    @Test fun deleteAsksThenRemovesAndSyncs() = runTest {
        data.context = { ctx }
        store.save(Geofence("casa", 40.0, -3.0, 200))
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor("casa")
        vm.askDeleteGeofence()
        assertTrue(vm.state.value.editor!!.confirmDelete)
        vm.cancelDeleteGeofence()
        assertFalse(vm.state.value.editor!!.confirmDelete)
        assertEquals(1, store.current.value.size)
        vm.askDeleteGeofence()
        vm.confirmDeleteGeofence()
        advanceUntilIdle()
        assertTrue(store.current.value.isEmpty())
        assertEquals(1, syncs)
        assertNull(vm.state.value.editor)
        assertEquals(SettingsEvent.GeofenceDeleted, vm.events.first())
    }

    @Test fun deleteIsOnlyForExistingGeofences() = runTest {
        data.context = { ctx }
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        vm.askDeleteGeofence()
        assertFalse(vm.state.value.editor!!.confirmDelete)
    }

    @Test fun currentLocationFillsTheFieldsWithAccuracy() = runTest {
        data.context = { ctx }
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        vm.useCurrentLocation()
        advanceUntilIdle()
        val e = vm.state.value.editor!!
        assertEquals("40,41680", e.lat)
        assertEquals("−3,70380", e.lng)
        assertEquals(15, e.accuracyM)
        assertFalse(e.locating)
        assertFalse(e.locationFailed)
    }

    @Test fun typingCoordinatesDropsTheAccuracy() = runTest {
        data.context = { ctx }
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        vm.useCurrentLocation()
        advanceUntilIdle()
        vm.setLat("41")
        assertNull(vm.state.value.editor!!.accuracyM)
    }

    @Test fun noFixIsReported() = runTest {
        data.context = { ctx }
        fix = null
        val vm = vm()
        advanceUntilIdle()
        vm.openEditor(null)
        vm.useCurrentLocation()
        advanceUntilIdle()
        assertTrue(vm.state.value.editor!!.locationFailed)
        assertFalse(vm.state.value.editor!!.locating)
        assertEquals("", vm.state.value.editor!!.lat)
    }

    @Test fun orphanGeofenceIsWarnedAboutOnceThePiPlacesAreKnown() = runTest {
        data.context = { ctx }
        store.save(Geofence("vieja", 1.0, 1.0, 200))
        val vm = vm()
        advanceUntilIdle()
        assertTrue(vm.state.value.geofences.single().unknownToPi)
    }

    @Test fun releaseClosesTheRegistration() = runTest {
        val vm = vm()
        vm.setVisible(true)
        assertEquals(true, registration.visible)
        vm.release()
        assertTrue(registration.closed)
    }
}
