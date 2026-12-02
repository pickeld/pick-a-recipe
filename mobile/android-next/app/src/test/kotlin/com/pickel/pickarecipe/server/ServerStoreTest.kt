package com.pickel.pickarecipe.server

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.emptyPreferences
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ServerStoreTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val scope = CoroutineScope(Dispatchers.IO + SupervisorJob())
    private val store by lazy {
        ServerStore(PreferenceDataStoreFactory.create(scope = scope) { File(folder.root, "server.preferences_pb") })
    }

    @After
    fun tearDown() = scope.cancel()

    @Test
    fun roundTripsAndClears() = runBlocking {
        assertNull(store.read())
        store.save("https://recipes.example.com")
        assertEquals("https://recipes.example.com", store.read())
        store.clear()
        assertNull(store.read())
    }

    @Test
    fun treatsAnEmptyValueAsNone() = runBlocking {
        store.save("")
        assertNull(store.read())
    }

    @Test
    fun replacesACorruptFileWithAnEmptyStore() = runBlocking {
        val file = File(folder.root, "corrupt.preferences_pb").apply { writeBytes(byteArrayOf(0x0a, 0x7f, 0x01, 0x02)) }
        val corrupt = ServerStore(
            PreferenceDataStoreFactory.create(corruptionHandler = serverCorruptionHandler(), scope = scope) { file },
        )
        assertNull(corrupt.read())
        corrupt.save("https://recipes.example.com")
        assertEquals("https://recipes.example.com", corrupt.read())
    }

    @Test
    fun reportsAWriteFailure() {
        val failing = object : DataStore<Preferences> {
            override val data = flowOf(emptyPreferences())

            override suspend fun updateData(transform: suspend (t: Preferences) -> Preferences): Preferences =
                throw IOException("disk full")
        }
        assertThrows(IOException::class.java) { runBlocking { ServerStore(failing).save("https://example.com") } }
    }
}
