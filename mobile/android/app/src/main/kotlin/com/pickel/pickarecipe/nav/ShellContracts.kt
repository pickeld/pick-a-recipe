package com.pickel.pickarecipe.nav

interface WebSessionGate {
    /** Returns a URL plus extra headers to load once, natively, for the first screen of a fresh WebView store; null = load `next` directly. */
    suspend fun prepareFirstLoad(server: String, next: String): FirstLoad?
    /** Called from shouldOverrideUrlLoading for same-origin main-frame navigations; tells the navigator what to do. */
    fun classify(server: String, url: String): NavIntercept
    /** Called for [NavIntercept.Rehandoff]; null = the session can't be handed off again now, so native sign-in is needed. */
    suspend fun rehandoff(server: String, next: String): FirstLoad?
    /** Called when the web emits app/auth.expired. */
    suspend fun onAuthExpired(server: String, currentPath: String): AuthExpiredResult
    /** True once this native session's first handoff has landed on content: loads need no handoff. */
    fun webSignedIn(server: String): Boolean
    /** A page that loaded a handoff finished it at [url] (null: it never will); only [ok] content counts. */
    fun handoffFinished(server: String, url: String?, ok: Boolean)
}
data class FirstLoad(val url: String, val headers: Map<String, String>)
sealed interface NavIntercept {
    data object Proceed : NavIntercept
    data class Rehandoff(val next: String) : NavIntercept
    /** Cancel it and show native sign-in: the web login page never loads in a profiled WebView. */
    data object NeedsSignIn : NavIntercept
    data object SignOut : NavIntercept
}
sealed interface AuthExpiredResult {
    data class Load(val load: FirstLoad) : AuthExpiredResult
    /** No handoff now; the native session may still be live. */
    data object NeedsSignIn : AuthExpiredResult
    /** The native session itself is gone. */
    data object SignedOut : AuthExpiredResult
}
interface ShellHost { val server: String; fun openPath(path: String); fun signOut(); fun changeServer(); fun nativeAuth(path: String) }
/** The More tab's root; it finds its [ShellHost] through its activity, so it survives being recreated. */
fun interface MoreScreenFactory { fun create(): androidx.fragment.app.Fragment }
