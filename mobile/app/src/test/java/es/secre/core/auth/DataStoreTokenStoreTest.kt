package es.secre.core.auth

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import java.time.Instant
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.junit.Assert.assertTrue
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class DataStoreTokenStoreTest {
        private val pairing = Pairing("https://pi.ts.net:8443", "ast_secret_token", 7, "pixel", Instant.parse("2026-12-16T08:00:00Z"))

    // DataStore's file rename cannot replace an existing file on Windows JVMs, so tests use an in-memory store.
    private class MemoryPrefs : DataStore<Preferences> {
        private val flow = MutableStateFlow(emptyPreferences())
        private val mutex = Mutex()
        override val data: Flow<Preferences> = flow
        override suspend fun updateData(transform: suspend (Preferences) -> Preferences): Preferences =
            mutex.withLock { transform(flow.value).also { flow.value = it } }
    }

    private fun dataStore(): DataStore<Preferences> = MemoryPrefs()

    @Test fun emptyStoreIsNotPaired() = runBlocking {
        val s = DataStoreTokenStore.load(dataStore(), FakeCipher())
        assertNull(s.paired.value)
        assertNull(s.tokenBlocking())
    }

    @Test fun saveThenReloadRestoresPairing() = runBlocking {
        val cipher = FakeCipher()
        val ds = dataStore()
        val s = DataStoreTokenStore.load(ds, cipher)
        s.save(pairing)
        assertEquals("ast_secret_token", s.tokenBlocking())
        assertEquals(pairing, s.paired.value)
        val reloaded = DataStoreTokenStore.load(ds, cipher)
        assertEquals(pairing, reloaded.paired.value)
        assertEquals("ast_secret_token", reloaded.tokenBlocking())
    }

    @Test fun tokenIsNotStoredInClear() = runBlocking {
        val ds = dataStore()
        val s = DataStoreTokenStore.load(ds, FakeCipher())
        s.save(pairing)
        val stored = ds.data.first().asMap().values.map { it.toString() }
        assertTrue(stored.isNotEmpty())
        assertFalse(stored.any { it.contains("ast_secret_token") })
    }

    @Test fun decryptionFailureMeansNotPairedAndWipes() = runBlocking {
        val cipher = FakeCipher()
        val ds = dataStore()
        DataStoreTokenStore.load(ds, cipher).save(pairing)
        cipher.failDecrypt = true
        val s = DataStoreTokenStore.load(ds, cipher)
        assertNull(s.paired.value)
        assertNull(s.tokenBlocking())
        cipher.failDecrypt = false
        assertNull(DataStoreTokenStore.load(ds, cipher).paired.value)
    }

    @Test fun clearForgetsPairingButRemembersServerUrl() = runBlocking {
        val ds = dataStore()
        val s = DataStoreTokenStore.load(ds, FakeCipher())
        s.save(pairing)
        s.clear(UnpairReason.REVOKED)
        assertNull(s.paired.value)
        assertNull(s.tokenBlocking())
        assertEquals("https://pi.ts.net:8443", s.lastServerUrl.first())
        assertNull(DataStoreTokenStore.load(ds, FakeCipher()).paired.value)
    }

    @Test fun rememberServerUrl() = runBlocking {
        val s = DataStoreTokenStore.load(dataStore(), FakeCipher())
        s.rememberServerUrl("https://x.ts.net:8443")
        assertNotNull(s.lastServerUrl.first())
        assertNull(s.paired.value)
    }
}
