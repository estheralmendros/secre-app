package es.secre.core.auth

import es.secre.core.api.ApiException

/** Result of a re-pairing; [oldRevoked] is false when the old device could not be revoked (it stays listed in Ajustes). */
data class RePairResult(val outcome: PairOutcome, val oldRevoked: Boolean)

/**
 * Re-pairing (prd4 section 1.1): the old token stays valid until the new pairing succeeded; only then the old
 * device is revoked, with the new token ([revokeDevice] is `ApiClient.revokeDevice`, which reads the store).
 * A failed pairing (409 name taken, network, locked...) leaves the phone exactly as it was.
 */
class RePair(
    private val repo: PairingRepository,
    private val revokeDevice: suspend (Long) -> Unit,
) {
    suspend fun pair(payload: PairingPayload, deviceName: String?, oldDeviceId: Long): RePairResult {
        val outcome = repo.pair(payload, deviceName)
        if (outcome !is PairOutcome.Paired) return RePairResult(outcome, false)
        val revoked = try {
            revokeDevice(oldDeviceId)
            true
        } catch (e: ApiException) {
            false
        }
        return RePairResult(outcome, revoked)
    }
}
