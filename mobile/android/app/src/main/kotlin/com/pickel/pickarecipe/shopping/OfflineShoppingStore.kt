package com.pickel.pickarecipe.shopping

import java.io.File
import java.io.IOException
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException

/**
 * The last shopping list fetched for [server] and [accountId], for a cold start
 * without network. [accountId] is `/api/mobile/me`'s, null from a server older
 * than P2-12. [verified] is false once the session ended by expiry: whoever
 * signs in next may be another account, and until a fetch proves otherwise the
 * copy is not shown. [toggles] are the check-offs made offline, not yet on the server.
 */
@Serializable
data class StoredShopping(
    val server: String,
    @SerialName("account_id") val accountId: String? = null,
    val verified: Boolean = true,
    @SerialName("fetched_at") val fetchedAtMillis: Long,
    val list: ShoppingList,
    val toggles: List<QueuedToggle> = emptyList(),
) {
    /** The list as the user left it: the fetched copy with the queued check-offs applied. */
    val shown: ShoppingList get() = list.withToggles(toggles)
}

/** A check-off made offline, stamped [clientTs] when it was made, for the server's last-write-wins. */
@Serializable
data class QueuedToggle(val id: Long, val checked: Boolean, @SerialName("client_ts") val clientTs: String)

/** Last write wins per item: a newer tap replaces the queued one for the same item. */
fun List<QueuedToggle>.with(toggle: QueuedToggle): List<QueuedToggle> = filterNot { it.id == toggle.id } + toggle

/** One small app-private file; not in any backup (data_extraction_rules.xml lists what is). */
interface ShoppingFile {
    fun read(): String?

    fun write(text: String)

    fun delete()
}

/** Writes a sibling `.tmp`, then renames it over [file], so a crash leaves the old copy or the new one. */
class AppPrivateFile(private val file: File) : ShoppingFile {
    override fun read(): String? = if (file.isFile) file.readText() else null

    override fun write(text: String) {
        file.parentFile?.mkdirs()
        val tmp = File(file.path + ".tmp")
        tmp.writeText(text)
        if (!tmp.renameTo(file)) throw IOException("could not replace ${file.name}")
    }

    override fun delete() {
        if (file.exists() && !file.delete()) throw IOException("could not delete ${file.name}")
    }
}

/**
 * The offline copy of one server and account's list. Every change runs under
 * one lock; [wipe] and [markUnverified] bump [epoch], so a fetch that started
 * before them never saves after them. A file that can't be read is deleted
 * and reads as none.
 */
class OfflineShoppingStore(
    private val file: ShoppingFile,
    private val io: CoroutineDispatcher = Dispatchers.IO,
) {
    private val lock = Mutex()

    @Volatile
    var epoch = 0L
        private set

    suspend fun read(): StoredShopping? = lock.withLock { load() }

    /** The copy to show for [server]: only a verified one of that server. */
    suspend fun forServer(server: String): StoredShopping? = read()?.takeIf { it.server == server && it.verified }

    /**
     * Replaces the record with what [change] returns for it, null deleting it; false if [since] is
     * no longer the epoch. Returning the record unchanged writes nothing. Throws IOException when
     * the write fails, leaving the file as it was.
     */
    suspend fun edit(since: Long = epoch, change: (StoredShopping?) -> StoredShopping?): Boolean = lock.withLock {
        if (since != epoch) return@withLock false
        val current = load()
        val next = change(current)
        if (next != current) store(next)
        true
    }

    /** A user sign-out or a server switch: the account's copy goes. */
    suspend fun wipe() = lock.withLock {
        epoch++
        store(null)
    }

    /** The session expired: kept for the same account's return, but hidden until a fetch proves the account. */
    suspend fun markUnverified() = lock.withLock {
        epoch++
        load()?.takeIf { it.verified }?.let { store(it.copy(verified = false)) }
    }

    private suspend fun load(): StoredShopping? = withContext(io) {
        val text = try {
            file.read()
        } catch (e: IOException) {
            null
        } ?: return@withContext null
        try {
            shoppingJson.decodeFromString(StoredShopping.serializer(), text)
        } catch (e: SerializationException) {
            runCatching { file.delete() }
            null
        } catch (e: IllegalArgumentException) {
            runCatching { file.delete() }
            null
        }
    }

    private suspend fun store(record: StoredShopping?) = withContext(io) {
        if (record == null) file.delete() else file.write(shoppingJson.encodeToString(StoredShopping.serializer(), record))
    }
}
