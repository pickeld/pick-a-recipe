package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.auth.SessionManager
import java.io.IOException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import okhttp3.OkHttpClient

/**
 * [SessionAccess] over the process's [SessionManager]. [client] is AppGraph's
 * authorized client; [WebSessionHandoff] derives its own from it with
 * `newBuilder()`, so a mint shares the app's refresh flight.
 */
class SessionManagerAccess(
    private val manager: SessionManager,
    private val client: () -> OkHttpClient,
) : SessionAccess {
    override val server: String?
        get() = manager.state.value.let { snapshot -> snapshot.session?.server?.takeIf { it == snapshot.server } }

    override val generation: Long get() = manager.state.value.generation

    override val profile: String?
        get() = manager.state.value.session?.let { profileOf(it) }

    override fun authorizedClient(): OkHttpClient = client()

    /**
     * Read from [SessionManager.state], whose latest value a collector never
     * misses, rather than its event flow. Emits when the session seen last
     * ends or another sign-in replaces it; the state may skip the signed-out
     * value between the two.
     */
    override val signedOut: Flow<Unit> = flow {
        var seen: Long? = null
        manager.state.collect { snapshot ->
            if (seen != null && seen != snapshot.generation) emit(Unit)
            seen = snapshot.generation.takeIf { snapshot.session != null }
        }
    }

    /** Ends the session on its server, then on the device; a clear that fails is retried by the next load. */
    override suspend fun signOut() {
        try {
            manager.signOut()
        } catch (e: IOException) {
            // Fenced in memory already: nothing can use the session.
        }
    }
}
