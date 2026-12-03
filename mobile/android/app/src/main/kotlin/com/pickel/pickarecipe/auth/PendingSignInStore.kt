package com.pickel.pickarecipe.auth

import android.content.Context
import androidx.datastore.dataStoreFile
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

const val PENDING_FILE = "pending-sign-in.pb"
internal const val PENDING_ALIAS = "pickarecipe.pending-sign-in.v1"

/** How long a browser sign-in may take before its callback is refused. */
const val PENDING_LIFETIME_MILLIS = 10 * 60 * 1000L

/** Also true for a record from the future, so a clock set back can't keep one alive. */
fun PendingSignIn.isExpiredAt(nowMillis: Long): Boolean {
    val age = nowMillis - createdAtMillis
    return age < 0 || age >= PENDING_LIFETIME_MILLIS
}

@Serializable
private class PendingRecord(
    val server: String,
    val state: String,
    val verifier: String,
    @SerialName("created_at") val createdAtMillis: Long,
) {
    init {
        require(server.isNotEmpty() && state.isNotEmpty() && verifier.isNotEmpty())
    }

    fun toPending() = PendingSignIn(server, state, verifier, createdAtMillis)
}

/**
 * The browser sign-in in progress, kept across process death: Android may kill
 * the app while the browser is in front. One record, written whole, so a
 * verifier is never stored without the state and server it belongs to.
 */
class PendingSignInStore private constructor(private val record: EncryptedRecord<PendingRecord>) : PendingPersistence {
    override suspend fun read(): StoreRead<PendingSignIn> = when (val read = record.read()) {
        is StoreRead.Found -> StoreRead.Found(read.value.toPending())
        StoreRead.Empty -> StoreRead.Empty
        StoreRead.Recovered -> StoreRead.Recovered
    }

    override suspend fun save(pending: PendingSignIn) {
        record.update {
            StoreRead.Found(PendingRecord(pending.server, pending.state, pending.verifier, pending.createdAtMillis))
        }
    }

    override suspend fun clear() {
        record.update { StoreRead.Empty }
    }

    override suspend fun takeIfMatch(server: String, state: String, nowMillis: Long): PendingSignIn? {
        var taken: PendingSignIn? = null
        record.update { current ->
            taken = null
            val pending = (current as? StoreRead.Found)?.value?.toPending()
            if (pending == null || pending.server != server || pending.state != state) {
                current
            } else {
                taken = pending.takeUnless { it.isExpiredAt(nowMillis) }
                StoreRead.Empty
            }
        }
        return taken
    }

    override suspend fun clearIf(state: String): Boolean {
        var cleared = false
        record.update { current ->
            cleared = false
            if ((current as? StoreRead.Found)?.value?.state == state) {
                cleared = true
                StoreRead.Empty
            } else {
                current
            }
        }
        return cleared
    }

    companion object {
        fun create(context: Context, scope: CoroutineScope) =
            create(context.dataStoreFile(PENDING_FILE), AndroidKeyCipher(KeystoreSlot(PENDING_ALIAS)), scope)

        fun create(file: File, cipher: AndroidKeyCipher, scope: CoroutineScope) =
            PendingSignInStore(EncryptedRecord(file, cipher, PendingRecord.serializer(), scope))
    }
}
