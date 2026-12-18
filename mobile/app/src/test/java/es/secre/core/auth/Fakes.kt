package es.secre.core.auth

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

class FakeTokenStore(initial: Pairing? = null) : TokenStore, ServerUrlMemory {
    private val state = MutableStateFlow(initial)
    override val paired: StateFlow<Pairing?> = state.asStateFlow()
    val clears = mutableListOf<UnpairReason>()
    private val last = MutableStateFlow<String?>(null)
    override val lastServerUrl = last
    var failSave: Exception? = null
    override suspend fun save(p: Pairing) {
        failSave?.let { throw it }
        state.value = p
    }
    override suspend fun clear(reason: UnpairReason) { clears += reason; state.value = null }
    override fun tokenBlocking(): String? = state.value?.token
    override suspend fun rememberServerUrl(url: String) { last.value = url }
}

/** XOR "cipher" with a fixed 12-byte IV prefix; [failDecrypt] simulates a lost Keystore key. */
class FakeCipher(var failDecrypt: Boolean = false) : TokenCipher {
    override fun encrypt(plain: ByteArray): ByteArray = ByteArray(12) { 7 } + plain.map { (it.toInt() xor 0x5A).toByte() }
    override fun decrypt(data: ByteArray): ByteArray {
        check(!failDecrypt) { "key lost" }
        return data.drop(12).map { (it.toInt() xor 0x5A).toByte() }.toByteArray()
    }
}
