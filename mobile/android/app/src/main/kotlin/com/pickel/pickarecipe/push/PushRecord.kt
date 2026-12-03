package com.pickel.pickarecipe.push

import android.content.Context
import androidx.datastore.dataStoreFile
import com.pickel.pickarecipe.auth.AndroidKeyCipher
import com.pickel.pickarecipe.auth.EncryptedRecord
import com.pickel.pickarecipe.auth.KeystoreSlot
import com.pickel.pickarecipe.auth.StoreRead
import java.io.File
import kotlinx.coroutines.CoroutineScope
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/** How pushes reach this device. */
@Serializable
enum class PushTransport {
    /** FCM, through the push relay's `/push/<id>` endpoint. */
    @SerialName("fcm") Fcm,

    /** A UnifiedPush distributor's own Web Push endpoint, which the server sends to directly. */
    @SerialName("unifiedpush") UnifiedPush,
}

/**
 * This device's one subscription: whose it is ([server] and the session's WebView [profile],
 * which stands for the account, plus the server's [account] id), how it arrives, and the
 * RFC 8291 keys that open it. [endpoint] is null while a UnifiedPush distributor has not
 * answered yet. Until [confirmed], the server may or may not have the row: it is stored
 * before the server is asked, so a lost answer is never forgotten.
 */
@Serializable
data class PushRecord(
    val server: String,
    val profile: String? = null,
    val transport: PushTransport,
    val endpoint: String? = null,
    @SerialName("private_key") val privateKey: String,
    @SerialName("public_key") val publicKey: String,
    val auth: String,
    val lang: String = "en",
    val account: String? = null,
    val confirmed: Boolean = true,
) {
    /** Throws GeneralSecurityException or IllegalArgumentException when the stored keys don't parse. */
    fun keys(): PushKeys = PushKeys.restore(fromBase64Url(privateKey), fromBase64Url(publicKey), fromBase64Url(auth))

    /** True when this subscription belongs to the session signed in now. */
    fun belongsTo(server: String?, profile: String?): Boolean = server != null && this.server == server && this.profile == profile

    companion object {
        fun of(owner: PushOwner, server: String, transport: PushTransport, keys: PushKeys, lang: String) = PushRecord(
            server = server,
            profile = owner.profile,
            transport = transport,
            privateKey = base64Url(keys.privateKeyPkcs8()),
            publicKey = keys.p256dh,
            auth = keys.authSecret,
            lang = lang,
            account = owner.account,
            confirmed = false,
        )
    }
}

/**
 * A server row this device gave up on but could not delete yet (offline, or a lost answer).
 * Only a session of the same account on [server] can delete it, so it waits for one.
 */
@Serializable
data class PendingDelete(val server: String, val endpoint: String, val profile: String? = null, val account: String? = null) {
    fun ownedBy(owner: PushOwner): Boolean = server == owner.server &&
        ((account != null && account == owner.account) || (profile != null && profile == owner.profile))
}

/** Everything stored: the subscription, if any, and the deletes still owed to servers. */
@Serializable
data class PushState(val record: PushRecord? = null, val pending: List<PendingDelete> = emptyList())

/** Where the state lives; [EncryptedPushStore] in the app. Both throw IOException on a disk failure. */
interface PushStore {
    suspend fun read(): PushState

    suspend fun write(state: PushState)
}

/** `files/datastore/push.pb`, sealed with its own AndroidKeyStore key, never backed up. */
class EncryptedPushStore(private val record: EncryptedRecord<PushState>) : PushStore {
    override suspend fun read(): PushState = (record.read() as? StoreRead.Found)?.value ?: PushState()

    override suspend fun write(state: PushState) =
        record.update { if (state == PushState()) StoreRead.Empty else StoreRead.Found(state) }

    companion object {
        private const val FILE = "push.pb"
        private const val ALIAS = "push_record_key"

        fun create(context: Context, scope: CoroutineScope) = create(context.dataStoreFile(FILE), AndroidKeyCipher(KeystoreSlot(ALIAS)), scope)

        fun create(file: File, cipher: AndroidKeyCipher, scope: CoroutineScope) =
            EncryptedPushStore(EncryptedRecord(file, cipher, PushState.serializer(), scope))
    }
}
