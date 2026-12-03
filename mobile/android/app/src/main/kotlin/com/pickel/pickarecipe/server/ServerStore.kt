package com.pickel.pickarecipe.server

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.first

/** A file that can't be read as preferences is replaced with an empty one, which opens the picker. */
fun serverCorruptionHandler() = ReplaceFileCorruptionHandler { emptyPreferences() }

val Context.serverDataStore: DataStore<Preferences> by preferencesDataStore(
    "server",
    corruptionHandler = serverCorruptionHandler(),
)

/** The last server address that passed the handshake. Never holds credentials. */
class ServerStore(private val dataStore: DataStore<Preferences>) {
    suspend fun read(): String? = dataStore.data.first()[KEY]?.takeIf { it.isNotEmpty() }

    suspend fun save(baseUrl: String) {
        dataStore.edit { it[KEY] = baseUrl }
    }

    suspend fun clear() {
        dataStore.edit { it.remove(KEY) }
    }

    private companion object {
        val KEY = stringPreferencesKey("server.base_url")
    }
}
