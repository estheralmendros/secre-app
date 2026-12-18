package es.secre.ui.pairing

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import es.secre.core.api.ApiError
import es.secre.core.auth.PairFailure
import es.secre.core.auth.PairOutcome
import es.secre.core.auth.PairingParse
import es.secre.core.auth.PairingPayload
import es.secre.core.auth.PairingPayloads
import es.secre.core.auth.PairingRepository
import es.secre.core.auth.RePair
import es.secre.core.auth.ServerUrlMemory
import java.time.Clock
import java.time.Duration
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/** What the error line under the form says. [Message] texts are Spanish and come from the server or the parser. */
sealed interface PairingError {
    data class Message(val text: String) : PairingError
    data object NoNetwork : PairingError
    data object Unreachable : PairingError
    data object PiUnhealthy : PairingError
    data object Busy : PairingError
    data object ScannerUnavailable : PairingError
    data object StorageFailed : PairingError
    data object Unexpected : PairingError
}

data class PairingUiState(
    val server: String = "",
    val code: String = "",
    val deviceName: String = "",
    val manualVisible: Boolean = false,
    val busy: Boolean = false,
    val error: PairingError? = null,
    /** > 0 while pairing is locked (`PAIR_LOCKED`); buttons are disabled meanwhile. */
    val lockedSeconds: Int = 0,
    /** Re-pairing from Ajustes: the old token stays until the new pairing succeeds (the name field is always shown). */
    val rePair: Boolean = false,
) {
    val locked: Boolean get() = lockedSeconds > 0
    val canSubmit: Boolean get() = !busy && !locked && server.isNotBlank() && code.isNotBlank()
    val canScan: Boolean get() = !busy && !locked

    /** Minutes to show in "Vuelve a intentarlo en N min" (rounded up). */
    val lockedMinutes: Int get() = (lockedSeconds + 59) / 60
}

sealed interface PairingEvent {
    data class Paired(val deviceName: String) : PairingEvent
}

/** Re-pairing: [oldDeviceId] is revoked (with the new token) once the new pairing works; [suggestedName] is free. */
data class RePairPlan(val oldDeviceId: Long, val suggestedName: String, val flow: RePair)

class PairingViewModel(
    private val repo: PairingRepository,
    private val urlMemory: ServerUrlMemory,
    private val clock: Clock,
    private val rePair: RePairPlan? = null,
) : ViewModel() {
    private val _state = MutableStateFlow(
        PairingUiState(deviceName = rePair?.suggestedName.orEmpty(), rePair = rePair != null),
    )
    val state: StateFlow<PairingUiState> = _state.asStateFlow()
    private var lockJob: Job? = null

    /** One-shot: the screen navigates (it owns the live NavController, which a ViewModel must not capture). */
    private val channel = Channel<PairingEvent>(Channel.UNLIMITED)
    val events: Flow<PairingEvent> = channel.receiveAsFlow()

    init {
        viewModelScope.launch {
            val last = urlMemory.lastServerUrl.first()
            if (last != null) _state.update { if (it.server.isBlank()) it.copy(server = last) else it }
        }
    }

    fun onServerChange(value: String) = _state.update { it.copy(server = value, error = null) }
    fun onCodeChange(value: String) = _state.update { it.copy(code = value, error = null) }
    fun onNameChange(value: String) = _state.update { it.copy(deviceName = value, error = null) }
    fun showManual() = _state.update { it.copy(manualVisible = true) }

    fun onScanned(text: String?) {
        if (text == null) return
        when (val parsed = PairingPayloads.parseQr(text)) {
            is PairingParse.Failed -> _state.update { it.copy(error = PairingError.Message(parsed.error.message)) }
            is PairingParse.Ok -> {
                // Reflect what was scanned in the manual fields, so a retry after an error needs no rescanning.
                _state.update { it.copy(server = parsed.payload.url, code = parsed.payload.displayCode) }
                pair(parsed.payload)
            }
        }
    }

    fun onScanFailed() = _state.update { it.copy(error = PairingError.ScannerUnavailable, manualVisible = true) }

    fun submitManual() {
        val s = _state.value
        if (!s.canSubmit) return
        when (val parsed = PairingPayloads.parseManual(s.server, s.code)) {
            is PairingParse.Failed -> _state.update { it.copy(error = PairingError.Message(parsed.error.message)) }
            is PairingParse.Ok -> pair(parsed.payload)
        }
    }

    private fun pair(payload: PairingPayload) {
        if (!_state.value.canScan) return
        _state.update { it.copy(busy = true, error = null) }
        viewModelScope.launch {
            val name = _state.value.deviceName
            val out = rePair?.let { it.flow.pair(payload, name, it.oldDeviceId).outcome } ?: repo.pair(payload, name)
            when (out) {
                is PairOutcome.Paired -> {
                    _state.update { it.copy(busy = false, code = "") }
                    channel.trySend(PairingEvent.Paired(out.pairing.deviceName))
                }
                is PairOutcome.Failed -> applyFailure(out.failure)
            }
        }
    }

    private fun applyFailure(f: PairFailure) {
        val error = when (f) {
            is PairFailure.CodeInvalid -> PairingError.Message(f.message)
            is PairFailure.NameTaken -> PairingError.Message(f.message)
            is PairFailure.Locked -> PairingError.Message(f.message)
            is PairFailure.Rejected -> PairingError.Message(f.message)
            PairFailure.PiUnhealthy -> PairingError.PiUnhealthy
            PairFailure.StorageFailed -> PairingError.StorageFailed
            is PairFailure.Network -> when (f.error) {
                ApiError.NoNetwork -> PairingError.NoNetwork
                ApiError.Unreachable -> PairingError.Unreachable
                is ApiError.Busy -> PairingError.Busy
                else -> PairingError.Unexpected
            }
        }
        _state.update {
            it.copy(busy = false, error = error, manualVisible = true)
        }
        if (f is PairFailure.Locked) startLock(f.retryAfterS)
    }

    private fun startLock(seconds: Int) {
        lockJob?.cancel()
        val until = clock.instant().plus(Duration.ofSeconds(seconds.toLong()))
        lockJob = viewModelScope.launch {
            while (true) {
                val left = Duration.between(clock.instant(), until).seconds.toInt()
                if (left <= 0) break
                _state.update { it.copy(lockedSeconds = left) }
                delay(1_000)
            }
            _state.update { it.copy(lockedSeconds = 0) }
        }
    }

    override fun onCleared() {
        channel.close()
    }
}
