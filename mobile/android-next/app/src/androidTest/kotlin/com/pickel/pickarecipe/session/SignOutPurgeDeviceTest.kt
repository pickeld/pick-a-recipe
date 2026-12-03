package com.pickel.pickarecipe.session

import android.annotation.SuppressLint
import android.os.SystemClock
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The sign-out purge on a real WebView. The origin is served from
 * shouldInterceptRequest, so nothing reaches the network: the purge must work
 * offline.
 */
@RunWith(AndroidJUnit4::class)
class SignOutPurgeDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext
    private val views = mutableListOf<WebView>()

    @After
    fun tearDown() = instrumentation.runOnMainSync {
        views.forEach { it.destroy() }
        views.clear()
    }

    @Test
    fun wipesLocalStorageIndexedDbAndCookiesOffline() {
        val first = open()
        instrumentation.runOnMainSync { CookieManager.getInstance().setCookie(ORIGIN, "server=1; Max-Age=3600; Secure; HttpOnly") }
        eval(first, WRITE)
        assertEquals("true", poll(first, "window.__written"))
        val before = state(first)
        assertEquals(JsonPrimitive("v"), before["local"])
        assertEquals(JsonArray(listOf(JsonPrimitive(DATABASE))), before["idb"])
        assertTrue(cookies().orEmpty().contains("server=1"))

        instrumentation.runOnMainSync {
            views.remove(first)
            first.destroy()
        }
        runBlocking { WebStoragePurge(context).purge() }

        val after = state(open())
        assertEquals(JsonNull, after["local"])
        assertEquals(JsonArray(emptyList()), after["idb"])
        assertEquals(JsonPrimitive(""), after["cookie"])
        assertNull(cookies())
    }

    private fun cookies(): String? {
        val result = CompletableFuture<String?>()
        instrumentation.runOnMainSync { result.complete(CookieManager.getInstance().getCookie(ORIGIN)) }
        return result.get(TIMEOUT_S, TimeUnit.SECONDS)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun open(): WebView {
        val loaded = CountDownLatch(1)
        val future = CompletableFuture<WebView>()
        instrumentation.runOnMainSync {
            val view = WebView(context)
            view.settings.javaScriptEnabled = true
            view.settings.domStorageEnabled = true
            view.webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse =
                    if (request.url.path == "/") {
                        WebResourceResponse("text/html", "utf-8", PAGE.byteInputStream())
                    } else {
                        WebResourceResponse("text/plain", "utf-8", 404, "Not Found", emptyMap(), "".byteInputStream())
                    }

                override fun onPageFinished(view: WebView, url: String?) = loaded.countDown()
            }
            view.loadUrl("$ORIGIN/")
            views += view
            future.complete(view)
        }
        assertTrue("page never loaded", loaded.await(TIMEOUT_S, TimeUnit.SECONDS))
        return future.get()
    }

    private fun eval(view: WebView, script: String): String {
        val result = CompletableFuture<String>()
        instrumentation.runOnMainSync { view.evaluateJavascript(script) { result.complete(it) } }
        return result.get(TIMEOUT_S, TimeUnit.SECONDS)
    }

    /** [expression]'s value once it is no longer null or undefined. */
    private fun poll(view: WebView, expression: String): String {
        val deadline = SystemClock.uptimeMillis() + TimeUnit.SECONDS.toMillis(TIMEOUT_S)
        while (true) {
            val value = eval(view, expression)
            if (value != "null") return value
            check(SystemClock.uptimeMillis() < deadline) { "timed out waiting for $expression" }
            Thread.sleep(50)
        }
    }

    private fun state(view: WebView): JsonObject {
        eval(view, READ)
        val text = (Json.parseToJsonElement(poll(view, "window.__state")) as JsonPrimitive).content
        return Json.parseToJsonElement(text).jsonObject
    }

    private companion object {
        const val ORIGIN = "https://purge.example.test"
        const val DATABASE = "purge-test"
        const val TIMEOUT_S = 10L
        const val PAGE = "<!doctype html><title>purge</title>"

        val WRITE = """
            localStorage.setItem('k', 'v');
            document.cookie = 'page=1; Max-Age=3600; Secure';
            var request = indexedDB.open('$DATABASE', 1);
            request.onupgradeneeded = function () { request.result.createObjectStore('s'); };
            request.onsuccess = function () {
              var tx = request.result.transaction('s', 'readwrite');
              tx.objectStore('s').put('v', 'k');
              tx.oncomplete = function () { request.result.close(); window.__written = true; };
            };
            request.onerror = function () { window.__written = false; };
        """.trimIndent()

        val READ = """
            window.__state = null;
            indexedDB.databases().then(function (dbs) {
              window.__state = JSON.stringify({
                local: localStorage.getItem('k'),
                cookie: document.cookie,
                idb: dbs.map(function (db) { return db.name; }),
              });
            });
        """.trimIndent()
    }
}
