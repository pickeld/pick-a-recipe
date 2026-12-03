package com.pickel.pickarecipe.nav

interface WebSessionGate {
    /** Returns a URL plus extra headers to load once, natively, for the first screen of a fresh WebView store; null = load `next` directly. */
    suspend fun prepareFirstLoad(server: String, next: String): FirstLoad?
    /** Called from shouldOverrideUrlLoading for same-origin main-frame navigations; tells the navigator what to do. */
    fun classify(server: String, url: String): NavIntercept
    /** Called when the web emits app/auth.expired. */
    suspend fun onAuthExpired(server: String, currentPath: String): FirstLoad?
}
data class FirstLoad(val url: String, val headers: Map<String, String>)
sealed interface NavIntercept { data object Proceed : NavIntercept; data class Rehandoff(val next: String) : NavIntercept; data object SignOut : NavIntercept }
interface ShellHost { fun openPath(path: String); fun signOut(); fun changeServer(); fun nativeAuth(path: String) }
fun interface MoreScreenFactory { fun create(host: ShellHost): androidx.fragment.app.Fragment }
