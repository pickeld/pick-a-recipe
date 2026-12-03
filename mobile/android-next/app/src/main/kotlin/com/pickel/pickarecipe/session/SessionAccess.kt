package com.pickel.pickarecipe.session

import kotlinx.coroutines.flow.Flow
import okhttp3.OkHttpClient

/** What the WebView session needs from native sign-in; [SessionManagerAccess] in the app. */
interface SessionAccess {
    /** The canonical base URL of the signed-in server, or null when nobody is signed in. */
    val server: String?

    /** Changes on every sign-in and sign-out, so a web session is scoped to one native session. */
    val generation: Long get() = 0

    /** The WebView profile of the signed-in session (see [ProfileJanitor.profileFor]), or null when nobody is signed in. */
    val profile: String? get() = null

    /** Attaches the bearer and refreshes it; a 401 through it means the session is over. */
    fun authorizedClient(): OkHttpClient

    /** Emits on every sign-out, whether the user asked or the server revoked the device. */
    val signedOut: Flow<Unit>

    suspend fun signOut()
}
