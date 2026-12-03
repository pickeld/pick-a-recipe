package com.pickel.pickarecipe.session

import android.content.Context
import android.webkit.CookieManager
import android.webkit.WebStorage
import android.webkit.WebView
import androidx.core.content.edit
import androidx.webkit.WebStorageCompat
import androidx.webkit.WebViewFeature
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext

/**
 * Wipes what the app's WebViews stored: the JavaScript storage APIs
 * (localStorage, IndexedDB, Cache Storage), cookies and the HTTP cache, which
 * every WebView in the app shares. Touches no network, so it works offline.
 * Destroy every WebView first: a live page could write again.
 *
 * App mode runs no service worker: `main.tsx` unregisters any a browser visit
 * left and deletes its precache, so there is no worker to remove here.
 */
class WebStoragePurge(private val context: Context) {
    suspend fun purge() = withContext(Dispatchers.Main + NonCancellable) {
        val storage = WebStorage.getInstance()
        // The only call that reports when the stores are really empty.
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DELETE_BROWSING_DATA)) {
            suspendCancellableCoroutine { continuation -> WebStorageCompat.deleteBrowsingData(storage) { continuation.resume(Unit) } }
        }
        storage.deleteAllData()
        val cookies = CookieManager.getInstance()
        suspendCancellableCoroutine { continuation -> cookies.removeAllCookies { continuation.resume(Unit) } }
        cookies.flush()
        WebView(context).run {
            clearCache(true)
            destroy()
        }
    }
}

/** Whose data the WebView store holds, so a switch to another server wipes it before the first load. */
class WebStorageOwner(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("web_storage", Context.MODE_PRIVATE)

    /** True when [server] may load over what is stored, and is now its owner: it was, or a purge left the store empty. */
    fun claim(server: String): Boolean {
        val owner = prefs.getString(KEY, null)
        if (owner == EMPTY) prefs.edit(commit = true) { putString(KEY, server) }
        return owner == server || owner == EMPTY
    }

    /** Call before a purge, so one cut short is redone. */
    fun purging() = prefs.edit(commit = true) { remove(KEY) }

    /** After a purge: [server] about to load into the empty store, or null to leave it empty. */
    fun purged(server: String?) = prefs.edit(commit = true) { putString(KEY, server ?: EMPTY) }

    private companion object {
        const val KEY = "owner"
        const val EMPTY = ""
    }
}
