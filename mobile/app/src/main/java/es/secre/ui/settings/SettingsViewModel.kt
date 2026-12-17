package es.secre.ui.settings

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.ContextDto
import es.secre.core.api.Health
import es.secre.core.api.DeviceDto
import es.secre.core.auth.Pairing
import es.secre.core.auth.UnpairReason
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.signals.Geofence
import es.secre.signals.GeofenceManager
import es.secre.signals.GeofenceStore
import es.secre.signals.SignalQueue
import es.secre.signals.SignalQueueStatus
import es.secre.signals.SignalSettings
import es.secre.ui.common.LoadError
import es.secre.ui.common.toLoadError
import java.time.Clock
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

data class PairingUi(val deviceName: String, val serverUrl: String, val pairedOn: String)

data class RevokeTarget(val id: Long, val name: String)

data class GeofenceEditorUi(
    val editing: String? = null,
    val place: String? = null,
    val lat: String = "",
    val lng: String = "",
    val radius: Int = GeofenceRules.DEFAULT_RADIUS,
    val accuracyM: Int? = null,
    val available: List<String> = emptyList(),
    val locating: Boolean = false,
    val locationFailed: Boolean = false,
    val confirmDelete: Boolean = false,
) {
    val check: GeofenceCheck get() = GeofenceRules.validate(place, lat, lng, radius, available)
    val canSave: Boolean get() = check is GeofenceCheck.Valid
    val latInvalid: Boolean get() = lat.isNotBlank() && GeofenceRules.parseLat(lat) == null
    val lngInvalid: Boolean get() = lng.isNotBlank() && GeofenceRules.parseLng(lng) == null
}

data class SettingsUiState(
    val loading: Boolean = true,
    val error: LoadError? = null,
    val pairing: PairingUi? = null,
    val devices: DevicesUi? = null,
    val revokedExpanded: Boolean = false,
    val networks: List<NetworkRowUi> = emptyList(),
    val networksLoaded: Boolean = false,
    val configError: String? = null,
    val geofences: List<GeofenceRowUi> = emptyList(),
    val hints: List<String> = emptyList(),
    val queue: QueueUi = QueueUi("Nada pendiente", null, null),
    val signalsEnabled: Boolean = true,
    val appVersion: String = "",
    val piVersion: String? = null,
    val versionMismatch: Boolean = false,
    val confirmRevoke: RevokeTarget? = null,
    val confirmUnpair: Boolean = false,
    val busy: Boolean = false,
    val editor: GeofenceEditorUi? = null,
)

sealed interface SettingsEvent {
    data class Revoked(val name: String) : SettingsEvent
    data class RevokeFailed(val error: LoadError) : SettingsEvent
    data class UnpairFailed(val error: LoadError) : SettingsEvent
    data class RePair(val oldDeviceId: Long, val suggestedName: String) : SettingsEvent
    data object GeofenceSaved : SettingsEvent
    data object GeofenceDeleted : SettingsEvent
}

