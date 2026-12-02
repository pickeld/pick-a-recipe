// P1-0 navigator spike only; never merged. Contract: mobile/spike/README.md.
package com.pickarecipe.spike.hotwire

import android.annotation.SuppressLint
import android.content.Context
import android.content.res.Configuration
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.util.Log
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.Button
import android.widget.TextView
import androidx.activity.enableEdgeToEdge
import androidx.core.view.isVisible
import androidx.navigation.NavBackStackEntry
import androidx.navigation.NavController
import com.google.android.material.bottomnavigation.BottomNavigationView
import dev.hotwire.core.security.Origin
import dev.hotwire.core.turbo.errors.VisitError
import dev.hotwire.core.turbo.visit.VisitProposal
import dev.hotwire.navigation.activities.HotwireActivity
import dev.hotwire.navigation.navigator.Navigator
import dev.hotwire.navigation.navigator.NavigatorConfiguration
import dev.hotwire.navigation.routing.Router
import dev.hotwire.navigation.tabs.HotwireBottomNavigationController
import dev.hotwire.navigation.tabs.HotwireBottomTab
import dev.hotwire.navigation.util.applyDefaultImeWindowInsets
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

/**
 * The launcher activity: four lazy Hotwire tabs, the `par` sink, overlay back,
 * persistence and the harness hooks.
 */
class HotwireHost : HotwireActivity(), ParBridge.Sink {
    lateinit var launch: SpikeLaunch
        private set

    private lateinit var localized: Context
    private lateinit var navState: NavState
    private lateinit var tabs: List<HotwireBottomTab>
    private lateinit var bottomNav: BottomNavigationView
    private lateinit var tabController: HotwireBottomNavigationController
    private lateinit var overlayBack: OverlayBack
    private var statusView: TextView? = null

    private var initialTab = SpikeTab.EXTRACT
    private var restoreTab: SpikeTab? = null
    private var restoreQueue: ArrayDeque<String>? = null
    private var routingRestore = false
    private val watchedControllers = mutableListOf<NavController>()
    private val stacks = mutableMapOf<SpikeTab, MutableList<Pair<String, String?>>>()
    private val errorViews = mutableSetOf<View>()

    private var rendererGone = 0
    private var bridgeReady = 0
    private val wire = linkedMapOf<String, Int>()
    private var rejected = 0
    private var parMainAccepted = 0
    private var parFrameAccepted = 0
    private var parRefused = 0
    private var turboAccepted = 0
    private var turboRefused = 0
    private var uaJs: String? = null
    private var nativeClass: Boolean? = null
    private var scroll: JSONObject? = null
    private var lastVisit: JSONObject? = null
    private var lastError: String? = null

    private class PendingSample(val path: String, val touchUp: Long, val firstVisit: Boolean) {
        var transitionEnd: Long? = null
        var rendered: Long? = null
    }

    private var lastTouchUp = 0L
    private var pending: PendingSample? = null
    private var sampleSeq = 0L
    private var lastSample: JSONObject? = null
    private var readAfterSample = false
    private val visitedPaths = mutableSetOf<String>()

    private var scrollPollsLeft = 0
    private var scrollPollStable = 0

    private var publishQueued = false
    private var lastPublished: String? = null
    private var tabBarShown: Boolean? = null

    override fun navigatorConfigurations() = tabs.map { it.configuration }

