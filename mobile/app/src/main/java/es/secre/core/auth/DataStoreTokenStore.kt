package es.secre.core.auth

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import java.time.Instant
import java.util.Base64
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

/**
 * [TokenStore] over Preferences DataStore: the token is stored as Base64(`iv + ciphertext`) next to the
 * non-secret fields. A cipher failure on load (key lost after a restore) means "not paired" and wipes the entry.
 * Build it with [load] so [paired] holds the persisted value from the first read on.
 */
class DataStoreTokenStore private constructor(
    private val store: DataStore<Preferences>,
    private val cipher: TokenCipher,
    initial: Pairing?,
) : TokenStore, ServerUrlMemory {
    private val state = MutableStateFlow(initial)
    override val paired: StateFlow<Pairing?> = state.asStateFlow()

    @Volatile private var cachedToken: String? = initial?.token

    override val lastServerUrl: Flow<String?> = store.data.map { it[LAST_URL] }

    override fun tokenBlocking(): String? = cachedToken

    override suspend fun save(p: Pairing) {
        val encrypted = Base64.getEncoder().encodeToString(cipher.encrypt(p.token.toByteArray(Charsets.UTF_8)))
        store.edit {
            it[SERVER_URL] = p.serverUrl
            it[TOKEN] = encrypted
            it[DEVICE_ID] = p.deviceId
            it[DEVICE_NAME] = p.deviceName
            it[PAIRED_AT] = p.pairedAt.toString()
            it[LAST_URL] = p.serverUrl
        }
        cachedToken = p.token
        state.value = p
    }

    override suspend fun clear(reason: UnpairReason) {
        cachedToken = null
        state.value = null
        store.edit { prefs ->
            val lastUrl = prefs[LAST_URL]
            prefs.clear()
            if (lastUrl != null) prefs[LAST_URL] = lastUrl
        }
    }

    override suspend fun rememberServerUrl(url: String) {
        store.edit { it[LAST_URL] = url }
    }

    companion object {
        private val SERVER_URL = stringPreferencesKey("server_url")
        private val TOKEN = stringPreferencesKey("token_enc")
        private val DEVICE_ID = longPreferencesKey("device_id")
        private val DEVICE_NAME = stringPreferencesKey("device_name")
        private val PAIRED_AT = stringPreferencesKey("paired_at")
        private val LAST_URL = stringPreferencesKey("last_server_url")

        /** Reads the persisted pairing once (decrypting it) and returns the ready store. */
        suspend fun load(store: DataStore<Preferences>, cipher: TokenCipher): DataStoreTokenStore {
            val prefs = store.data.first()
            val pairing = decode(prefs, cipher)
            val result = DataStoreTokenStore(store, cipher, pairing)
            if (pairing == null && prefs[TOKEN] != null) result.clear(UnpairReason.UNAUTHORIZED) // undecryptable
            return result
        }

        private fun decode(prefs: Preferences, cipher: TokenCipher): Pairing? {
            val url = prefs[SERVER_URL] ?: return null
            val enc = prefs[TOKEN] ?: return null
            return try {
                val token = String(cipher.decrypt(Base64.getDecoder().decode(enc)), Charsets.UTF_8)
                Pairing(
                    serverUrl = url,
                    token = token,
                    deviceId = prefs[DEVICE_ID] ?: return null,
                    deviceName = prefs[DEVICE_NAME] ?: return null,
                    pairedAt = Instant.parse(prefs[PAIRED_AT] ?: return null),
                )
            } catch (_: Exception) {
                null
            }
        }
    }
}