/** Ajustes: [register] is `graph.refresh.register("settings", it)` (topic `context`). */
class SettingsViewModel(
    private val data: SettingsData,
    private val paired: StateFlow<Pairing?>,
    private val geofenceStore: GeofenceStore,
    private val geofenceManager: GeofenceManager,
    private val queue: SignalQueue,
    private val signalSettings: SignalSettings,
    private val location: CurrentLocation,
    clock: Clock,
    private val appVersion: String,
    /** `SessionGate.unpair`: clears the token and moves the app to the unpaired screen. */
    private val unpair: suspend (UnpairReason) -> Unit,
    /** Announces (after the screen is gone) that the Pi could not be told: shows the `assistant-cli revoke` hint. */
    private val onUnpairedOffline: (deviceName: String) -> Unit,
    register: (Map<Topic, suspend () -> Unit>) -> RefreshRegistration,
) : ViewModel() {
    private val presenter = SettingsPresenter(clock)
    private val lock = Any()

    private var health: Health? = null
    private var devices: List<DeviceDto>? = null
    private var context: ContextDto? = null
    private var geofences: List<Geofence> = emptyList()
    private var queueStatus = SignalQueueStatus()
    private var signalsEnabled = true
    private var loaded = false

    private val _state = MutableStateFlow(SettingsUiState(appVersion = appVersion))
    val state: StateFlow<SettingsUiState> = _state.asStateFlow()

    private val channel = Channel<SettingsEvent>(Channel.UNLIMITED)
    val events: Flow<SettingsEvent> = channel.receiveAsFlow()

    private val registration = register(mapOf(Topic.CONTEXT to { loadAll()?.let { throw it } }))

    init {
        viewModelScope.launch { loadFirst() }
        viewModelScope.launch { geofenceStore.geofences.collect { geofences = it; rebuild() } }
        viewModelScope.launch { queue.status.collect { queueStatus = it; rebuild() } }
        viewModelScope.launch { signalSettings.enabled.collect { signalsEnabled = it; rebuild() } }
        viewModelScope.launch { paired.collect { rebuild() } }
    }

    fun setVisible(visible: Boolean) = registration.setVisible(visible)

    override fun onCleared() = release()

    fun release() {
        registration.close()
        channel.close()
    }

    fun retry() {
        update { it.copy(loading = true, error = null) }
        viewModelScope.launch { loadFirst() }
    }

    fun toggleRevoked() = update { it.copy(revokedExpanded = !it.revokedExpanded) }

    // --- devices

    fun askRevoke(id: Long) {
        val d = devices?.firstOrNull { it.id == id && it.revokedAt == null && !it.current } ?: return
        update { it.copy(confirmRevoke = RevokeTarget(d.id, d.name)) }
    }

    fun cancelRevoke() = update { it.copy(confirmRevoke = null) }

    fun confirmRevoke() {
        val target = _state.value.confirmRevoke ?: return
        if (_state.value.busy) return
        update { it.copy(confirmRevoke = null, busy = true) }
        viewModelScope.launch {
            try {
                data.revokeDevice(target.id)
                channel.trySend(SettingsEvent.Revoked(target.name))
                loadAll()
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                channel.trySend(SettingsEvent.RevokeFailed(e.error.toLoadError()))
            } finally {
                update { it.copy(busy = false) }
            }
        }
    }

    // --- pairing

    fun rePair() {
        val p = paired.value ?: return
        channel.trySend(SettingsEvent.RePair(p.deviceId, RePairName.suggest(p.deviceName, devices.orEmpty())))
    }

    fun askUnpair() = update { it.copy(confirmUnpair = true) }

    fun cancelUnpair() = update { it.copy(confirmUnpair = false) }

    fun confirmUnpair() {
        val p = paired.value ?: return
        if (!_state.value.confirmUnpair || _state.value.busy) return
        update { it.copy(confirmUnpair = false, busy = true) }
        viewModelScope.launch {
            try {
                data.revokeDevice(p.deviceId)
                unpair(UnpairReason.USER)
            } catch (e: CancellationException) {
                throw e
            } catch (e: ApiException) {
                when (e.error) {
                    // The Pi cannot be told: forget the token here and say how to finish on the Pi.
                    ApiError.NoNetwork, ApiError.Unreachable -> {
                        onUnpairedOffline(p.deviceName)
                        unpair(UnpairReason.USER)
                    }
                    // Already revoked on the Pi: nothing left to tell it.
                    is ApiError.Unauthorized -> unpair(UnpairReason.USER)
                    else -> channel.trySend(SettingsEvent.UnpairFailed(e.error.toLoadError()))
                }
            } finally {
                update { it.copy(busy = false) }
            }
        }
    }

    // --- background signals

    fun setSignalsEnabled(enabled: Boolean) {
        viewModelScope.launch { signalSettings.setEnabled(enabled) }
    }

    fun sendNow() = queue.sendNow()

    // --- geofence editor

    fun openEditor(place: String?) {
        val used = geofences.map { it.place }.toSet()
        val available = GeofenceRules.availablePlaces(context?.places.orEmpty(), used, place)
        val existing = place?.let { p -> geofences.firstOrNull { it.place == p } }
        val editor = if (existing != null) {
            GeofenceEditorUi(
                editing = existing.place,
                place = existing.place,
                lat = GeofenceRules.formatCoordinate(existing.lat, 5),
                lng = GeofenceRules.formatCoordinate(existing.lng, 5),
                radius = existing.radiusM,
                available = available,
            )
        } else {
            GeofenceEditorUi(available = available)
        }
        update { it.copy(editor = editor) }
    }

    fun closeEditor() = update { it.copy(editor = null) }

    fun selectPlace(place: String) = editor { if (place in it.available) it.copy(place = place) else it }

    fun setLat(text: String) = editor { it.copy(lat = text, accuracyM = null, locationFailed = false) }

    fun setLng(text: String) = editor { it.copy(lng = text, accuracyM = null, locationFailed = false) }

    fun setRadius(radius: Int) = editor { it.copy(radius = GeofenceRules.snapRadius(radius)) }

    /** The screen checks the FINE permission first; without a fix the editor says so and the fields stay free. */
    fun useCurrentLocation() {
        if (_state.value.editor?.locating != false) return
        editor { it.copy(locating = true, locationFailed = false) }
        viewModelScope.launch {
            val fix = location.fix()
            editor {
                if (fix == null) {
                    it.copy(locating = false, locationFailed = true)
                } else {
                    it.copy(
                        locating = false,
                        locationFailed = false,
                        lat = GeofenceRules.formatCoordinate(fix.lat, 5),
                        lng = GeofenceRules.formatCoordinate(fix.lng, 5),
                        accuracyM = fix.accuracyM.roundToInt(),
                    )
                }
            }
        }
    }

    fun saveGeofence() {
        val e = _state.value.editor ?: return
        val geofence = (e.check as? GeofenceCheck.Valid)?.geofence ?: return
        viewModelScope.launch {
            geofenceStore.save(geofence, replacing = e.editing)
            geofenceManager.sync()
            update { it.copy(editor = null) }
            channel.trySend(SettingsEvent.GeofenceSaved)
        }
    }

    fun askDeleteGeofence() = editor { if (it.editing != null) it.copy(confirmDelete = true) else it }

    fun cancelDeleteGeofence() = editor { it.copy(confirmDelete = false) }

    fun confirmDeleteGeofence() {
        val e = _state.value.editor ?: return
        val place = e.editing?.takeIf { e.confirmDelete } ?: return
        viewModelScope.launch {
            geofenceStore.delete(place)
            geofenceManager.sync()
            update { it.copy(editor = null) }
            channel.trySend(SettingsEvent.GeofenceDeleted)
        }
    }

    // --- loading

    private suspend fun loadFirst() {
        val failure = loadAll()
        if (failure != null) update { it.copy(loading = false, error = if (loaded) null else failure.error.toLoadError()) }
    }

    /** Reads the three Pi sections in parallel; sections are independent. Returns the failure only when all three failed. */
    private suspend fun loadAll(): ApiException? = coroutineScope {
        val h = async { attempt { data.health() } }
        val d = async { attempt { data.devices() } }
        val c = async { attempt { data.context() } }
        val results = listOf(h.await(), d.await(), c.await())
        synchronized(lock) {
            h.getCompleted().getOrNull()?.let { health = it }
            d.getCompleted().getOrNull()?.let { devices = it }
            c.getCompleted().getOrNull()?.let { context = it }
        }
        val failures = results.mapNotNull { it.exceptionOrNull() as? ApiException }
        if (failures.size == results.size) {
            failures.first()
        } else {
            loaded = true
            rebuild()
            null
        }
    }

    private suspend fun <T> attempt(block: suspend () -> T): Result<T> = try {
        Result.success(block())
    } catch (e: CancellationException) {
        throw e
    } catch (e: ApiException) {
        Result.failure(e)
    }

    private fun rebuild() {
        synchronized(lock) {
            val ctx = context
            val piPlaces = ctx?.places
            val p = paired.value
            _state.value = _state.value.copy(
                loading = if (loaded) false else _state.value.loading,
                error = if (loaded) null else _state.value.error,
                pairing = p?.let { PairingUi(it.deviceName, it.serverUrl, presenter.pairedOn(it.pairedAt)) },
                devices = devices?.let(presenter::devices),
                networks = ctx?.let { presenter.networks(it.networks) }.orEmpty(),
                networksLoaded = ctx != null,
                configError = ctx?.let { presenter.configError(it.config) },
                geofences = presenter.geofenceRows(geofences, piPlaces),
                hints = presenter.hintRows(geofences, piPlaces),
                queue = presenter.queue(queueStatus),
                signalsEnabled = signalsEnabled,
                piVersion = health?.version?.takeIf { it.isNotBlank() },
                versionMismatch = VersionCheck.mismatch(appVersion, health?.version),
            )
        }
    }

    private fun update(f: (SettingsUiState) -> SettingsUiState) {
        synchronized(lock) { _state.value = f(_state.value) }
    }

    private fun editor(f: (GeofenceEditorUi) -> GeofenceEditorUi) = update { s -> s.copy(editor = s.editor?.let(f)) }
}
