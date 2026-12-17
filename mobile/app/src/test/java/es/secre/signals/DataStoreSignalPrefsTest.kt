package es.secre.signals

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DataStoreSignalPrefsTest {
    // See DataStoreTokenStoreTest: the file-backed store cannot rename over an existing file on Windows JVMs.
    private class MemoryPrefs : DataStore<Preferences> {
        private val flow = MutableStateFlow(emptyPreferences())
        private val mutex = Mutex()
        override val data: Flow<Preferences> = flow
        override suspend fun updateData(transform: suspend (Preferences) -> Preferences): Preferences =
            mutex.withLock { transform(flow.value).also { flow.value = it } }
    }

    private val casa = Geofence("casa", 40.4168, -3.7038, 200)
    private val oficina = Geofence("oficina", 40.45, -3.69, 300)

    @Test fun emptyByDefault() = runBlocking {
        assertTrue(DataStoreGeofenceStore(MemoryPrefs()).geofences.first().isEmpty())
    }

    @Test fun savesReplacesAndSurvivesAReload() = runBlocking {
        val ds = MemoryPrefs()
        val s = DataStoreGeofenceStore(ds)
        s.save(casa)
        s.save(oficina)
        assertEquals(listOf(casa, oficina), s.geofences.first())
        s.save(casa.copy(radiusM = 500))
        assertEquals(listOf(oficina, casa.copy(radiusM = 500)), s.geofences.first())
        s.save(Geofence("trabajo", 1.0, 2.0, 100), replacing = "oficina")
        assertEquals(listOf("casa", "trabajo"), DataStoreGeofenceStore(ds).geofences.first().map { it.place }.sorted())
    }

    @Test fun deleteRemovesOnlyThatPlace() = runBlocking {
        val s = DataStoreGeofenceStore(MemoryPrefs())
        s.save(casa)
        s.save(oficina)
        s.delete("casa")
        assertEquals(listOf(oficina), s.geofences.first())
    }

    @Test fun corruptStoredJsonReadsAsEmpty() = runBlocking {
        val ds = MemoryPrefs()
        ds.updateData { it.toMutablePreferences().also { p -> p[androidx.datastore.preferences.core.stringPreferencesKey("geofences")] = "{not json" } }
        assertTrue(DataStoreGeofenceStore(ds).geofences.first().isEmpty())
    }

    @Test fun signalsAreOnByDefaultAndPersistTheSwitch() = runBlocking {
        val ds = MemoryPrefs()
        val s = DataStoreSignalSettings(ds)
        assertTrue(s.enabled.first())
        s.setEnabled(false)
        assertFalse(DataStoreSignalSettings(ds).enabled.first())
        s.setEnabled(true)
        assertTrue(s.enabled.first())
    }
}
