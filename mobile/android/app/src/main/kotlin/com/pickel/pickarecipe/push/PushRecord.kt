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
 * which stands for the account), how it arrives, and the RFC 8291 keys that open it.
 * [endpoint] is null while a UnifiedPush distributor has not answered yet.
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
) {
    /** Throws GeneralSecurityException or IllegalArgumentException when the stored keys don't parse. */
    fun keys(): PushKeys = PushKeys.restore(fromBase64Url(privateKey), fromBase64Url(publicKey), fromBase64Url(auth))

    /** True when this subscription belongs to the session signed in now. */
    fun belongsTo(server: String?, profile: String?): Boolean = server != null && this.server == server && this.profile == profile

    companion object {
        fun of(server: String, profile: String?, transport: PushTransport, keys: PushKeys, lang: String) = PushRecord(
            server = server,
            profile = profile,
            transport = transport,
            privateKey = base64Url(keys.privateKeyPkcs8()),
            publicKey = keys.p256dh,
            auth = keys.authSecret,
            lang = lang,
        )
    }
}

/** Where the record lives; [EncryptedPushStore] in the app. Both throw IOException on a disk failure. */
interface PushStore {
    suspend fun read(): PushRecord?

    suspend fun write(record: PushRecord?)
}

/** `files/datastore/push.pb`, sealed with its own AndroidKeyStore key, never backed up. */
class EncryptedPushStore(private val record: EncryptedRecord<PushRecord>) : PushStore {
    override suspend fun read(): PushRecord? = (record.read() as? StoreRead.Found)?.value

    override suspend fun write(record: PushRecord?) =
        this.record.update { if (record == null) StoreRead.Empty else StoreRead.Found(record) }

    companion object {
        private const val FILE = "push.pb"
        private const val ALIAS = "push_record_key"

        fun create(context: Context, scope: CoroutineScope) = create(context.dataStoreFile(FILE), AndroidKeyCipher(KeystoreSlot(ALIAS)), scope)

        fun create(file: File, cipher: AndroidKeyCipher, scope: CoroutineScope) =
            EncryptedPushStore(EncryptedRecord(file, cipher, PushRecord.serializer(), scope))
    }
}
