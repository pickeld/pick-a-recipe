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

    /** Holds the next [takeIfMatch], before it takes the record. */
    @Volatile var holdNextTake: Hold? = null

    /** Holds the next [read], before it reads. */
    @Volatile var holdNextRead: Hold? = null

    /** Holds the next [clear], before it fails or lands. */
    @Volatile var holdNextClear: Hold? = null

    override suspend fun read(): StoreRead<PendingSignIn> {
        holdNextRead?.also { holdNextRead = null }?.pass()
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
        val current = value?.takeIf { it.server == server && it.state == state } ?: return null
        value = null
        return current.takeUnless { it.isExpiredAt(nowMillis) }
    }

    override suspend fun clearIf(state: String): Boolean = (value?.state == state).also { if (it) value = null }
}
