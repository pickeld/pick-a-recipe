package com.pickel.pickarecipe.session

import android.webkit.CookieManager
import android.webkit.WebStorage
import kotlin.coroutines.resume
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext

/** Drops what every WebView in the process stored: cookies and the JavaScript storage APIs. */
fun interface WebStoragePurge {
    suspend fun purge()
}

/**
 * The process-wide stores. Each WebView's HTTP cache is per instance: whoever
 * owns the WebViews clears it, or destroys them.
 */
object AndroidWebStoragePurge : WebStoragePurge {
    override suspend fun purge() = withContext(Dispatchers.Main) {
        WebStorage.getInstance().deleteAllData()
        val cookies = CookieManager.getInstance()
        suspendCancellableCoroutine { continuation -> cookies.removeAllCookies { continuation.resume(Unit) } }
        cookies.flush()
    }
}

/** Purges on every sign-out [session] reports, device revocation included, until the scope ends. */
fun CoroutineScope.purgeOnSignOut(session: SessionAccess, purge: WebStoragePurge = AndroidWebStoragePurge): Job =
    launch { session.signedOut.collect { purge.purge() } }
