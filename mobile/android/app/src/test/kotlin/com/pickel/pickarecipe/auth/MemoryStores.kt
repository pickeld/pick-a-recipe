package com.pickel.pickarecipe.auth

import java.io.IOException
import kotlinx.coroutines.CompletableDeferred

/** Holds one call: it completes [entered], then waits for [release]. */
class Hold {
    val entered = CompletableDeferred<Unit>()
    val release = CompletableDeferred<Unit>()

    suspend fun pass() {
        entered.complete(Unit)
        release.await()
    }
}

/** In-memory stores with switchable disk failures. */
class MemorySessions(@Volatile var value: Session? = null) : SessionPersistence {
    @Volatile var nextRead: StoreRead<Session>? = null
    @Volatile var failWrites = false
    @Volatile var failClears = false

    /** Holds the next write, before it fails or lands. */
    @Volatile var holdNextWrite: Hold? = null

    override suspend fun read(): StoreRead<Session> =
        nextRead?.also { nextRead = null } ?: value?.let { StoreRead.Found(it) } ?: StoreRead.Empty

    override suspend fun write(session: Session) {
        holdNextWrite?.also { holdNextWrite = null }?.pass()
        if (failWrites) throw IOException("disk full")
        value = session
    }

    override suspend fun clear() {
        if (failClears) throw IOException("disk full")
        value = null
    }
}

class MemoryPending(@Volatile var value: PendingSignIn? = null) : PendingPersistence {
    @Volatile var nextRead: StoreRead<PendingSignIn>? = null
    @Volatile var failClears = false

    /** The next [read] throws, as a busy keystore or a failed disk read would. */
    @Volatile var failNextRead = false

    /** The next [takeIfMatch] throws before it takes anything. */
    @Volatile var failNextTake = false

    /** Holds the next [takeIfMatch], before it takes the record. */
    @Volatile var holdNextTake: Hold? = null

    /** Holds the next [read], before it reads. */
    @Volatile var holdNextRead: Hold? = null

    /** Holds the next [clear], before it fails or lands. */
    @Volatile var holdNextClear: Hold? = null

    override suspend fun read(): StoreRead<PendingSignIn> {
        holdNextRead?.also { holdNextRead = null }?.pass()
        if (failNextRead) {
            failNextRead = false
            throw IOException("keystore busy")
        }
        return nextRead?.also { nextRead = null } ?: value?.let { StoreRead.Found(it) } ?: StoreRead.Empty
    }

    override suspend fun save(pending: PendingSignIn) {
        value = pending
    }

    override suspend fun clear() {
        holdNextClear?.also { holdNextClear = null }?.pass()
        if (failClears) throw IOException("disk full")
        value = null
    }

    override suspend fun takeIfMatch(server: String, state: String, nowMillis: Long): PendingSignIn? {
        holdNextTake?.also { holdNextTake = null }?.pass()
        if (failNextTake) {
            failNextTake = false
            throw IOException("keystore busy")
        }
        val current = value?.takeIf { it.server == server && it.state == state } ?: return null
        value = null
        return current.takeUnless { it.isExpiredAt(nowMillis) }
    }

    override suspend fun clearIf(state: String): Boolean = (value?.state == state).also { if (it) value = null }
}

/** A [SignOutNote] whose value survives a new [SessionManager], as the disk would. */
class MemorySignOutNote(@Volatile var value: Set<String> = emptySet()) : SignOutNote {
    @Volatile var fenced = false
    @Volatile var failFenceWrites = false

    override suspend fun read() = value

    override suspend fun pendingFenced() = fenced

    override suspend fun setPendingFenced(fenced: Boolean) {
        if (failFenceWrites) throw IOException("fence not stored")
        this.fenced = fenced
    }

    override suspend fun add(profile: String) {
        value = value + profile
    }

    override suspend fun remove(profiles: Set<String>) {
        value = value - profiles
    }
}

/** [SessionProfiles] that numbers its profiles and records retirements; [storeFails] refuses every write. */
class MemoryProfiles : SessionProfiles {
    val accounts = mutableMapOf<String, String>()
    val retired = linkedSetOf<String>()
    var storedRetired = emptySet<String>()
    var storeFails = false
    private var next = 0

    override suspend fun profileFor(server: String, accountId: String?): String {
        val fresh = { "p_${next++}" }
        return if (accountId == null) fresh() else accounts.getOrPut("$server\n$accountId", fresh)
    }

    override fun retire(profile: String) {
        retired += profile
        accounts.values.removeAll { it == profile }
    }

    override suspend fun stored(): Boolean {
        if (storeFails) return false
        storedRetired = retired.toSet()
        return true
    }
}
