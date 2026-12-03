package com.pickel.pickarecipe.auth

import androidx.datastore.core.CorruptionException
import androidx.datastore.core.DataStoreFactory
import androidx.datastore.core.Serializer
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.security.GeneralSecurityException
import java.security.ProviderException
import java.util.concurrent.atomic.AtomicBoolean
import javax.crypto.AEADBadTagException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.Json

private const val RETRY_DELAY_MILLIS = 100L

/**
 * One encrypted record per file: a version byte, the GCM IV, then ciphertext
 * and tag, with the file name as associated data so a record can't be moved
 * to another file. An empty file is no record.
 *
 * A record that fails its GCM tag (changed, moved, or sealed with a key that
 * is gone) or doesn't parse is a [CorruptionException], which the handler
 * replaces with [StoreRead.Recovered], written as an empty file. Any other
 * keystore or cipher failure is tried again before it counts, and the key is
 * kept: [seal] replaces a key only when it can't encrypt and there is no
 * record to lose. Disk errors propagate.
 */
class EncryptedRecordSerializer<T>(
    private val fileName: String,
    private val cipher: AndroidKeyCipher,
    private val payload: KSerializer<T>,
) : Serializer<StoreRead<T>> {
    private val aad = fileName.encodeToByteArray()

    /** Whether the last read opened a record. DataStore reads the file before every update. */
    @Volatile private var holdsRecord = false

    private val recovered = AtomicBoolean(false)

    override val defaultValue: StoreRead<T> = StoreRead.Empty

    override suspend fun readFrom(input: InputStream): StoreRead<T> {
        holdsRecord = false
        val envelope = input.readBytes()
        if (envelope.isEmpty()) return StoreRead.Empty
        // Neither message carries the cause: a parser error can quote the plaintext.
        val plaintext = open(envelope) ?: throw CorruptionException("$fileName cannot be opened")
        val value = try {
            json.decodeFromString(payload, plaintext.decodeToString())
        } catch (e: IllegalArgumentException) {
            throw CorruptionException("$fileName holds no valid record")
        }
        holdsRecord = true
        return StoreRead.Found(value)
    }

    override suspend fun writeTo(t: StoreRead<T>, output: OutputStream) {
        recovered.set(t == StoreRead.Recovered)
        if (t is StoreRead.Found) output.write(seal(json.encodeToString(payload, t.value).encodeToByteArray()))
    }

    /** True once after the handler's reset reached the disk, until the next write. */
    fun takeRecovered(): Boolean = recovered.getAndSet(false)

    suspend fun seal(plaintext: ByteArray): ByteArray {
        val sealed = try {
            retryOnce { cipher.encrypt(plaintext, aad) }
        } catch (e: GeneralSecurityException) {
            sealWithNewKey(plaintext, e)
        } catch (e: ProviderException) {
            sealWithNewKey(plaintext, e)
        }
        check(sealed.iv.size == AndroidKeyCipher.IV_BYTES)
        return byteArrayOf(VERSION) + sealed.iv + sealed.ciphertext
    }

    fun corruptionHandler() = ReplaceFileCorruptionHandler<StoreRead<T>> { StoreRead.Recovered }

    private suspend fun open(envelope: ByteArray): ByteArray? {
        if (envelope.size < HEADER_BYTES + TAG_BYTES || envelope[0] != VERSION) return null
        val iv = envelope.copyOfRange(1, HEADER_BYTES)
        val ciphertext = envelope.copyOfRange(HEADER_BYTES, envelope.size)
        return try {
            retryOnce { cipher.decrypt(iv, ciphertext, aad) }
        } catch (e: GeneralSecurityException) {
            null
        } catch (e: ProviderException) {
            null
        }
    }

    /**
     * The key that just opened the record on disk is failing for now, not for
     * good: keep both and report a disk error the caller can retry. With no
     * record to lose, a key that can't encrypt is replaced and tried once.
     */
    private fun sealWithNewKey(plaintext: ByteArray, cause: Exception): AndroidKeyCipher.Sealed {
        if (holdsRecord) throw IOException("cannot encrypt $fileName", cause)
        cipher.resetAlias()
        return try {
            cipher.encrypt(plaintext, aad)
        } catch (e: GeneralSecurityException) {
            throw IOException("cannot encrypt $fileName", e)
        } catch (e: ProviderException) {
            throw IOException("cannot encrypt $fileName", e)
        }
    }

    private companion object {
        const val VERSION: Byte = 1
        const val HEADER_BYTES = 1 + AndroidKeyCipher.IV_BYTES
        const val TAG_BYTES = AndroidKeyCipher.TAG_BITS / 8
        val json = Json { ignoreUnknownKeys = true }
    }
}

/**
 * [operation], and once more after a pause if the keystore or cipher fails.
 * On API 29-36 a busy keystore looks like a broken key: keystore1 throws
 * ProviderException, and keystore2 retries once after 50 ms, then reports an
 * unrecoverable or invalid key. A bad GCM tag is an answer, not a failure.
 */
private suspend fun <R> retryOnce(operation: () -> R): R = try {
    operation()
} catch (e: AEADBadTagException) {
    throw e
} catch (e: GeneralSecurityException) {
    delay(RETRY_DELAY_MILLIS)
    operation()
} catch (e: ProviderException) {
    delay(RETRY_DELAY_MILLIS)
    operation()
}

/** One record file and its DataStore. One instance per file per process. */
class EncryptedRecord<T>(file: File, cipher: AndroidKeyCipher, payload: KSerializer<T>, scope: CoroutineScope) {
    private val serializer = EncryptedRecordSerializer(file.name, cipher, payload)
    private val data = DataStoreFactory.create(serializer, serializer.corruptionHandler(), scope = scope) { file }

    /**
     * DataStore keeps a reset in memory until the next write, so a reset is
     * read as [StoreRead.Recovered] once and as [StoreRead.Empty] after that.
     */
    suspend fun read(): StoreRead<T> = when (val read = data.data.first()) {
        StoreRead.Recovered -> if (serializer.takeRecovered()) read else StoreRead.Empty
        else -> read
    }

    suspend fun update(transform: (StoreRead<T>) -> StoreRead<T>) {
        data.updateData { transform(it) }
    }
}
