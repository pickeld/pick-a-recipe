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
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.util.UUID
import java.util.concurrent.CompletableFuture
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Per-account WebView profiles on a real WebView. The origin is served from
 * shouldInterceptRequest, so nothing reaches the network.
 */
@RunWith(AndroidJUnit4::class)
class WebProfilesDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext
    private val views = mutableMapOf<WebView, String>()
    private val run = UUID.randomUUID().toString()
    private val made = mutableListOf<String>()
    private val a = fresh()
    private val b = fresh()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** The janitor's ledger, kept across "processes" as SharedPreferences would. */
    private val disk = object : ProfileLedgerStore {
        @Volatile var ledger = ProfileLedger()

        override fun read() = ledger

        override fun write(ledger: ProfileLedger) {
            this.ledger = ledger
        }
    }
    private lateinit var census: WebViewCensus
    private lateinit var janitor: ProfileJanitor

    @Before
    fun setUp() {
        assumeTrue(WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE))
        census = WebViewCensus { janitor.sweep() }
        janitor = newJanitor { census.inUse(it) }
    }

    @After
    fun tearDown() {
        instrumentation.runOnMainSync {
            views.keys.toList().forEach(::close)
            made.forEach { runCatching { ProfileStore.getInstance().deleteProfile(it) } }
        }
        scope.cancel()
    }

    private fun fresh() = profileName(ORIGIN, "SYNTHETIC-${made.size}-$run").also { made += it }

    private fun newJanitor(inUse: (String) -> Boolean) =
        ProfileJanitor(disk, scope, Dispatchers.IO, Dispatchers.Main, inUse, ::deleteWebProfile)

    @Test
    fun twoAccountsNeverSeeEachOthersStorageWhateverTheOrder() {
        for ((first, second) in listOf(a to b, fresh().let { second -> fresh() to second })) {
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
        janitor.bind(a)
        val before = open(a)
        write(before, a)
        // The session expired: the shell closed without retiring the profile.
        instrumentation.runOnMainSync { close(before) }
        janitor.bind(a)
        assertEquals(written(a), state(open(a)))
    }

    @Test
    fun aSignedOutProfileGoesOnceNoWebViewUsesItWithoutBlockingAnotherLoad() {
        janitor.bind(a)
        val old = open(a)
        write(old, a)
        janitor.retire(a)
        // The next account loads at once, while the old profile is still in use.
        janitor.bind(b)
        assertEquals(EMPTY, state(open(b)))
        assertNotNull(profile(a))
        instrumentation.runOnMainSync { close(old) }
        await("profile deleted") { profile(a) == null }
    }

    @Test
    fun aDeleteRefusedWhileInUseIsRetriedAtTheNextStart() {
        // This process never hears the WebView go: only a restart retries.
        val first = newJanitor { false }
        first.bind(a)
        val old = open(a, counted = false)
        first.retire(a)
        await("delete attempted") { a in disk.ledger.doomed && disk.ledger.last == null }
        assertNotNull(profile(a))
        instrumentation.runOnMainSync { close(old) }
        Thread.sleep(500)
        assertNotNull(profile(a))
        newJanitor { false }.sweep()
        await("profile deleted at the next start") { profile(a) == null && disk.ledger.doomed.isEmpty() }
    }

    private fun profile(name: String): Any? {
        val result = CompletableFuture<Any?>()
        instrumentation.runOnMainSync { result.complete(ProfileStore.getInstance().getProfile(name)) }
        return result.get(TIMEOUT_S, TimeUnit.SECONDS)
    }

    private fun close(view: WebView) {
        val name = views.remove(view) ?: return
        view.destroy()
        if (name.isNotEmpty()) census.died(name)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun open(profile: String, counted: Boolean = true): WebView {
        val loaded = CountDownLatch(1)
        val future = CompletableFuture<WebView>()
        instrumentation.runOnMainSync {
            val view = WebView(context)
            WebViewCompat.setProfile(view, profile)
            if (counted) census.born(profile)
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
            views[view] = if (counted) profile else ""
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
