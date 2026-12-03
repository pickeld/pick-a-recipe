package com.pickel.pickarecipe.auth

import java.io.IOException

/** In-memory stores with switchable disk failures. */
class MemorySessions(@Volatile var value: Session? = null) : SessionPersistence {
    @Volatile var nextRead: StoreRead<Session>? = null
    @Volatile var failWrites = false
    @Volatile var failClears = false

    override suspend fun read(): StoreRead<Session> =
        nextRead?.also { nextRead = null } ?: value?.let { StoreRead.Found(it) } ?: StoreRead.Empty

    override suspend fun write(session: Session) {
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

    override suspend fun read(): StoreRead<PendingSignIn> =
        nextRead?.also { nextRead = null } ?: value?.let { StoreRead.Found(it) } ?: StoreRead.Empty

    override suspend fun save(pending: PendingSignIn) {
        value = pending
    }

    override suspend fun clear() {
        value = null
    }

    override suspend fun takeIfMatch(server: String, state: String, nowMillis: Long): PendingSignIn? {
        val current = value?.takeIf { it.server == server && it.state == state } ?: return null
        value = null
        return current.takeUnless { it.isExpiredAt(nowMillis) }
    }

    override suspend fun clearIf(state: String): Boolean = (value?.state == state).also { if (it) value = null }
}
