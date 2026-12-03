// P1-0 navigator spike only; never merged. Shared by android-hotwire and
// android-navigator: each adds this directory as an androidTest source dir and
// must not edit it. Contract: mobile/spike/README.md.
//
// UiAutomator makes every tap and gesture, so the app sees real touches. The
// driver runs in the app's process, so it reads the par_harness_status view and
// the visible WebView's DOM (ready markers, element positions, scroll) directly
// rather than through the accessibility tree, which hides the sr-only markers.
// serve.py answers over HTTP for fixtures, faults, samples and sign-in.
// harness/run-android.sh runs one test method per `am instrument`, in a fixed
// order, so every method starts a fresh process.
package com.pickarecipe.spike.harness

import android.app.Activity
import android.content.Intent
import android.graphics.Point
import android.graphics.Rect
import android.os.Build
import android.os.ParcelFileDescriptor
import android.os.SystemClock
import android.util.Log
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.TextView
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry
import androidx.test.runner.lifecycle.Stage
import androidx.test.uiautomator.By
import androidx.test.uiautomator.BySelector
import androidx.test.uiautomator.UiDevice
import androidx.test.uiautomator.UiObject2
import androidx.test.uiautomator.Until
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class NavigationInstrumentedTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val args = InstrumentationRegistry.getArguments()
    private val device = UiDevice.getInstance(instrumentation)
    private val pkg = instrumentation.targetContext.packageName

    private val server = args.getString("par_server") ?: "http://10.0.2.2:5006"
    private val variant = args.getString("par_variant") ?: "unknown"
    private val locale = args.getString("par_locale") ?: "en"
    private val pool = args.getString("par_pool") ?: if (variant == "android-hotwire") "n/a" else "off"
    private val block = args.getString("par_block")?.toIntOrNull()
    private val samplesPerBlock = args.getString("par_samples")?.toIntOrNull() ?: 3
    private val attempt = args.getString("par_attempt")?.toIntOrNull() ?: 1
    private val runId = args.getString("par_run_id") ?: "local"
    private val sourceSha = args.getString("par_source_sha") ?: "local"

    private val pending = mutableListOf<JSONObject>()

    @Before
    fun setUp() {
        device.wakeUp()
        device.pressHome()
    }

    @After
    fun tearDown() {
        flushSamples()
    }

    // Scenarios, in the order run-android.sh runs them

    /**
     * First the P0-9 handoff, as a native shell does it: a Bearer token from the
     * mobile login, a one-time code from /api/mobile/web-session, then a
     * main-frame loadUrl of /auth/app-session with X-PAR-Handoff: 1 in a WebView
     * of the app's own process, so the cookie lands in the store every app
     * WebView uses. The same URL loaded first without the header must be refused
     * and leave the code unspent. If the app still shows /login, sign in through
     * the real form in the app's WebView. Either way /api/me must answer 200.
     * Nothing injects a cookie.
     */
    @Test
    fun signin() {
        val handoff = runCatching { webSessionHandoff() }
        val handoffError = handoff.exceptionOrNull()?.message
        if (handoffError != null) {
            record("web_session_handoff", "header", "web_session_handoff", false, "bool", "fail", handoffError)
        }
        launch()
        var ready = waitAny(listOf(READY_EXTRACT, READY_LOGIN), LONG_WAIT)
        var via = "handoff"
        var formError = ""
        if (ready == READY_LOGIN) {
            via = "form"
            formError = signInWithForm()
            ready = waitAny(listOf(READY_EXTRACT), 2 * LONG_WAIT)
        }
        val me = if (ready == READY_EXTRACT) apiMeStatus() else null
        val signedIn = ready == READY_EXTRACT && me == 200
        onMain { CookieManager.getInstance().flush() }
        val reason = when {
            signedIn -> "signed in by $via"
            ready == READY_EXTRACT -> "extract rendered but /api/me answered $me"
            else -> "still signed out after the $via; app at ${path().ifEmpty { "an unknown path" }}${if (formError.isEmpty()) "" else "; form: $formError"}"
        }
        record("signin", via, "signed_in", signedIn, "bool", passIf(signedIn), reason)
        if (!signedIn) {
            val tail = serverTail(40)
            val handoffState = handoffError ?: "ran, see web_session_handoff"
            Log.e(LOG_TAG, "SIGN-IN FAILED: $reason; handoff: $handoffState\n$tail")
            fail("SIGN-IN FAILED: $reason; handoff: $handoffState\nlast server requests:\n$tail")
        }
    }

    @Test
    fun uaAudit() {
        val nonce = UUID.randomUUID().toString()
        launch(startPath = "/__spike/ua/$nonce")
        requireWeb(READY_EXTRACT)
        val firstRequest = http("GET", "/__spike/requests?path=/__spike/ua/$nonce")
            ?.let { JSONObject(it).getJSONArray("requests").optJSONObject(0)?.optString("user_agent") }
        val js = status().optString("ua_js", "")
        val firstOk = firstRequest != null && UA_PATTERN.matches(firstRequest)
        val jsOk = UA_PATTERN.matches(js) && js == firstRequest
        record("ua_audit", null, "ua_first_request_ok", firstOk, "bool", passIf(firstOk), firstRequest ?: "first request not logged")
        record("ua_audit", null, "ua_js_ok", jsOk, "bool", passIf(jsOk), if (jsOk) "" else "js=$js")
        val nativeClass = status().optBoolean("native_class", false)
        record("ua_audit", null, "native_class_ok", nativeClass, "bool", passIf(nativeClass), "")
    }

    @Test
    fun channelAudit() {
        launch(startPath = "/__spike/probe")
        waitJs("document.title === 'par.probe'", LONG_WAIT)
        SystemClock.sleep(3_000)
        val probe = status().optJSONObject("probe") ?: JSONObject()
        val main = probe.optInt("main_accepted", -1)
        val frames = probe.optInt("frame_accepted", -1)
        record("channel_audit", "main_frame", "probe_main_accepted", main, "count", passIf(main >= 1), "positive control")
        record("channel_audit", "iframes", "probe_frame_accepted", frames, "count", passIf(frames == 0), "must be 0 on every channel")
    }

    @Test
    fun pushToPaint() {
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        var lastSeq = lastSampleSeq()
        for (index in 0..samplesPerBlock) {
            web(LINK_RECIPE).click()
            requireWeb(READY_RECIPE)
            val sample = waitSample(lastSeq)
            lastSeq = sample?.optLong("seq") ?: lastSeq
            val cache = if (index == 0) "first" else "repeat"
            if (sample == null) {
                record("push_to_paint", null, "push_to_paint_ms", null, "ms", "error", "no native sample", cache = cache, index = index)
            } else {
                record("push_to_paint", null, "push_to_paint_ms", sample.getDouble("push_to_paint_ms"), "ms", "pass", "", cache = cache, index = index)
            }
            device.pressBack()
            waitPath("/library")
            requireWeb(READY_LIBRARY)
        }
    }

    @Test
    fun backRestore() {
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        scrollWeb(2)
        val libraryScroll = scrollTop()
        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        val firstRecipe = path()
        scrollWeb(3)
        val recipeScroll = scrollTop()
        web(LINK_RECIPE2).click()
        requireWeb(READY_RECIPE)
        waitPath(firstRecipe, expected = false)

        for ((case, target, saved) in listOf(Triple("back_to_recipe", firstRecipe, recipeScroll), Triple("back_to_library", "/library", libraryScroll))) {
            val started = SystemClock.uptimeMillis()
            device.pressBack()
            val routeOk = waitPath(target)
            val live = waitWeb(if (target == "/library") READY_LIBRARY else READY_RECIPE, LONG_WAIT) != null
            val liveMs = (SystemClock.uptimeMillis() - started).toDouble()
            record("back_restore", case, "route_ok", routeOk && live, "bool", passIf(routeOk && live), path())
            val error = if (saved == null) null else scrollTop()?.let { kotlin.math.abs(it - saved) }
            record("back_restore", case, "scroll_error_px", error, "px", if (error == null) "unmeasured" else passIf(error <= 2.0), if (error == null) "scroll not reported" else "saved=$saved")
            record("back_restore", case, "back_to_live_ms", if (live) liveMs else null, "ms", if (live) "pass" else "fail", "test-side clock")
        }
    }

    @Test
    fun predictiveBack() {
        if (shell("settings get secure navigation_mode").trim() != "2") {
            for (case in PREDICTIVE_CASES) record("predictive_back", case, "case_ok", null, "bool", "unmeasured", "gesture navigation is not on")
            return
        }
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        val recipe = path()

        fun overlay(open: Boolean): Boolean = waitStatus(SHORT_WAIT) { it.optBoolean("overlay_open") == open } != null
        fun backCounts() = status().optJSONObject("back") ?: JSONObject()

        web(OVERLAY_OPEN).click()
        overlay(true)
        var before = backCounts()
        backGesture(commit = true)
        val committed = overlay(false) && path() == recipe
        var after = backCounts()
        recordCase("overlay_commit", committed && delta(before, after, "back_sent") == 1, before, after)

        web(OVERLAY_OPEN).click()
        overlay(true)
        before = backCounts()
        backGesture(commit = false)
        SystemClock.sleep(1_000)
        after = backCounts()
        val stillOpen = status().optBoolean("overlay_open") && path() == recipe
        recordCase("overlay_cancel", stillOpen && delta(before, after, "back_sent") == 0 && delta(before, after, "cancelled") >= 1, before, after)
        web(OVERLAY_CLOSE).click()
        overlay(false)

        web(OVERLAY_OPEN).click()
        overlay(true)
        before = backCounts()
        backGesture(commit = true)
        val closedFirst = overlay(false) && path() == recipe
        backGesture(commit = true)
        val popped = waitPath("/library")
        after = backCounts()
        recordCase("second_gesture_pops", closedFirst && popped && delta(before, after, "back_sent") == 1, before, after)

        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        before = backCounts()
        backGesture(commit = true)
        val pop = waitPath("/library")
        after = backCounts()
        recordCase("no_overlay_pop", pop && delta(before, after, "back_sent") == 0, before, after)
    }

    @Test
    fun cookPresentation() {
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        val recipe = path()
        web(LINK_COOK).click()
        val cook = waitWeb(READY_COOK, LONG_WAIT) != null
        val tabBarHidden = !isShown(TAB_BAR) && status().optBoolean("tab_bar_visible", true).not()
        device.pressBack()
        val back = waitPath(recipe) && waitWeb(READY_RECIPE, LONG_WAIT) != null && isShown(TAB_BAR)
        record("cook_presentation", "cover_tab_bar", "case_ok", cook && tabBarHidden, "bool", passIf(cook && tabBarHidden), "")
        record("cook_presentation", "back_to_recipe", "case_ok", back, "bool", passIf(back), "")
    }

    @Test
    fun tabsMemory() {
        launch()
        for ((tab, ready) in listOf(TAB_EXTRACT to READY_EXTRACT, TAB_LIBRARY to READY_LIBRARY, TAB_PLANNER to READY_PLANNER, TAB_SHOPPING to READY_SHOPPING)) {
            openTab(tab, ready)
        }
        openTab(TAB_LIBRARY, READY_LIBRARY)
        SystemClock.sleep(5_000)
        val processes = shell("ps -A -o PID,NAME").lines().mapNotNull { line ->
            val parts = line.trim().split(Regex("\\s+"))
            if (parts.size == 2 && parts[0].all(Char::isDigit)) parts[0] to parts[1] else null
        }
        val app = processes.filter { it.second == pkg || it.second.startsWith("$pkg:") }
        // WebView renderers are isolated processes named after the WebView provider, not the app.
        // On a fresh emulator the test app is the only WebView client, which is what attributes them.
        val renderers = processes.filter { it.second.contains("sandboxed_process") }
        val appPss = app.sumOf { pss(it.first) ?: 0.0 }
        val rendererPss = renderers.sumOf { pss(it.first) ?: 0.0 }
        val evidence = "app=${app.map { it.second }} renderers=${renderers.map { it.second }}"
        record("tabs_memory", null, "app_pss_mib", appPss.takeIf { it > 0 }, "MiB", if (appPss > 0) "pass" else "unmeasured", evidence)
        record("tabs_memory", null, "renderer_pss_mib", rendererPss.takeIf { it > 0 }, "MiB", if (rendererPss > 0) "pass" else "unmeasured", "attribution: only WebView client on the AVD")
        record("tabs_memory", null, "process_count", app.size + renderers.size, "count", "pass", evidence)
        val webviews = status().optInt("webviews", -1)
        record("tabs_memory", null, "webview_count", webviews.takeIf { it >= 0 }, "count", if (webviews >= 0) "pass" else "unmeasured", "")
    }

    @Test
    fun rendererDeath() {
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        val recipe = path()
        val before = status()
        val started = SystemClock.uptimeMillis()
        tapNative(KILL_RENDERER)
        val gone = waitStatus(LONG_WAIT) { it.optInt("renderer_gone") > before.optInt("renderer_gone") } != null
        val back = gone && waitPath(recipe) && waitWeb(READY_RECIPE, LONG_WAIT) != null
        val after = status()
        val ok = back && after.optString("selected_tab") == "library" && after.optInt("bridge_ready") > before.optInt("bridge_ready")
        record("renderer_death", null, "case_ok", ok, "bool", passIf(ok), "gone=$gone tab=${after.optString("selected_tab")}")
        record("renderer_death", null, "recovery_ms", if (ok) (SystemClock.uptimeMillis() - started).toDouble() else null, "ms", if (ok) "pass" else "fail", "test-side clock")
    }

    /** "app_relaunch" phase one; run-android.sh force-stops the app before appRelaunchVerify. */
    @Test
    fun appRelaunchPrepare() {
        launch()
        openTab(TAB_PLANNER, READY_PLANNER)
        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        SystemClock.sleep(2_000)
        record("app_relaunch", "prepare", "case_ok", true, "bool", "pass", path())
    }

    @Test
    fun appRelaunchVerify() {
        launch(clearTask = false)
        val restored = waitStatus(LONG_WAIT) { it.optString("selected_tab") == "planner" && pathOf(it).startsWith("/library/") } != null
        val rendered = waitWeb(READY_RECIPE, LONG_WAIT) != null && waitWeb(READY_LOGIN, 500) == null
        val me = apiMeStatus()
        val signedIn = rendered && me == 200
        record("app_relaunch", "verify", "case_ok", restored && signedIn, "bool", passIf(restored && signedIn), "tab=${status().optString("selected_tab")} path=${path()}")
        record("cookie_persistence", "force_stop_proxy", "authenticated", signedIn, "bool", passIf(signedIn), "/api/me=$me; force-stop is an app-restart proxy, not a network-process kill")
        val network = shell("ps -A -o NAME").lines().map { it.trim() }.filter { (it == pkg || it.startsWith("$pkg:")) && it.contains("network", ignoreCase = true) }
        record("cookie_persistence", "network_process_kill", "authenticated", null, "bool", "unmeasured",
            if (network.isEmpty()) "no separately killable network process attributed to $pkg" else "found $network; killing it needs root, not run")
    }

    @Test
    fun errorHttp500() = errorCase("error_http500", JSONObject().put("kind", "status").put("status", 500))

    @Test
    fun errorOffline() = errorCase("error_offline", JSONObject().put("kind", "drop"))

    @Test
    fun missingRoute() {
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        web(LINK_RECIPE).click()
        requireWeb(READY_RECIPE)
        val before = status().optJSONObject("wire") ?: JSONObject()
        web(LINK_MISSING).click()
        SystemClock.sleep(6_000)
        val after = status()
        val rendered = delta(before, after.optJSONObject("wire") ?: JSONObject(), "visitRendered") > 0
        record("missing_route", null, "rendered_posted", rendered, "bool", passIf(!rendered), "P0-11a has no failure event")
        val errorShown = after.optBoolean("error_view") || isShown(ERROR_VIEW)
        record("missing_route", null, "native_error_shown", errorShown, "bool", passIf(errorShown), "failed=${waitWeb("par.failed.recipe", 500) != null}")
    }

    // Shared steps

    private fun errorCase(scenario: String, fault: JSONObject) {
        val recipeId = fixtureRecipeIds().first()
        http("DELETE", "/__spike/faults")
        launch()
        openTab(TAB_LIBRARY, READY_LIBRARY)
        val rules = JSONArray()
            .put(JSONObject(fault.toString()).put("match", "/library/$recipeId").put("scope", "document").put("times", 1))
            // The app's queries retry once, so a one-shot API fault would be masked; A's visit fetches only the API.
            .put(JSONObject(fault.toString()).put("match", "/api/kitchen/recipes/$recipeId").put("scope", "api").put("times", 3))
        http("POST", "/__spike/faults", JSONObject().put("rules", rules).toString())
        web(LINK_RECIPE).click()
        // Shown and still shown 1.5 s later: an error view that flashes and goes is not one the user can act on.
        val errorShown = waitShown(ERROR_VIEW, LONG_WAIT) && SystemClock.sleep(1_500).let { isShown(ERROR_VIEW) }
        http("DELETE", "/__spike/faults")
        var recovered = false
        if (errorShown) {
            tapNative(ERROR_RETRY)
            recovered = waitWeb(READY_RECIPE, LONG_WAIT) != null && path() == "/library/$recipeId"
        }
        record(scenario, "error_view", "case_ok", errorShown, "bool", passIf(errorShown), "")
        record(scenario, "retry_same_route", "case_ok", recovered, "bool", passIf(recovered), path())
    }

    /** `clearTask = false` is the relaunch check: the only launch without par.fresh, so the app restores its saved tabs. */
    private fun launch(startPath: String? = null, clearTask: Boolean = true) {
        val context = instrumentation.targetContext
        val intent = context.packageManager.getLaunchIntentForPackage(pkg) ?: error("no launcher activity in $pkg")
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (clearTask) intent.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK)
        intent.putExtra(EXTRA_SERVER, server).putExtra(EXTRA_LOCALE, locale).putExtra(EXTRA_POOL, pool).putExtra(EXTRA_HARNESS, true)
        intent.putExtra(EXTRA_FRESH, clearTask)
        if (startPath != null) intent.putExtra(EXTRA_START_PATH, startPath)
        context.startActivity(intent)
        device.wait(Until.hasObject(By.pkg(pkg).depth(0)), LONG_WAIT)
        if (waitStatus(LONG_WAIT) { it.length() > 0 } == null) error("no readable $STATUS after launch")
    }

    private fun openTab(tab: String, ready: String) {
        native(tab).click()
        requireWeb(ready)
    }

    private fun nativeSelector(id: String): BySelector = By.res(pkg, id)

    private fun native(id: String): UiObject2 =
        device.wait(Until.findObject(nativeSelector(id)), LONG_WAIT) ?: error("native view $id not found")

    /**
     * Taps a native view by resource name: through UiAutomator, or, when it does
     * not list the view, at the centre of the shown view found in-process. Still
     * a real touch, so a covered view does not get it.
     */
    private fun tapNative(id: String) {
        device.wait(Until.findObject(nativeSelector(id)), SHORT_WAIT)?.let {
            it.click()
            return
        }
        val center = onMain {
            viewsNamed(id).firstOrNull { it.isShown }?.let { view ->
                val location = IntArray(2)
                view.getLocationOnScreen(location)
                Point(location[0] + view.width / 2, location[1] + view.height / 2)
            }
        } ?: error("native view $id not found")
        Log.w(LOG_TAG, "UiAutomator does not list $id; tapping its in-process centre $center")
        device.click(center.x, center.y)
    }

    // In-process reads. Everything that touches a view runs on the main thread.

    private fun <T> onMain(block: () -> T): T {
        var result: Result<T>? = null
        instrumentation.runOnMainSync { result = runCatching(block) }
        return result!!.getOrThrow()
    }

    /** Main thread only. */
    private fun currentActivity(): Activity? =
        ActivityLifecycleMonitorRegistry.getInstance().getActivitiesInStage(Stage.RESUMED).firstOrNull()

    /** Main thread only. Every view in the current activity with this resource name. */
    private fun viewsNamed(name: String): List<View> {
        val id = instrumentation.targetContext.resources.getIdentifier(name, "id", pkg)
        val root = currentActivity()?.window?.decorView ?: return emptyList()
        if (id == 0) return emptyList()
        val found = mutableListOf<View>()
        fun walk(view: View) {
            if (view.id == id) found += view
            if (view is ViewGroup) for (index in 0 until view.childCount) walk(view.getChildAt(index))
        }
        walk(root)
        return found
    }

    /**
     * Main thread only. The visible screen's WebView: among the shown ones, those
     * on the page the app reports, then the largest, then the last drawn. A
     * retained screen below can stay shown at full size, for example after a
     * cancelled predictive back in B.
     */
    private fun visibleWebView(): WebView? {
        val root = currentActivity()?.window?.decorView ?: return null
        val rect = Rect()
        val shown = mutableListOf<Pair<WebView, Int>>()
        fun walk(view: View) {
            if (view.visibility != View.VISIBLE || view.alpha == 0f) return
            if (view is WebView) {
                if (view.isShown && view.getGlobalVisibleRect(rect)) shown += view to rect.width() * rect.height()
                return
            }
            if (view is ViewGroup) for (index in 0 until view.childCount) walk(view.getChildAt(index))
        }
        walk(root)
        val reported = (viewsNamed(STATUS).firstOrNull() as? TextView)?.text?.toString()
            ?.let { runCatching { pathOf(JSONObject(it)) }.getOrNull() }
        val onReported = shown.filter { (webView, _) -> reported != null && runCatching { URL(webView.url).path }.getOrNull() == reported }
        return onReported.ifEmpty { shown }.fold(null as Pair<WebView, Int>?) { best, next -> if (best == null || next.second >= best.second) next else best }?.first
    }

    private fun isShown(id: String): Boolean = onMain { viewsNamed(id).any { it.isShown && it.getGlobalVisibleRect(Rect()) } }

    private fun waitShown(id: String, timeout: Long): Boolean {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (SystemClock.uptimeMillis() < deadline) {
            if (isShown(id)) return true
            SystemClock.sleep(POLL_MS)
        }
        return false
    }

    /** Runs `script` in the visible WebView and returns its result as JSON text, or null without one. */
    private fun js(script: String, geometry: ((WebView) -> Unit)? = null): String? {
        val latch = CountDownLatch(1)
        val result = AtomicReference<String?>()
        val started = onMain {
            val webView = visibleWebView() ?: return@onMain false
            geometry?.invoke(webView)
            webView.evaluateJavascript(script) {
                result.set(it)
                latch.countDown()
            }
            true
        }
        if (!started || !latch.await(JS_TIMEOUT, TimeUnit.MILLISECONDS)) return null
        return result.get()?.takeUnless { it == "null" }
    }

    /** A script that returns JSON.stringify(...) comes back as a JSON string literal. */
    private fun jsJson(script: String, geometry: ((WebView) -> Unit)? = null): JSONObject? =
        js(script, geometry)?.let { raw -> runCatching { JSONObject(JSONArray("[$raw]").getString(0)) }.getOrNull() }

    private fun waitJs(condition: String, timeout: Long): Boolean {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (SystemClock.uptimeMillis() < deadline) {
            if (js("Boolean($condition)") == "true") return true
            SystemClock.sleep(WEB_POLL_MS)
        }
        return false
    }

    /** A web element in the visible WebView, by `data-par-id` (ready markers) or accessible name; centre in screen pixels. */
    private inner class WebHit(val id: String, val x: Int, val y: Int, val onScreen: Boolean) {
        /**
         * Taps once no native view covers the element: the DOM is read under
         * Hotwire's opaque progress view and its screenshot, which take the touch.
         */
        fun click() {
            val started = SystemClock.uptimeMillis()
            var hit = this
            while (true) {
                val cover = onMain { coverAt(hit.x, hit.y)?.let(::describeView) } ?: break
                if (SystemClock.uptimeMillis() - started > LONG_WAIT) error("web element $id is covered by $cover on ${path()}")
                SystemClock.sleep(POLL_MS)
                hit = findWeb(id) ?: hit
            }
            val waited = SystemClock.uptimeMillis() - started
            if (waited > POLL_MS) Log.i(DRIVER_TAG, "waited $waited ms for $id to be uncovered")
            if (!hit.onScreen) error("web element $id is off screen at (${hit.x}, ${hit.y}) on ${path()}")
            device.click(hit.x, hit.y)
        }
    }

    /** Main thread only. A shown, clickable view drawn above the visible WebView at (x, y). */
    private fun coverAt(x: Int, y: Int): View? {
        var child: View = visibleWebView() ?: return null
        var parent = child.parent as? ViewGroup
        while (parent != null) {
            for (index in parent.indexOfChild(child) + 1 until parent.childCount) {
                clickableAt(parent.getChildAt(index), x, y)?.let { return it }
            }
            child = parent
            parent = parent.parent as? ViewGroup
        }
        return null
    }

    private fun clickableAt(view: View, x: Int, y: Int): View? {
        val rect = Rect()
        if (!view.isShown || view.alpha == 0f || !view.getGlobalVisibleRect(rect) || !rect.contains(x, y)) return null
        if (view.isClickable) return view
        if (view is ViewGroup) for (index in view.childCount - 1 downTo 0) clickableAt(view.getChildAt(index), x, y)?.let { return it }
        return null
    }

    private fun describeView(view: View): String =
        if (view.id == View.NO_ID) view.javaClass.simpleName
        else runCatching { view.resources.getResourceEntryName(view.id) }.getOrDefault(view.javaClass.simpleName)

    private fun findWeb(id: String): WebHit? {
        val location = IntArray(2)
        val visible = Rect()
        var width = 0
        val rect = jsJson(FIND_SCRIPT.replace("%ID%", JSONObject.quote(id))) { webView ->
            webView.getLocationOnScreen(location)
            webView.getGlobalVisibleRect(visible)
            width = webView.width
        } ?: return null
        val scale = width / rect.getDouble("vw")
        val w = rect.getDouble("w")
        val h = rect.getDouble("h")
        val x = (location[0] + (rect.getDouble("x") + w / 2) * scale).toInt()
        val y = (location[1] + (rect.getDouble("y") + h / 2) * scale).toInt()
        return WebHit(id, x, y, w > 0 && h > 0 && visible.contains(x, y))
    }

    private fun waitWeb(id: String, timeout: Long): WebHit? {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (SystemClock.uptimeMillis() < deadline) {
            findWeb(id)?.let { return it }
            SystemClock.sleep(WEB_POLL_MS)
        }
        return null
    }

    private fun waitAny(ids: List<String>, timeout: Long): String? {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (SystemClock.uptimeMillis() < deadline) {
            ids.firstOrNull { findWeb(it) != null }?.let { return it }
            SystemClock.sleep(WEB_POLL_MS)
        }
        return null
    }

    private fun web(id: String): WebHit = waitWeb(id, LONG_WAIT) ?: error("web element $id not found on ${path()}")

    private fun requireWeb(id: String) {
        if (waitWeb(id, LONG_WAIT) == null) error("$id did not appear; at ${path()}")
    }

    private fun status(): JSONObject {
        val text = onMain { (viewsNamed(STATUS).firstOrNull() as? TextView)?.text?.toString() } ?: return JSONObject()
        return runCatching { JSONObject(text) }.getOrElse { JSONObject() }
    }

    private fun waitStatus(timeout: Long, predicate: (JSONObject) -> Boolean): JSONObject? {
        val deadline = SystemClock.uptimeMillis() + timeout
        while (SystemClock.uptimeMillis() < deadline) {
            status().takeIf(predicate)?.let { return it }
            SystemClock.sleep(POLL_MS)
        }
        return null
    }

    private fun pathOf(status: JSONObject): String = status.optString("url").let { runCatching { URL(it).path }.getOrDefault("") }

    private fun path(): String = pathOf(status())

    private fun waitPath(target: String, expected: Boolean = true): Boolean =
        waitStatus(LONG_WAIT) { (pathOf(it) == target) == expected } != null

    private fun lastSampleSeq(): Long = status().optJSONObject("last_sample")?.optLong("seq", -1) ?: -1

    private fun waitSample(after: Long): JSONObject? =
        waitStatus(LONG_WAIT) { (it.optJSONObject("last_sample")?.optLong("seq", -1) ?: -1) > after }?.optJSONObject("last_sample")

    /** The visible page's scroll, read from the page once two reads 150 ms apart agree, so a fling has settled. */
    private fun scrollTop(): Double? {
        var previous: Double? = null
        repeat(SCROLL_READS) {
            val top = jsJson(SCROLL_SCRIPT)?.optDouble("top")?.takeUnless(Double::isNaN)
            if (top != null && top == previous) return top
            previous = top
            SystemClock.sleep(150)
        }
        return previous
    }

    private fun scrollWeb(swipes: Int) {
        val x = device.displayWidth / 2
        repeat(swipes) {
            device.swipe(x, device.displayHeight * 3 / 4, x, device.displayHeight / 4, 20)
            SystemClock.sleep(400)
        }
        SystemClock.sleep(600)
    }

    /** From the leading edge in LTR, the trailing edge in Hebrew; a cancel drags in and back out before release. */
    private fun backGesture(commit: Boolean) {
        val rtl = locale == "he"
        val width = device.displayWidth
        val y = device.displayHeight / 2
        val edge = if (rtl) width - 2 else 2
        val inward = if (rtl) width - (width * 0.6).toInt() else (width * 0.6).toInt()
        val partial = if (rtl) width - (width * 0.25).toInt() else (width * 0.25).toInt()
        val points = if (commit) arrayOf(Point(edge, y), Point(inward, y)) else arrayOf(Point(edge, y), Point(partial, y), Point(edge, y))
        device.swipe(points, 25)
        SystemClock.sleep(800)
    }

    private fun delta(before: JSONObject, after: JSONObject, key: String): Int = after.optInt(key) - before.optInt(key)

    private fun recordCase(case: String, ok: Boolean, before: JSONObject, after: JSONObject) {
        record("predictive_back", case, "case_ok", ok, "bool", passIf(ok), "before=$before after=$after")
        record("predictive_back", case, "back_sent", delta(before, after, "back_sent"), "count", "pass", "")
        record("predictive_back", case, "progress_events", delta(before, after, "progressed"), "count", "pass", "animation progress is reported, not judged")
    }

    private fun pss(pid: String): Double? {
        val dump = shell("dumpsys meminfo $pid")
        val kb = Regex("TOTAL PSS:\\s+(\\d+)").find(dump)?.groupValues?.get(1)
            ?: Regex("^\\s*TOTAL\\s+(\\d+)", RegexOption.MULTILINE).find(dump)?.groupValues?.get(1)
        return kb?.toDouble()?.div(1024.0)
    }

    private fun shell(command: String): String {
        val descriptor = instrumentation.uiAutomation.executeShellCommand(command)
        return ParcelFileDescriptor.AutoCloseInputStream(descriptor).bufferedReader().use { it.readText() }
    }

    /**
     * Mints one code and loads its URL twice: without X-PAR-Handoff, which the
     * server must refuse (redirect to /login) and leave unspent, then with it,
     * which must sign in. Records both; throws when it cannot get a code.
     */
    private fun webSessionHandoff() {
        val login = JSONObject().put("username", SPIKE_USER).put("password", SPIKE_PASSWORD)
            .put("platform", "android").put("device_label", "p1-0 spike harness")
        val (loginStatus, loginBody) = httpStatus("POST", "/api/mobile/auth/login", login.toString())
        val token = runCatching { JSONObject(loginBody).getString("access_token") }.getOrNull()
            ?: error("POST /api/mobile/auth/login answered $loginStatus: ${loginBody.take(200)}")
        val (mintStatus, mintBody) = httpStatus("POST", "/api/mobile/web-session", "{}", bearer = token)
        val code = runCatching { JSONObject(mintBody).getString("code") }.getOrNull()
            ?: error("POST /api/mobile/web-session answered $mintStatus: ${mintBody.take(200)}")
        val url = "$server/auth/app-session?code=${URLEncoder.encode(code, "UTF-8")}&next=%2F"

        val refusedAt = loadOnce(url)
        val refusedLog = handoffLog()
        val refused = refusedAt == "/login" && refusedLog?.optString("location") == "/login"
        record("web_session_handoff", "no_header", "refused_without_header", refused, "bool", passIf(refused),
            "landed on ${refusedAt ?: "nothing"}; server: ${describeHandoff(refusedLog)}")

        // The only load that carries the header: a URL built just above from a code minted just above.
        val landed = loadOnce(url, mapOf(HANDOFF_HEADER to "1"))
        val acceptedLog = handoffLog()
        val cookie = onMain { CookieManager.getInstance().getCookie(server) }
        val accepted = landed == "/" && !cookie.isNullOrEmpty() && acceptedLog?.optString("location") == "/"
        record("web_session_handoff", "header", "web_session_handoff", accepted, "bool", passIf(accepted),
            "same code as the refused load; landed on ${landed ?: "nothing"}; cookie ${if (cookie.isNullOrEmpty()) "absent" else "set"}; server: ${describeHandoff(acceptedLog)}")

        val unspent = refused && accepted
        record("web_session_handoff", "no_header", "code_unspent_after_refusal", unspent, "bool", passIf(unspent),
            if (unspent) "the refused code signed in afterwards" else "refused=$refused, then accepted=$accepted")
    }

    /** The latest logged /auth/app-session request: status, redirect path and the two headers the check reads. */
    private fun handoffLog(): JSONObject? =
        http("GET", "/__spike/requests?path=/auth/app-session")
            ?.let { runCatching { JSONObject(it).getJSONArray("requests") }.getOrNull() }
            ?.let { if (it.length() == 0) null else it.getJSONObject(it.length() - 1) }

    private fun describeHandoff(entry: JSONObject?): String {
        entry ?: return "no /auth/app-session request logged"
        fun header(key: String) = if (entry.isNull(key)) "absent" else entry.optString(key)
        return "${entry.optString("method")} /auth/app-session ${entry.optString("status")} -> ${header("location")}, " +
            "X-PAR-Handoff ${header("par_handoff")}, Sec-Fetch-Site ${header("sec_fetch_site")}"
    }

    /** loadUrl in a throwaway WebView of this process; the path of the first page past /auth/app-session. */
    private fun loadOnce(url: String, headers: Map<String, String> = emptyMap()): String? {
        val finished = LinkedBlockingQueue<String>()
        val webView = onMain {
            WebView(instrumentation.targetContext).apply {
                webViewClient = object : WebViewClient() {
                    override fun onPageFinished(view: WebView, url: String) {
                        finished.add(url)
                    }
                }
                loadUrl(url, headers)
            }
        }
        try {
            val deadline = SystemClock.uptimeMillis() + LONG_WAIT
            while (true) {
                val next = finished.poll(deadline - SystemClock.uptimeMillis(), TimeUnit.MILLISECONDS) ?: return null
                val path = runCatching { URL(next).path }.getOrDefault("")
                if (path != "/auth/app-session") return path
            }
        } finally {
            onMain {
                CookieManager.getInstance().flush()
                webView.destroy()
            }
        }
    }

    /** Fills the real form in the app's WebView, then submits once React has the values. Returns a problem, or "". */
    private fun signInWithForm(): String {
        val fill = FILL_SCRIPT.replace("%USER%", JSONObject.quote(SPIKE_USER)).replace("%PASSWORD%", JSONObject.quote(SPIKE_PASSWORD))
        val filled = js(fill)
        if (filled != "\"filled\"") return "fill returned $filled"
        SystemClock.sleep(500)
        val submitted = js(SUBMIT_SCRIPT)
        if (submitted != "\"submitted\"") return "submit returned $submitted"
        SystemClock.sleep(3_000)
        return js("(document.querySelector('[role=alert]') || {}).textContent || ''")?.trim('"').orEmpty()
    }

    /** The status of fetch('/api/me') from the visible page, with its cookies, or null. */
    private fun apiMeStatus(): Int? {
        js("window.__parHarnessMe = 0; fetch('/api/me', { credentials: 'same-origin' }).then(function (r) { window.__parHarnessMe = r.status }, function () { window.__parHarnessMe = -1 }); true")
            ?: return null
        val deadline = SystemClock.uptimeMillis() + SHORT_WAIT
        while (SystemClock.uptimeMillis() < deadline) {
            js("window.__parHarnessMe")?.toIntOrNull()?.takeIf { it != 0 }?.let { return it }
            SystemClock.sleep(WEB_POLL_MS)
        }
        return null
    }

    private fun serverTail(count: Int): String {
        val body = http("GET", "/__spike/requests?last=$count") ?: return "(serve.py did not answer)"
        val requests = runCatching { JSONObject(body).getJSONArray("requests") }.getOrNull() ?: return body.take(500)
        return (0 until requests.length()).joinToString("\n") { index ->
            requests.getJSONObject(index).let { "${it.optString("method")} ${it.optString("path")} ${it.optString("status")}" }
        }
    }

    private fun fixtureRecipeIds(): List<String> {
        val ids = JSONObject(http("GET", "/__spike/fixture") ?: error("fixture unavailable")).getJSONArray("recipeIds")
        return (0 until ids.length()).map { ids.getString(it) }
    }

    private fun http(method: String, path: String, body: String? = null): String? =
        runCatching { httpStatus(method, path, body).second }.getOrNull()

    private fun httpStatus(method: String, path: String, body: String? = null, bearer: String? = null): Pair<Int, String> {
        val connection = URL(server + path).openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            connection.connectTimeout = 5_000
            connection.readTimeout = 10_000
            bearer?.let { connection.setRequestProperty("Authorization", "Bearer $it") }
            if (body != null) {
                connection.doOutput = true
                connection.setRequestProperty("Content-Type", "application/json")
                connection.outputStream.use { it.write(body.toByteArray()) }
            }
            val stream = if (connection.responseCode < 400) connection.inputStream else connection.errorStream
            return connection.responseCode to (stream?.bufferedReader()?.use { it.readText() } ?: "")
        } finally {
            connection.disconnect()
        }
    }

    // Samples (mobile/spike/shared/metrics.schema.json)

    private fun passIf(ok: Boolean) = if (ok) "pass" else "fail"

    private fun record(
        scenario: String, case: String?, metric: String, value: Any?, unit: String, outcome: String, reason: String,
        cache: String = "n/a", index: Int = 0,
    ) {
        val sample = JSONObject()
            .put("schema", "par-spike-sample/1").put("run_id", runId).put("source_sha", sourceSha)
            .put("platform", "android").put("api_level", Build.VERSION.SDK_INT).put("device", "${Build.MANUFACTURER} ${Build.MODEL}")
            .put("webview_version", WebView.getCurrentWebViewPackage()?.versionName ?: JSONObject.NULL)
            .put("variant", variant).put("scenario", scenario).put("case", case ?: JSONObject.NULL)
            .put("metric", metric).put("value", value ?: JSONObject.NULL).put("unit", unit)
            .put("pool", pool).put("locale", locale).put("cache", cache).put("block", block ?: JSONObject.NULL)
            .put("attempt", attempt).put("sample_index", index).put("outcome", outcome).put("reason", reason)
            .put("evidence", JSONArray()).put("recorded_at", timestamp())
        Log.i(LOG_TAG, sample.toString())
        pending += sample
    }

    private fun flushSamples() {
        if (pending.isEmpty()) return
        val body = JSONArray(pending).toString()
        if (http("POST", "/__spike/samples", body) == null) Log.e(LOG_TAG, "could not post ${pending.size} samples; logcat keeps them")
        pending.clear()
    }

    private fun timestamp(): String =
        SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US).apply { timeZone = TimeZone.getTimeZone("UTC") }.format(Date())

    companion object {
        const val LOG_TAG = "PAR_SAMPLE"
        const val DRIVER_TAG = "PAR_DRIVER"
        const val SPIKE_USER = "spike"
        const val SPIKE_PASSWORD = "spike-password-0001"
        const val HANDOFF_HEADER = "X-PAR-Handoff"
        val UA_PATTERN = Regex("^Mozilla/5\\.0 .*Chrome/[0-9.]+.* PickARecipeApp/[0-9]+(\\.[0-9]+)* \\(android; bridge [0-9]+\\)$")

        const val LONG_WAIT = 20_000L
        const val SHORT_WAIT = 5_000L
        const val POLL_MS = 50L
        const val WEB_POLL_MS = 100L
        const val JS_TIMEOUT = 3_000L
        const val SCROLL_READS = 20

        const val FIND_SCRIPT = """(function (id) {
  var el = document.querySelector('[data-par-id="' + id + '"]') || document.querySelector('[aria-label="' + id + '"]')
  if (!el) return null
  var r = el.getBoundingClientRect()
  return JSON.stringify({ x: r.left, y: r.top, w: r.width, h: r.height, vw: window.innerWidth })
})(%ID%)"""
        const val SCROLL_SCRIPT = "JSON.stringify(window.__parSpike ? window.__parSpike.scroll() : null)"

        // React keeps the form values in state, so set them with the native setter and fire input.
        const val FILL_SCRIPT = """(function (user, password) {
  var u = document.querySelector('[aria-label="par.login.username"]')
  var p = document.querySelector('[aria-label="par.login.password"]')
  if (!u || !p) return 'no form'
  var set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set
  set.call(u, user)
  u.dispatchEvent(new Event('input', { bubbles: true }))
  set.call(p, password)
  p.dispatchEvent(new Event('input', { bubbles: true }))
  return 'filled'
})(%USER%, %PASSWORD%)"""
        const val SUBMIT_SCRIPT = """(function () {
  var u = document.querySelector('[aria-label="par.login.username"]')
  if (!u || !u.form) return 'no form'
  if (u.form.requestSubmit) u.form.requestSubmit()
  else document.querySelector('[aria-label="par.login.submit"]').click()
  return 'submitted'
})()"""

        // Launch extras the app reads.
        const val EXTRA_SERVER = "par.server"
        const val EXTRA_LOCALE = "par.locale"
        const val EXTRA_POOL = "par.pool"
        const val EXTRA_START_PATH = "par.start_path"
        const val EXTRA_HARNESS = "par.harness"
        const val EXTRA_FRESH = "par.fresh"

        // Native resource IDs.
        const val TAB_BAR = "par_tab_bar"
        const val TAB_EXTRACT = "par_tab_extract"
        const val TAB_LIBRARY = "par_tab_library"
        const val TAB_PLANNER = "par_tab_planner"
        const val TAB_SHOPPING = "par_tab_shopping"
        const val ERROR_VIEW = "par_error"
        const val ERROR_RETRY = "par_error_retry"
        const val STATUS = "par_harness_status"
        const val KILL_RENDERER = "par_harness_kill_renderer"

        // Web automation IDs (ui/frontend/src/lib/native/spike-ui.tsx).
        const val READY_EXTRACT = "par.ready.extract"
        const val READY_LIBRARY = "par.ready.library"
        const val READY_RECIPE = "par.ready.recipe"
        const val READY_COOK = "par.ready.cook"
        const val READY_PLANNER = "par.ready.planner"
        const val READY_SHOPPING = "par.ready.shopping"
        const val READY_LOGIN = "par.ready.login"
        const val LINK_RECIPE = "par.link.recipe"
        const val LINK_RECIPE2 = "par.link.recipe2"
        const val LINK_COOK = "par.link.cook"
        const val LINK_MISSING = "par.link.missing"
        const val OVERLAY_OPEN = "par.overlay.open"
        const val OVERLAY = "par.overlay"
        const val OVERLAY_CLOSE = "par.overlay.close"

        val PREDICTIVE_CASES = listOf("overlay_commit", "overlay_cancel", "second_gesture_pops", "no_overlay_pop")
    }
}
