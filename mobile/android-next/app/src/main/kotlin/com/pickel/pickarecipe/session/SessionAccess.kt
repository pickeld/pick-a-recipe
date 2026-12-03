package com.pickel.pickarecipe.session

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emptyFlow
import okhttp3.OkHttpClient

/** What the WebView session needs from native sign-in. An adapter to P1-2's SessionManager replaces [NoSession]. */
interface SessionAccess {
    /** The canonical base URL of the signed-in server, or null when nobody is signed in. */
    val server: String?

    /** Attaches the bearer and refreshes it; a 401 through it means the session is over. */
    fun authorizedClient(): OkHttpClient

    /** Emits on every sign-out, whether the user asked or the server revoked the device. */
    val signedOut: Flow<Unit>

    suspend fun signOut()
}

/** Nobody is signed in: the WebView loads pages directly and the web shows its own sign-in. */
object NoSession : SessionAccess {
    private val client by lazy { OkHttpClient() }

    override val server: String? = null

    override fun authorizedClient() = client

    override val signedOut: Flow<Unit> = emptyFlow()

    override suspend fun signOut() = Unit
}