    override fun onCreate(savedInstanceState: Bundle?) {
        launch = SpikeLaunch.from(intent)
        SpikeTrustPolicy.origin = Origin.parse(launch.server)
        SpikeLogger.onTurboChannel = ::onTurboChannel
        localized = createConfigurationContext(Configuration(resources.configuration).apply { setLocale(Locale.forLanguageTag(launch.locale)) })
        navState = NavState(this)
        planInitialState(savedInstanceState)
        tabs = SpikeTab.entries.map { tab ->
            HotwireBottomTab(
                title = localized.getString(tab.titleRes),
                iconResId = tab.iconRes,
                configuration = NavigatorConfiguration(name = tab.id, startLocation = startLocation(tab), navigatorHostId = tab.hostId),
            )
        }

        enableEdgeToEdge()
        // Creates Hotwire's back callback; ours is added after it, so it ranks higher.
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        findViewById<View>(R.id.par_root).apply {
            layoutDirection = if (launch.rtl) View.LAYOUT_DIRECTION_RTL else View.LAYOUT_DIRECTION_LTR
            applyDefaultImeWindowInsets()
        }

        overlayBack = OverlayBack(this, ::sendOverlayBack, ::publish)
        onBackPressedDispatcher.addCallback(this, overlayBack)

        bottomNav = findViewById(R.id.par_tab_bar)
        tabController = HotwireBottomNavigationController(activity = this, view = bottomNav, lazyLoadTabs = true)
        tabController.load(tabs, SpikeTab.entries.indexOf(initialTab))
        tabController.setOnTabSelectedListener { index, _ -> onTabSelected(SpikeTab.entries[index]) }
        labelTabButtons()
        bottomNav.viewTreeObserver.addOnGlobalLayoutListener {
            if (tabBarShown != bottomNav.isShown) {
                tabBarShown = bottomNav.isShown
                publish()
            }
        }
        if (savedInstanceState == null) navState.saveSelected(initialTab)

        initHarness()
        publish()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putString(STATE_TAB, currentTab().id)
    }

