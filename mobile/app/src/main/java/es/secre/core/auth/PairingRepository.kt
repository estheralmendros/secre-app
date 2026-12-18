package es.secre.core.auth

import es.secre.core.api.ApiClient
import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import java.io.IOException
import java.security.GeneralSecurityException
import java.time.Clock
import okhttp3.HttpUrl.Companion.toHttpUrl

/** Why a pairing attempt failed, already classified for the screen. */
sealed interface PairFailure {
    /** 400 `PAIR_CODE_INVALID`; [message] is the server's Spanish text. */
    data class CodeInvalid(val message: String) : PairFailure

    /** 409 `DEVICE_NAME_TAKEN`: the screen shows the name field. */
    data class NameTaken(val message: String) : PairFailure

    /** 429 `PAIR_LOCKED`. */
    data class Locked(val message: String, val retryAfterS: Int) : PairFailure

    /** The health probe or the pair call could not reach the Pi (or got a transport-level error). */
    data class Network(val error: ApiError) : PairFailure

    /** The Pi answered the health probe but reports a problem; the code was not spent. */
    data object PiUnhealthy : PairFailure

    /** The token was issued but could not be stored encrypted (Keystore or disk failure). */
    data object StorageFailed : PairFailure

    /** 422 on the device name or any other rejection; [message] is shown as-is. */
    data class Rejected(val message: String) : PairFailure
}

sealed interface PairOutcome {
    data class Paired(val pairing: Pairing) : PairOutcome
    data class Failed(val failure: PairFailure) : PairOutcome
}

/** Health first (spends no pairing attempt on a network problem), then `POST /auth/pair`, then persists. */
class PairingRepository(
    private val api: ApiClient,
    private val tokens: TokenStore,
    private val urlMemory: ServerUrlMemory,
    private val clock: Clock,
) {
    suspend fun pair(payload: PairingPayload, deviceName: String?): PairOutcome {
        val base = payload.url.toHttpUrl()
        urlMemory.rememberServerUrl(payload.url)
        try {
            val health = api.health(base)
            if (!health.ok) return PairOutcome.Failed(PairFailure.PiUnhealthy)
            val result = api.pair(payload.code, deviceName?.trim()?.takeIf { it.isNotEmpty() }, base)
            val pairing = Pairing(
                serverUrl = payload.url,
                token = result.token,
                deviceId = result.device.id,
                deviceName = result.device.name,
                pairedAt = clock.instant(),
            )
            tokens.save(pairing)
            return PairOutcome.Paired(pairing)
        } catch (e: ApiException) {
            return PairOutcome.Failed(classify(e.error))
        } catch (e: GeneralSecurityException) {
            return PairOutcome.Failed(PairFailure.StorageFailed)
        } catch (e: IOException) {
            return PairOutcome.Failed(PairFailure.StorageFailed)
        }
    }

    private fun classify(error: ApiError): PairFailure = when (error) {
        is ApiError.Conflict -> when (error.code) {
            "PAIR_CODE_INVALID" -> PairFailure.CodeInvalid(error.message)
            "DEVICE_NAME_TAKEN" -> PairFailure.NameTaken(error.message)
            else -> PairFailure.Rejected(error.message)
        }
        is ApiError.RateLimited -> PairFailure.Locked(error.message ?: "Demasiados intentos.", error.retryAfterS)
        is ApiError.Validation -> PairFailure.Rejected(error.message)
        is ApiError.ClientError -> PairFailure.Rejected(error.message)
        is ApiError.Busy -> PairFailure.PiUnhealthy
        else -> PairFailure.Network(error)
    }
}
