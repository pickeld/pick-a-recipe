package com.pickel.pickarecipe.server

import android.annotation.SuppressLint
import android.content.Context
import android.util.Log
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext

/** The server address the replaced Flutter app saved, taken over once after the upgrade. */
interface LegacyImport {
    /** At most once per install, before startup reads the saved server. Never throws. */
    suspend fun runOnce()

    /** True from an import until [clearNote]: sign-in says the user has to sign in again. */
    suspend fun notePending(): Boolean

    suspend fun clearNote()

    object None : LegacyImport {
        override suspend fun runOnce() = Unit

        override suspend fun notePending() = false

        override suspend fun clearNote() = Unit
    }
}

/** The Flutter app's flutter_secure_storage data. Blocking; called off the main thread. */
interface FlutterLegacyStore {
    /** The decrypted `server.base_url`, or null when absent. May throw on keystore or cipher errors. */
    fun readServerUrl(): String?

    /** Deletes everything the plugin stored, tokens included. May throw. */
    fun wipe()
}

/** Whether the import ran, and whether its note is still to show. Blocking. */
interface ImportLedger {
    fun attempted(): Boolean

    fun markAttempted(note: Boolean)

    fun note(): Boolean

    fun clearNote()
}

/**
 * Imports the Flutter app's server only into an empty [store], through
 * [normaliseServerUrl], then wipes the Flutter data whatever happened. Never
 * reads or keeps the Flutter tokens; never logs the address.
 */
class FlutterServerImport(
    private val store: ServerStore,
    private val legacy: FlutterLegacyStore,
    private val ledger: ImportLedger,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) : LegacyImport {
    private val lock = Mutex()

    override suspend fun runOnce() = lock.withLock {
        withContext(io) {
            if (safely { ledger.attempted() } != false) return@withContext
            // Our own store unreadable: try again next launch rather than wipe what we could not compare.
            val empty = safely { store.read() == null } ?: return@withContext
            val url = if (empty) safely { legacy.readServerUrl() }?.let(::normaliseServerUrl) else null
            // Save, wipe and record as one step: a cancel in between would keep the server but lose the note.
            val imported = withContext(NonCancellable) {
                val saved = url != null && safely { store.save(url) } != null
                safely { legacy.wipe() }
                safely { ledger.markAttempted(note = saved) }
                saved
            }
            Log.i(TAG, if (imported) "Imported the previous app's server" else "No server imported from the previous app")
        }
    }

    override suspend fun notePending() = withContext(io) { safely { ledger.note() } == true }

    override suspend fun clearNote() = withContext(io) { safely { ledger.clearNote() } ?: Unit }

    private suspend fun <T> safely(work: suspend () -> T): T? = try {
        work()
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        // The class only: a message could carry stored data.
        Log.w(TAG, "Previous app's data: ${e.javaClass.simpleName}")
        null
    }

    private companion object {
        const val TAG = "FlutterImport"
    }
}

/** [ImportLedger] in SharedPreferences, committed. */
class PrefsImportLedger(context: Context) : ImportLedger {
    private val prefs by lazy { context.applicationContext.getSharedPreferences("flutter_import", Context.MODE_PRIVATE) }

    override fun attempted() = prefs.getBoolean(ATTEMPTED, false)

    @SuppressLint("UseKtx") // The KTX edit drops commit()'s result.
    override fun markAttempted(note: Boolean) {
        if (!prefs.edit().putBoolean(ATTEMPTED, true).putBoolean(NOTE, note).commit()) throw IOException("not stored")
    }

    override fun note() = prefs.getBoolean(NOTE, false)

    @SuppressLint("UseKtx")
    override fun clearNote() {
        if (!prefs.edit().putBoolean(NOTE, false).commit()) throw IOException("not stored")
    }

    private companion object {
        const val ATTEMPTED = "attempted"
        const val NOTE = "note"
    }
}
