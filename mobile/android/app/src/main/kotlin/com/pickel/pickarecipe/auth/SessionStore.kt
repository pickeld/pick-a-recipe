package com.pickel.pickarecipe.auth

import android.annotation.SuppressLint
import android.content.Context
import androidx.datastore.dataStoreFile
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

const val SESSION_FILE = "session.pb"
internal const val SESSION_ALIAS = "pickarecipe.session.v1"

/** Not a data class, so it has no generated toString to print the tokens. */
@Serializable
private class SessionRecord(
    val server: String,
    @SerialName("access_token") val accessToken: String,
    @SerialName("refresh_token") val refreshToken: String,
    @SerialName("account_id") val accountId: String? = null,
    @SerialName("web_profile") val profile: String? = null,
) {
    init {
        // A lone access token can't be renewed; a lone refresh token is a torn write.
        require(server.isNotEmpty() && accessToken.isNotEmpty() && refreshToken.isNotEmpty())
    }
}

/** The signed-in session, encrypted at rest. One instance per file per process. */
class SessionStore private constructor(private val record: EncryptedRecord<SessionRecord>) : SessionPersistence {
    override suspend fun read(): StoreRead<Session> = when (val read = record.read()) {
        is StoreRead.Found -> read.value.let {
            StoreRead.Found(Session(it.server, TokenPair(it.accessToken, it.refreshToken, it.accountId), it.profile))
        }
        StoreRead.Empty -> StoreRead.Empty
        StoreRead.Recovered -> StoreRead.Recovered
    }

    override suspend fun write(session: Session) {
        record.update {
            val pair = session.pair
            StoreRead.Found(SessionRecord(session.server, pair.accessToken, pair.refreshToken, pair.accountId, session.profile))
        }
    }

    override suspend fun clear() {
        record.update { StoreRead.Empty }
    }

    companion object {
        fun create(context: Context, scope: CoroutineScope) =
            create(context.dataStoreFile(SESSION_FILE), AndroidKeyCipher(KeystoreSlot(SESSION_ALIAS)), scope)

        fun create(file: File, cipher: AndroidKeyCipher, scope: CoroutineScope) =
            SessionStore(EncryptedRecord(file, cipher, SessionRecord.serializer(), scope))
    }
}

/** [SignOutNote] in SharedPreferences, committed off the main thread. */
class PrefsSignOutNote(context: Context) : SignOutNote {
    private val app = context.applicationContext
    private val prefs by lazy { app.getSharedPreferences("sign_out", Context.MODE_PRIVATE) }
    private val changes = Mutex()

    override suspend fun read(): Set<String> = withContext(Dispatchers.IO) { prefs.getStringSet(KEY, null).orEmpty().toSet() }

    override suspend fun add(profile: String) = change { it + profile }

    override suspend fun remove(profiles: Set<String>) = change { it - profiles }

    override suspend fun pendingFenced(): Boolean = withContext(Dispatchers.IO) { prefs.getBoolean(FENCE_KEY, false) }

    @SuppressLint("UseKtx") // The KTX edit drops commit()'s result.
    override suspend fun setPendingFenced(fenced: Boolean) = changes.withLock {
        withContext(Dispatchers.IO) {
            if (!prefs.edit().putBoolean(FENCE_KEY, fenced).commit()) throw IOException("pending fence not stored")
        }
    }

    @SuppressLint("UseKtx") // The KTX edit drops commit()'s result.
    private suspend fun change(edit: (Set<String>) -> Set<String>) = changes.withLock {
        withContext(Dispatchers.IO) {
            val next = edit(prefs.getStringSet(KEY, null).orEmpty().toSet())
            if (!prefs.edit().putStringSet(KEY, next).commit()) throw IOException("sign-out note not stored")
        }
    }

    private companion object {
        const val KEY = "profiles"
        const val FENCE_KEY = "pending_fenced"
    }
}
