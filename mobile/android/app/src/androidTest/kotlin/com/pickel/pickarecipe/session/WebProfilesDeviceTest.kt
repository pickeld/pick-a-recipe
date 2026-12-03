package com.pickel.pickarecipe.session

import android.annotation.SuppressLint
import android.os.SystemClock
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.webkit.ProfileStore
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.appGraph
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Per-account WebView profiles on a real WebView. The origin is served from
 * shouldInterceptRequest, so nothing reaches the network.
 *
 * Chromium keeps every profile this process loaded until the process ends,
 * and `deleteProfile` throws for one, so a real deletion needs a fresh
 * process: it can't happen in an instrumented test, and these tests check
 * that nothing depends on it. They test existence with
 * `getAllProfileNames()`, which, unlike `getProfile()`, loads nothing. The
 * profiles they make are handed to the app's own janitor at the end, so its
 * next cold start deletes them.
 */
@RunWith(AndroidJUnit4::class)
class WebProfilesDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext
    private val views = mutableListOf<WebView>()
    private val run = UUID.randomUUID().toString()
    private val made = mutableSetOf<String>()
    private var accounts = 0
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** The janitor's ledger, as SharedPreferences would keep it. */
    private val disk = object : ProfileLedgerStore {
        @Volatile var ledger = ProfileLedger()

        override fun read() = ledger

        override fun write(ledger: ProfileLedger) {
            this.ledger = ledger
        }
    }
    private val janitor = ProfileJanitor(disk, scope, Dispatchers.IO, Dispatchers.Main, LoadedProfiles::contains, ::deleteWebProfile)

    @Before
    fun setUp() {
        assumeTrue(WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE))
    }

    @After
    fun tearDown() {
        instrumentation.runOnMainSync {
            views.toList().forEach(::close)
            made.forEach(context.appGraph.profiles::retire)
        }
        scope.cancel()
    }

    private fun account() = "SYNTHETIC-${accounts++}-$run"

    private fun profileFor(account: String) = runBlocking { janitor.profileFor(ORIGIN, account) }.also { made += it }

    @Test
    fun twoAccountsNeverSeeEachOthersStorageWhateverTheOrder() {
        repeat(2) {
            val first = profileFor(account())
            val second = profileFor(account())
            val one = open(first)
            write(one, first)
            val other = open(second)
            assertEquals(EMPTY, state(other))
            write(other, second)
            assertEquals(written(first), state(one))
            assertEquals(written(second), state(other))
            instrumentation.runOnMainSync {
                close(one)
                close(other)
            }
        }
    }

    @Test
    fun anExpiryThenTheSameAccountAgainKeepsItsData() {
        val account = account()
        val profile = profileFor(account)
        janitor.bind(profile)
        val before = open(profile)
        write(before, profile)
        // The session expired: the shell closed without retiring the profile.
        instrumentation.runOnMainSync { close(before) }
        assertEquals(profile, profileFor(account))
        janitor.bind(profile)
        assertEquals(written(profile), state(open(profile)))
    }

    @Test
    fun aSignOutThenTheSameAccountAgainGetsAFreshProfileInTheSameProcess() {
        val account = account()
        val old = profileFor(account)
        janitor.bind(old)
        val page = open(old)
        write(page, old)
        instrumentation.runOnMainSync { close(page) }
        janitor.retire(old)
        // Signed straight back in before any restart: the retired data never comes back.
        val fresh = profileFor(account)
        assertNotEquals(old, fresh)
        janitor.bind(fresh)
        assertEquals(EMPTY, state(open(fresh)))
        await("retirement stored") { old in disk.ledger.doomed && old !in disk.ledger.accounts.values }
        assertTrue(old in profileNames())
    }

    @Test
    fun aProfileThisProcessLoadedIsQueuedNotDeleted() {
        val old = profileFor(account())
        janitor.bind(old)
        instrumentation.runOnMainSync { close(open(old)) }
        janitor.retire(old)
        janitor.bind(profileFor(account()))
        janitor.sweep()
        await("retirement stored") { old in disk.ledger.doomed }
        Thread.sleep(500)
        // No WebView uses it any more, but Chromium still holds it: only a fresh process can delete it.
        assertTrue(old in disk.ledger.doomed)
        assertTrue(old in profileNames())
        val refused = CompletableFuture<Throwable?>()
        instrumentation.runOnMainSync { refused.complete(runCatching { ProfileStore.getInstance().deleteProfile(old) }.exceptionOrNull()) }
        assertTrue(refused.get(TIMEOUT_S, TimeUnit.SECONDS) is IllegalStateException)
    }

    /** Without loading any: `getProfile()` would load the profile it looks up. */
    private fun profileNames(): List<String> {
        val result = CompletableFuture<List<String>>()
        instrumentation.runOnMainSync { result.complete(ProfileStore.getInstance().allProfileNames) }
        return result.get(TIMEOUT_S, TimeUnit.SECONDS)
    }

    private fun close(view: WebView) {
        if (views.remove(view)) view.destroy()
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun open(profile: String): WebView {
        val loaded = CountDownLatch(1)
        val future = CompletableFuture<WebView>()
        instrumentation.runOnMainSync {
            val view = WebView(context)
            bindProfile(view, profile)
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

    private fun write(view: WebView, value: String) {
        eval(view, "window.__written = null;" + WRITE.replace("VALUE", value))
        assertEquals("true", poll(view, "window.__written"))
    }

    private fun written(value: String) = JsonObject(
        mapOf(
            "local" to JsonPrimitive(value),
            "cookie" to JsonPrimitive("page=$value"),
            "idb" to JsonArray(listOf(JsonPrimitive("db-$value"))),
            "caches" to JsonArray(listOf(JsonPrimitive("cache-$value"))),
        ),
    )

    private fun eval(view: WebView, script: String): String {
        val result = CompletableFuture<String>()
        instrumentation.runOnMainSync { view.evaluateJavascript(script) { result.complete(it) } }
        return result.get(TIMEOUT_S, TimeUnit.SECONDS)
    }

    /** [expression]'s value once it is no longer null or undefined. */
    private fun poll(view: WebView, expression: String): String {
        var value = "null"
        await(expression) { eval(view, expression).also { value = it } != "null" }
        return value
    }

    private fun await(what: String, condition: () -> Boolean) {
        val deadline = SystemClock.uptimeMillis() + TimeUnit.SECONDS.toMillis(TIMEOUT_S)
        while (!condition()) {
            check(SystemClock.uptimeMillis() < deadline) { "timed out waiting for $what" }
            Thread.sleep(50)
        }
    }

    private fun state(view: WebView): JsonObject {
        eval(view, READ)
        val text = (Json.parseToJsonElement(poll(view, "window.__state")) as JsonPrimitive).content
        return Json.parseToJsonElement(text).jsonObject
    }

    private companion object {
        const val ORIGIN = "https://profiles.example.test"
        const val TIMEOUT_S = 10L
        const val PAGE = "<!doctype html><title>profiles</title>"

        val EMPTY = JsonObject(
            mapOf("local" to JsonNull, "cookie" to JsonPrimitive(""), "idb" to JsonArray(emptyList()), "caches" to JsonArray(emptyList())),
        )

        val WRITE = """
            localStorage.setItem('k', 'VALUE');
            document.cookie = 'page=VALUE; Max-Age=3600; Secure';
            caches.open('cache-VALUE').then(function (cache) { return cache.put('/x', new Response('VALUE')); }).then(function () {
              var request = indexedDB.open('db-VALUE', 1);
              request.onupgradeneeded = function () { request.result.createObjectStore('s'); };
              request.onsuccess = function () {
                var tx = request.result.transaction('s', 'readwrite');
                tx.objectStore('s').put('VALUE', 'k');
                tx.oncomplete = function () { request.result.close(); window.__written = true; };
              };
              request.onerror = function () { window.__written = false; };
            });
        """.trimIndent()

        val READ = """
            window.__state = null;
            Promise.all([indexedDB.databases(), caches.keys()]).then(function (r) {
              window.__state = JSON.stringify({
                local: localStorage.getItem('k'),
                cookie: document.cookie,
                idb: r[0].map(function (db) { return db.name; }),
                caches: r[1],
              });
            });
        """.trimIndent()
    }
}
