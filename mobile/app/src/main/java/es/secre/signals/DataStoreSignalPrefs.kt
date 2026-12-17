package es.secre.signals

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import es.secre.core.api.SecreJson
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.SerializationException
import kotlinx.serialization.builtins.ListSerializer

/** Geofences persisted on the phone only (a JSON list in Preferences DataStore); the Pi never receives them. */
class DataStoreGeofenceStore(private val store: DataStore<Preferences>) : GeofenceStore {
    private val serializer = ListSerializer(Geofence.serializer())

    override val geofences: Flow<List<Geofence>> = store.data.map { decode(it[KEY]) }

    override suspend fun save(geofence: Geofence, replacing: String?) {
        store.edit { prefs ->
            val kept = decode(prefs[KEY]).filter { it.place != geofence.place && it.place != replacing }
            prefs[KEY] = SecreJson.encodeToString(serializer, kept + geofence)
        }
    }

    override suspend fun delete(place: String) {
        store.edit { prefs ->
            prefs[KEY] = SecreJson.encodeToString(serializer, decode(prefs[KEY]).filter { it.place != place })
        }
    }

    // A damaged value reads as "no geofences" rather than crashing Ajustes.
    private fun decode(raw: String?): List<Geofence> =
        if (raw == null) emptyList() else try {
            SecreJson.decodeFromString(serializer, raw)
        } catch (_: SerializationException) {
            emptyList()
        }

    private companion object {
        val KEY = stringPreferencesKey("geofences")
    }
}

/** The master switch of background signals; on by default. */
class DataStoreSignalSettings(private val store: DataStore<Preferences>) : SignalSettings {
    override val enabled: Flow<Boolean> = store.data.map { it[KEY] ?: true }

    override suspend fun setEnabled(enabled: Boolean) {
        store.edit { it[KEY] = enabled }
    }

    private companion object {
        val KEY = booleanPreferencesKey("signals_enabled")
    }
}
