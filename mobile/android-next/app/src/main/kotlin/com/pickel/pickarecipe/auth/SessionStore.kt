package com.pickel.pickarecipe.auth

import android.content.Context
import androidx.datastore.dataStoreFile
import java.io.File
import kotlinx.coroutines.CoroutineScope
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
) {
    init {
        // A lone access token can't be renewed; a lone refresh token is a torn write.
        require(server.isNotEmpty() && accessToken.isNotEmpty() && refreshToken.isNotEmpty())
    }
}

/** The signed-in session, encrypted at rest. One instance per file per process. */
class SessionStore private constructor(private val record: EncryptedRecord<SessionRecord>) : SessionPersistence {
    override suspend fun read(): StoreRead<Session> = when (val read = record.read()) {
        is StoreRead.Found -> StoreRead.Found(Session(read.value.server, TokenPair(read.value.accessToken, read.value.refreshToken)))
        StoreRead.Empty -> StoreRead.Empty
        StoreRead.Recovered -> StoreRead.Recovered
    }

    override suspend fun write(session: Session) {
        record.update { StoreRead.Found(SessionRecord(session.server, session.pair.accessToken, session.pair.refreshToken)) }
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