    override fun onDestroy() {
        if (SpikeLogger.onTurboChannel == ::onTurboChannel) SpikeLogger.onTurboChannel = null
        super.onDestroy()
    }

    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_UP) {
            lastTouchUp = nowNanos()
            startScrollPoll()
        }
        return super.dispatchTouchEvent(event)
    }

    /**
     * back_restore reads `scroll` right after swiping, with no visit or back in
     * between, so follow the page's scroll after each touch until it settles.
     */
    private fun startScrollPoll() {
        val decor = window.decorView
        decor.removeCallbacks(scrollPoll)
        scrollPollsLeft = SCROLL_POLLS
        scrollPollStable = 0
        decor.postDelayed(scrollPoll, SCROLL_POLL_MS)
    }

    private val scrollPoll: Runnable = Runnable {
        val webView = currentWebView() ?: return@Runnable
        webView.evaluateJavascript(SCROLL_SCRIPT) { raw ->
            if (webView !== currentWebView()) return@evaluateJavascript
            val next = runCatching { JSONObject(JSONArray("[$raw]").getString(0)) }.getOrNull()
            if (next != null && next.toString() == scroll?.toString()) scrollPollStable++ else scrollPollStable = 0
            next?.let { scroll = it }
            publish()
            if (--scrollPollsLeft > 0 && scrollPollStable < 2) window.decorView.postDelayed(scrollPoll, SCROLL_POLL_MS)
        }
    }

    override fun onNavigatorReady(navigator: Navigator) {
        super.onNavigatorReady(navigator)
        val controller = navigator.host.navController
        if (watchedControllers.none { it === controller }) {
            watchedControllers += controller
            val tab = SpikeTab.byId(navigator.configuration.name)
            controller.addOnDestinationChangedListener { changed, _, _ ->
                window.decorView.post { onDestinationChanged(tab, changed) }
            }
        }
        publish()
    }

    // Launch and restore

    private fun planInitialState(saved: Bundle?) {
        if (saved != null) {
            initialTab = SpikeTab.byId(saved.getString(STATE_TAB)) ?: SpikeTab.EXTRACT
            return
        }
        if (launch.fresh) navState.clear()
        if (launch.fresh || launch.startPath != null) return
        val tab = navState.selected() ?: return
        initialTab = tab
        // Only the selected tab's stack is rebuilt; the others open at their roots.
        val stack = navState.stack(tab).filter(::isRestorable)
        if (stack.size > 1) {
            restoreTab = tab
            restoreQueue = ArrayDeque(stack.drop(1))
        }
    }

    private fun startLocation(tab: SpikeTab): String {
        val path = if (tab == SpikeTab.EXTRACT) launch.startPath ?: tab.root else tab.root
        return ParProtocol.withLocale(launch.url(path), launch.locale)
    }

    private fun isRestorable(url: String) =
        ParProtocol.originOf(url) == ParProtocol.originOf(launch.server) && !ParProtocol.isNeverInWebView(ParProtocol.pathOf(url))

    /** Each restored screen is routed once the one below it has started, as a tap would. */
    fun onDestinationStarted(fragment: ParWebFragment) {
        val queue = restoreQueue
        val navigator = fragment.navigator
        if (queue != null && navigator.configuration.name == restoreTab?.id && navigator.currentDestination === fragment) {
            val next = queue.removeFirstOrNull()
            if (queue.isEmpty()) restoreQueue = null
            if (next != null) {
                routingRestore = true
                try {
                    navigator.route(next)
                } finally {
                    routingRestore = false
                }
            }
        }
        publish()
    }

    /**
     * NavController's back stack list is restricted API, so each tab's stack is
     * rebuilt from the two entries it does expose, matched by entry id.
     */
    private fun onDestinationChanged(tab: SpikeTab?, controller: NavController) {
        if (tab == null) return
        val current = controller.currentBackStackEntry ?: return
        val previous = controller.previousBackStackEntry
        val stack = stacks.getOrPut(tab) { mutableListOf() }
        val at = stack.indexOfFirst { it.first == current.id }
        if (at >= 0) {
            stack.subList(at + 1, stack.size).clear()
        } else {
            val below = previous?.let { entry -> stack.indexOfFirst { it.first == entry.id } } ?: -1
            stack.subList(below + 1, stack.size).clear()
            if (below < 0 && previous != null) stack += previous.id to previous.location()
            stack += current.id to current.location()
        }
        navState.saveStack(tab, stack.mapNotNull { it.second })
        publish()
    }

    private fun NavBackStackEntry.location(): String? = arguments?.getString(ARG_LOCATION)

    // Routing

    fun decideRoute(proposal: VisitProposal, configuration: NavigatorConfiguration): Router.Decision {
        val path = ParProtocol.pathOf(proposal.location)
        if (ParProtocol.isNeverInWebView(path)) {
            Log.w(TAG, "never in a WebView: $path")
            return Router.Decision.CANCEL
        }
        val tab = SpikeTab.byId(configuration.name)
        val navigator = delegate.findNavigatorHost(configuration.navigatorHostId)?.navigator
        val leavingLogin = navigator != null && navigator.location?.let(ParProtocol::pathOf) == LOGIN_PATH && path != LOGIN_PATH
        if (leavingLogin) {
            // auth_fallback: sign-in ends with a full document load, not a Turbo visit
            // in the signed-out document.
            navigator.session.reset()
        }
        val presentation = proposal.properties[PROP_PRESENTATION] as? String
        val target = SpikeTab.byId(proposal.properties[PROP_TAB] as? String)
        if (presentation == "replace_root" && target != null && target != tab && !leavingLogin) {
            window.decorView.post { selectTab(target) }
            return Router.Decision.CANCEL
        }
        if ((presentation == "push" || presentation == "fullscreen") && !routingRestore) startSample(path)
        return Router.Decision.NAVIGATE
    }

    private fun selectTab(tab: SpikeTab) {
        tabController.selectTab(SpikeTab.entries.indexOf(tab))
    }

    private fun onTabSelected(tab: SpikeTab) {
        navState.saveSelected(tab)
        overlayBack.overlayChanged(currentWebView()?.bridge?.overlayOpen == true)
        readPageState()
        publish()
    }

    private fun currentTab(): SpikeTab =
        if (::tabController.isInitialized) SpikeTab.byId(tabController.currentTab.configuration.name) ?: initialTab else initialTab

    private fun currentNavigator(): Navigator? = delegate.currentNavigator

    private fun currentWebView(): ParWebView? = currentNavigator()?.session?.webView as? ParWebView

    // Push-to-paint (README "Status JSON": last_sample)

    private fun startSample(path: String) {
        val now = nowNanos()
        if (lastTouchUp == 0L || now - lastTouchUp > TOUCH_WINDOW_NS) return
        // Keep the scroll poll's JS out of the measured push.
        window.decorView.removeCallbacks(scrollPoll)
        pending = PendingSample(path, lastTouchUp, firstVisit = visitedPaths.add(path))
    }

    fun onEnterTransitionEnded(fragment: ParWebFragment) {
        val sample = pending ?: return
        if (sample.transitionEnd != null || ParProtocol.pathOf(fragment.location) != sample.path) return
        sample.transitionEnd = nowNanos()
        finishSample()
    }

    private fun onTargetRendered(envelope: ParProtocol.Envelope) {
        val sample = pending ?: return
        if (sample.rendered != null || envelope.path?.let(ParProtocol::pathOf) != sample.path) return
        sample.rendered = nowNanos()
        finishSample()
    }

    private fun finishSample() {
        val sample = pending ?: return
        val transitionEnd = sample.transitionEnd ?: return
        val rendered = sample.rendered ?: return
        pending = null
        sampleSeq++
        lastSample = JSONObject()
            .put("seq", sampleSeq)
            .put("path", sample.path)
            .put("push_to_paint_ms", millisSince(sample.touchUp, maxOf(transitionEnd, rendered)))
            .put("transition_end_ms", millisSince(sample.touchUp, transitionEnd))
            .put("rendered_ms", millisSince(sample.touchUp, rendered))
            .put("first_visit", sample.firstVisit)
            .put("standby_used", JSONObject.NULL)
        if (readAfterSample) {
            readAfterSample = false
            readPageState()
        }
        publish()
    }

    // par sink

    override fun onParMessage(bridge: ParBridge, envelope: ParProtocol.Envelope, firstOfDocument: Boolean) {
        if (firstOfDocument) bridgeReady++
        if (currentWebView()?.bridge === bridge) {
            wire.merge(envelope.event, 1, Int::plus)
            when (envelope.event) {
                "overlayState" -> overlayBack.overlayChanged(bridge.overlayOpen)
                // A failed target never renders; the next visit elsewhere abandons its sample.
                "visitStarted" -> if (pending != null && envelope.path?.let(ParProtocol::pathOf) != pending?.path) {
                    pending = null
                    readAfterSample = false
                }
                "visitRendered" -> onTargetRendered(envelope)
                // Not during a measured push: finishSample reads it instead.
                "visitCompleted" -> if (pending == null) readPageState() else readAfterSample = true
            }
        }
        publish()
    }

    override fun onParProbe(accepted: Boolean, mainFrame: Boolean) {
        when {
            !accepted -> parRefused++
            mainFrame -> parMainAccepted++
            else -> parFrameAccepted++
        }
        publish()
    }

    override fun onParRejected(reason: String) {
        rejected++
        publish()
    }

    private fun onTurboChannel(accepted: Boolean, @Suppress("UNUSED_PARAMETER") mainFrame: Boolean?) {
        if (accepted) turboAccepted++ else turboRefused++
        publish()
    }

    private fun sendOverlayBack(): Boolean {
        val webView = currentWebView() ?: return false
        if (!webView.bridge.overlayOpen) return false
        val sent = webView.bridge.emit("back")
        window.decorView.postDelayed(::readPageState, 300)
        return sent
    }

    // Hotwire callbacks, through ParWebFragment and ParWebView

    fun onDocumentStarted(webView: ParWebView) {
        webView.bridge.onPageStarted()
        if (webView === currentWebView()) overlayBack.overlayChanged(false)
        publish()
    }

    fun onDocumentFinished(webView: ParWebView) {
        webView.bridge.onPageFinished()
        if (webView === currentWebView()) readPageState()
        publish()
    }

    fun onRendererGone() {
        rendererGone++
        publish()
    }

    fun onWebViewsChanged() = publish()

    fun onVisitError(location: String, error: VisitError) {
        lastError = "${error::class.simpleName}: ${error.description.orEmpty()} at ${ParProtocol.pathOf(location)}"
        publish()
    }

    @SuppressLint("InflateParams")
    fun createErrorView(inflater: LayoutInflater, error: VisitError, retry: () -> Unit): View {
        val view = inflater.inflate(R.layout.par_error, null)
        view.findViewById<TextView>(R.id.par_error_title).text = localized.getString(R.string.par_error_title)
        view.findViewById<TextView>(R.id.par_error_description).text = error.description.orEmpty()
        view.findViewById<Button>(R.id.par_error_retry).apply {
            text = localized.getString(R.string.par_error_retry)
            setOnClickListener { retry() }
        }
        view.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v: View) {
                errorViews += v
                publish()
            }

            override fun onViewDetachedFromWindow(v: View) {
                errorViews -= v
                publish()
            }
        })
        return view
    }

    // Harness hooks

    private fun initHarness() {
        findViewById<View>(R.id.par_harness_kill_renderer).apply {
            isVisible = launch.harness
            contentDescription = localized.getString(R.string.par_harness_kill_renderer)
            setOnClickListener { currentWebView()?.loadUrl("chrome://crash") }
        }
        val status = findViewById<TextView>(R.id.par_harness_status)
        status.isVisible = launch.harness
        statusView = status.takeIf { launch.harness }
    }

    /**
     * HotwireBottomNavigationController numbers the menu items 0 to 3, so the
     * item views have no resource names. Report ours to UiAutomator instead.
     */
    private fun labelTabButtons() {
        val menuView = bottomNav.getChildAt(0) as? ViewGroup ?: return
        // Material recycles item views and re-ids them, so read the id when asked.
        val delegate = object : View.AccessibilityDelegate() {
            override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                super.onInitializeAccessibilityNodeInfo(host, info)
                SpikeTab.entries.getOrNull(host.id)?.let { info.viewIdResourceName = "$packageName:id/${it.resName}" }
            }
        }
        for (index in 0 until menuView.childCount) menuView.getChildAt(index).accessibilityDelegate = delegate
        menuView.setOnHierarchyChangeListener(object : ViewGroup.OnHierarchyChangeListener {
            override fun onChildViewAdded(parent: View, child: View) {
                child.accessibilityDelegate = delegate
            }

            override fun onChildViewRemoved(parent: View, child: View) {}
        })
    }

    private fun readPageState() {
        val webView = currentWebView() ?: return
        webView.evaluateJavascript(PAGE_STATE_SCRIPT) { raw ->
            if (webView !== currentWebView()) return@evaluateJavascript
            val state = runCatching { JSONObject(JSONArray("[$raw]").getString(0)) }.getOrNull() ?: return@evaluateJavascript
            state.optString("ua").takeIf(String::isNotEmpty)?.let { uaJs = it }
            if (state.has("native")) nativeClass = state.optBoolean("native")
            state.optJSONObject("scroll")?.let { scroll = it }
            state.optJSONObject("last")?.let { lastVisit = it }
            publish()
        }
    }

    fun publish() {
        val view = statusView ?: return
        if (publishQueued) return
        publishQueued = true
        view.post {
            publishQueued = false
            val text = statusJson().toString()
            if (text != lastPublished) {
                lastPublished = text
                view.text = text
            }
        }
    }

    private fun statusJson(): JSONObject {
        val navigator = currentNavigator()
        val webView = currentWebView()
        val turboFrameAccepted = maxOf(0, turboAccepted - parMainAccepted)
        return JSONObject().apply {
            put("variant", VARIANT)
            put("selected_tab", currentTab().id)
            navigator?.location?.let { put("url", it) }
            stacks[currentTab()]?.let { put("depth", it.size) }
            put("tab_bar_visible", ::bottomNav.isInitialized && bottomNav.isShown)
            put("pool", launch.pool)
            put("locale", launch.locale)
            put("webviews", ParWebView.live)
            put("error_view", errorViews.any { it.isShown })
            lastError?.let { put("last_error", it) }
            put("renderer_gone", rendererGone)
            put("bridge_ready", bridgeReady)
            uaJs?.let { put("ua_js", it) }
            webView?.settings?.userAgentString?.let { put("ua_native", it) }
            nativeClass?.let { put("native_class", it) }
            scroll?.let { put("scroll", it) }
            put("overlay_open", webView?.bridge?.overlayOpen ?: false)
            lastSample?.let { put("last_sample", it) }
            lastVisit?.let { put("last_visit", it) }
            if (::overlayBack.isInitialized) put("back", overlayBack.toJson())
            put("wire", JSONObject().apply { wire.forEach { (event, count) -> put(event, count) } })
            put(
                "probe",
                JSONObject()
                    .put("main_accepted", parMainAccepted + turboAccepted - turboFrameAccepted)
                    .put("frame_accepted", parFrameAccepted + turboFrameAccepted)
                    .put("refused", parRefused + turboRefused),
            )
            put(
                "probe_channels",
                JSONObject()
                    .put("par", JSONObject().put("main_accepted", parMainAccepted).put("frame_accepted", parFrameAccepted).put("refused", parRefused))
                    // Read from Hotwire's log lines; an accepted message beyond one per
                    // main-frame probe load can only have come from a frame.
                    .put("turbo", JSONObject().put("accepted", turboAccepted).put("frame_accepted", turboFrameAccepted).put("refused", turboRefused)),
            )
            put(
                "par",
                JSONObject()
                    .put("installed", webView?.bridge?.installed ?: false)
                    .put("document_start_script", webView?.bridge?.documentStartScript ?: false)
                    .put("can_emit", webView?.bridge?.canEmit ?: false)
                    .put("rejected", rejected),
            )
            navigator?.let { put("hotwire_session_ready", it.session.isReady) }
        }
    }

    private fun nowNanos(): Long =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.VANILLA_ICE_CREAM) SystemClock.uptimeNanos() else SystemClock.uptimeMillis() * 1_000_000L

    private fun millisSince(start: Long, end: Long) = (end - start) / 1_000_000.0

    private companion object {
        const val TAG = "PAR_HOST"
        const val VARIANT = "android-hotwire"
        const val STATE_TAB = "par.selected_tab"
        const val LOGIN_PATH = "/login"
        const val PROP_PRESENTATION = "par_presentation"
        const val PROP_TAB = "par_tab"

        // Hotwire's own argument key (navigation-fragments NavigatorArguments.ARG_LOCATION, internal).
        const val ARG_LOCATION = "location"

        // A route this long after the last touch-up was not started by that touch.
        const val TOUCH_WINDOW_NS = 2_000_000_000L
        const val SCROLL_POLL_MS = 150L
        const val SCROLL_POLLS = 20

        const val SCROLL_SCRIPT = "JSON.stringify(window.__parSpike ? window.__parSpike.scroll() : null)"

        const val PAGE_STATE_SCRIPT = """(function () {
  var spike = window.__parSpike
  var visits = spike ? spike.events.filter(function (e) { return e.event === 'visitCompleted' }) : []
  return JSON.stringify({
    ua: navigator.userAgent,
    native: document.documentElement.classList.contains('native-app'),
    scroll: spike ? spike.scroll() : null,
    last: visits.length ? visits[visits.length - 1].data : null
  })
})()"""
    }
}
