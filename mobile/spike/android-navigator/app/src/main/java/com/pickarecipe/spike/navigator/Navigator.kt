// P1-0 navigator spike only; never merged. Variant B: our own navigator.
// Contract: mobile/spike/README.md. Plan: docs/plans/p1-0-navigator-spike.md ("Minimum B").
package com.pickarecipe.spike.navigator

import android.content.Intent
import android.content.pm.ApplicationInfo
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.widget.FrameLayout
import android.widget.TextView
import androidx.activity.BackEventCompat
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AppCompatActivity
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.content.edit
import androidx.core.content.pm.PackageInfoCompat
import androidx.core.os.LocaleListCompat
import androidx.core.os.bundleOf
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import androidx.core.view.updatePadding
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentManager
import com.google.android.material.bottomnavigation.BottomNavigationView
import java.util.Locale
import org.json.JSONArray
import org.json.JSONObject

/** The launch extras in mobile/spike/README.md. */
data class Launch(
    val origin: String,
    val locale: String?,
    val pool: String,
    val startPath: String?,
    val harness: Boolean,
    val fresh: Boolean,
) {
    companion object {
        fun from(intent: Intent, paths: PathConfig): Launch {
            val extras = intent.extras ?: Bundle()
            val startPath = extras.getString("par.start_path")?.takeIf { it.startsWith("/") && !it.startsWith("//") }
            return Launch(
                origin = Origins.normalize(extras.getString("par.server")) ?: paths.origin,
                locale = extras.getString("par.locale")?.takeIf { it == "en" || it == "he" },
                pool = if (extras.getString("par.pool") == "standby") "standby" else "off",
                startPath = startPath,
                harness = extras.getBoolean("par.harness", false) || extras.getString("par.harness") == "true",
                // The driver sets par.fresh and clears the task for every case except the relaunch check.
                fresh = extras.getBoolean("par.fresh") || intent.flags and Intent.FLAG_ACTIVITY_CLEAR_TASK != 0 || startPath != null,
            )
        }
    }
}

class NavigatorActivity : AppCompatActivity() {
    lateinit var launch: Launch
        private set
    lateinit var paths: PathConfig
        private set
    lateinit var bridge: ParBridge
        private set
    lateinit var userAgent: String
        private set
    val harness = Harness()

    private lateinit var tabBar: BottomNavigationView
    private lateinit var tabsView: View
    private lateinit var overlayBack: OverlayBack
    private lateinit var tabRootBack: OnBackPressedCallback
    private var built = false
    private var selected = ""
    private var saved: JSONObject? = null
    private var standby: WebPage? = null
    private var pending: PendingSample? = null
    private val pushedPaths = mutableSetOf<String>()
    private var lastTouchUp = 0L
    private var navBarInset = 0
    private val prefs by lazy { getSharedPreferences("par_navigator", MODE_PRIVATE) }
    private val handler = Handler(Looper.getMainLooper())
    private val poll = object : Runnable {
        override fun run() {
            if (pending == null) visiblePage()?.read { changed() }
            handler.postDelayed(this, POLL_MS)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // Screens are rebuilt from the durable stacks, never by the FragmentManager.
        super.onCreate(null)
        paths = PathConfig.parse(assets.open("path-config.json").bufferedReader().use { it.readText() })
        launch = Launch.from(intent, paths)
        if (switchLocale()) return

        setContentView(R.layout.activity_navigator)
        tabBar = findViewById(R.id.par_tab_bar)
        tabsView = findViewById(R.id.par_tabs)
        if (0 != applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) WebView.setWebContentsDebuggingEnabled(true)
        bridge = ParBridge(launch.origin, harness)
        val build = PackageInfoCompat.getLongVersionCode(packageManager.getPackageInfo(packageName, 0)).toString()
        userAgent = UserAgent.build(WebSettings.getDefaultUserAgent(this), build)
        setUpHarness()
        setUpInsets()
        setUpBack()

        if (launch.fresh) prefs.edit { clear() }
        saved = prefs.getString(KEY_STACKS, null)?.let { runCatching { JSONObject(it) }.getOrNull() }
        tabBar.setOnItemSelectedListener { item -> tabFor(item.itemId)?.let { selectTab(it) }; true }
        tabBar.setOnItemReselectedListener { currentTab()?.popToRoot() }
        built = true
        selectTab(prefs.getString(KEY_SELECTED, null)?.takeIf { id -> paths.tabs.any { it.id == id } } ?: paths.initialTab)
    }

    /** True when the app language had to change; the activity is then recreated in it. */
    private fun switchLocale(): Boolean {
        val wanted = launch.locale ?: return false
        val current = AppCompatDelegate.getApplicationLocales()[0]?.language
        if (current == Locale.forLanguageTag(wanted).language || intent.getBooleanExtra(EXTRA_LOCALE_SWITCHED, false)) return false
        intent.putExtra(EXTRA_LOCALE_SWITCHED, true)
        AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(wanted))
        // The framework recreates the activity in the new language; never stay blank if it did not.
        handler.postDelayed({ if (!isDestroyed) recreate() }, 1_000)
        return true
    }

    override fun onResume() {
        super.onResume()
        if (!built) return
        overlayBack.raise()
        if (launch.harness) handler.post(poll)
    }

    override fun onPause() {
        handler.removeCallbacks(poll)
        if (built) persist()
        super.onPause()
    }

    override fun onDestroy() {
        standby?.destroy()
        standby = null
        super.onDestroy()
    }

    override fun dispatchTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_UP) lastTouchUp = Harness.now()
        return super.dispatchTouchEvent(event)
    }

    // Tabs and stacks

    private fun tabFor(itemId: Int): String? = when (itemId) {
        R.id.par_tab_extract -> "extract"
        R.id.par_tab_library -> "library"
        R.id.par_tab_planner -> "planner"
        R.id.par_tab_shopping -> "shopping"
        else -> null
    }

    private fun itemFor(tab: String): Int = when (tab) {
        "library" -> R.id.par_tab_library
        "planner" -> R.id.par_tab_planner
        "shopping" -> R.id.par_tab_shopping
        else -> R.id.par_tab_extract
    }

    private fun currentTab(): TabFragment? = supportFragmentManager.findFragmentByTag(selected) as? TabFragment

    private fun visiblePage(): WebPage? = currentTab()?.top()?.page

    private fun selectTab(id: String, popToRoot: Boolean = false) {
        val fm = supportFragmentManager
        if (fm.isStateSaved) return
        val tab = fm.findFragmentByTag(id) as? TabFragment ?: TabFragment.create(id)
        val transaction = fm.beginTransaction().setReorderingAllowed(true)
        if (!tab.isAdded) transaction.add(R.id.par_tabs, tab, id)
        fm.fragments.filterIsInstance<TabFragment>().filter { it !== tab }.forEach { transaction.hide(it) }
        transaction.show(tab).setPrimaryNavigationFragment(tab).commitNow()
        selected = id
        if (tabBar.selectedItemId != itemFor(id)) tabBar.menu.findItem(itemFor(id)).isChecked = true
        if (popToRoot) tab.popToRoot()
        chromeChanged()
        visiblePage()?.read { changed() }
    }

    /** The URLs a tab starts with: its saved stack on a relaunch, else its root. */
    fun initialStack(tab: String): List<String> {
        saved?.optJSONArray(tab)?.let { list ->
            val urls = (0 until list.length()).map { list.getString(it) }.filter { Origins.same(launch.origin, Origins.of(it)) }
            if (urls.isNotEmpty()) return urls
        }
        val path = if (tab == paths.initialTab && launch.startPath != null) launch.startPath!! else paths.root(tab)
        return listOf(launch.origin + path)
    }

    fun isFullscreen(url: String): Boolean = paths.match(pathOf(url)).presentation == Presentation.FULLSCREEN

    private fun pathOf(url: String): String = Origins.of(url)?.let { url.removePrefix(it) }?.ifEmpty { "/" } ?: "/"

    fun newPage(target: String): Pair<WebPage, String?> {
        val warm = standby
        if (launch.pool == "standby" && warm != null) {
            standby = null
            val path = pathOf(target)
            if (warm.canEmit && warm.path != "/login" && warm.emit("navigate", JSONObject().put("path", path).put("action", "replace"))) {
                return warm to "navigate"
            }
            warm.load(target)
            return warm to "load"
        }
        return WebPage(this).also { it.load(target) } to null
    }

    private fun replenishStandby() {
        if (!built || launch.pool != "standby" || standby != null || pending != null) return
        standby = WebPage(this).also { it.load(launch.origin + STANDBY_PATH) }
        changed()
    }

    fun stackChanged(tab: TabFragment) {
        val sample = pending
        if (sample != null && tab.screens().none { it.page === sample.page } && standby !== sample.page) pending = null
        if (tab.tabId == selected) visiblePage()?.read { changed() }
        chromeChanged()
    }

    private fun chromeChanged() {
        val top = currentTab()?.top()
        val showBar = top?.fullscreen != true
        tabBar.isVisible = showBar
        tabsView.updatePadding(bottom = if (showBar) 0 else navBarInset)
        val depth = currentTab()?.screens()?.size ?: 0
        tabRootBack.isEnabled = selected != paths.initialTab && depth <= 1
        overlayBack.update(visiblePage()?.overlayOpen == true)
        persist()
        changed()
    }

    private fun persist() {
        val stacks = JSONObject(saved?.toString() ?: "{}")
        for (tab in supportFragmentManager.fragments.filterIsInstance<TabFragment>()) {
            stacks.put(tab.tabId, JSONArray(tab.screens().mapNotNull { it.page?.url?.ifEmpty { null } }))
        }
        prefs.edit { putString(KEY_SELECTED, selected).putString(KEY_STACKS, stacks.toString()) }
    }

    // Routing

    /** `visitProposed {path}` from the visible page: the path-config rule decides. */
    private fun propose(path: String) {
        if (!path.startsWith("/") || path.startsWith("//") || paths.neverInWebView(path)) return
        val match = paths.match(path)
        when (match.presentation) {
            Presentation.REPLACE_ROOT -> selectTab(match.tab ?: paths.initialTab, popToRoot = true)
            Presentation.AUTH_FALLBACK -> visiblePage()?.load(launch.origin + path)
            Presentation.PUSH, Presentation.FULLSCREEN -> push(path, match.presentation == Presentation.FULLSCREEN)
        }
    }

    private fun push(path: String, fullscreen: Boolean) {
        val tab = currentTab() ?: return
        if (supportFragmentManager.isStateSaved) return
        val tap = lastTouchUp.takeIf { Harness.now() - it < TAP_WINDOW_NS }
        val (page, standbyMode) = newPage(launch.origin + path)
        pending = tap?.let { PendingSample(it, Urls.pathOf(path), page, standbyMode, pushedPaths.add(Urls.pathOf(path))) }
        tab.push(page, fullscreen, animate = true)
    }

    fun shouldOverride(request: WebResourceRequest): Boolean {
        if (!request.isForMainFrame) return false
        val url = request.url
        if (url.scheme != "http" && url.scheme != "https") return true
        if (!Origins.same(launch.origin, Origins.of(url.toString()))) {
            if (request.hasGesture()) runCatching { startActivity(Intent(Intent.ACTION_VIEW, url)) }
            return true
        }
        if (paths.neverInWebView(url.path ?: "/")) {
            Log.w(TAG, "blocked a document load of ${url.path}")
            return true
        }
        return false
    }

    // Page events

    fun onMessage(page: WebPage, envelope: Envelope) {
        if (!page.docMessageSeen) {
            page.docMessageSeen = true
            harness.bridgeReady++
        }
        if (envelope.component != "app") {
            page.reply(envelope, JSONObject().put("error", "unsupported component"))
            return
        }
        val visible = page === visiblePage()
        if (visible) harness.wire.merge(envelope.event, 1, Int::plus)
        val path = envelope.data.optString("path")
        when (envelope.event) {
            "visitProposed" -> if (visible) propose(path)
            "visitRendered" -> {
                page.rendered = true
                pending?.takeIf { it.page === page && it.rendered == null && it.path == Urls.pathOf(path) }?.let {
                    it.rendered = Harness.now()
                    finishSample(it)
                }
                if (visible) page.read { changed() }
                replenishStandby()
            }
            "visitCompleted" -> if (visible) page.read { changed() }
            "overlayState" -> {
                page.overlayOpen = envelope.data.optBoolean("open")
                chromeChanged()
            }
        }
        changed()
    }

    fun transitionEnded(screen: WebScreen) {
        val sample = pending ?: return
        if (sample.page !== screen.page || sample.transitionEnd != null) return
        sample.transitionEnd = Harness.now()
        finishSample(sample)
    }

    private fun finishSample(sample: PendingSample) {
        if (sample.transitionEnd == null || sample.rendered == null) return
        pending = null
        harness.record(sample)
        replenishStandby()
    }

    fun pageFinished(page: WebPage) {
        if (page === visiblePage()) page.read { changed() }
        changed()
    }

    fun urlChanged(page: WebPage) {
        if (page.screen != null) persist()
        changed()
    }

    fun rendererGone(page: WebPage) {
        harness.rendererGone++
        if (pending?.page === page) pending = null
        if (page === standby) {
            standby = null
            page.destroy()
            handler.post { replenishStandby() }
        } else {
            page.recreate()
        }
        chromeChanged()
    }

    fun changed() = harness.changed()

    // Harness hooks

    private fun setUpHarness() {
        val status = findViewById<TextView>(R.id.par_harness_status)
        val kill = findViewById<View>(R.id.par_harness_kill_renderer)
        status.isVisible = launch.harness
        kill.isVisible = launch.harness
        if (!launch.harness) return
        harness.statusView = status
        kill.setOnClickListener { visiblePage()?.webView?.loadUrl("chrome://crash") }
        harness.snapshot = {
            val page = visiblePage()
            JSONObject()
                .put("selected_tab", selected)
                .put("url", page?.url?.ifEmpty { null })
                .put("depth", currentTab()?.screens()?.size ?: 0)
                .put("tab_bar_visible", tabBar.isVisible)
                .put("pool", launch.pool)
                .put("error_view", page?.screen?.errorShown == true)
                .put("ua_js", page?.uaJs)
                .put("native_class", page?.nativeClass)
                .put("scroll", page?.scroll)
                .put("overlay_open", page?.overlayOpen == true)
                .put("last_visit", page?.lastVisit)
        }
        changed()
    }

    private fun setUpInsets() {
        ViewCompat.setOnApplyWindowInsetsListener(findViewById(R.id.par_root)) { root, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            root.setPadding(bars.left, bars.top, bars.right, ime.bottom)
            navBarInset = if (ime.bottom > 0) 0 else bars.bottom
            if (built) chromeChanged()
            insets
        }
    }

    private fun setUpBack() {
        // At a tab root other than the first: back goes to the first tab; there, back leaves.
        tabRootBack = object : OnBackPressedCallback(false) {
            override fun handleOnBackStarted(backEvent: BackEventCompat) { harness.back.started++; changed() }
            override fun handleOnBackProgressed(backEvent: BackEventCompat) { harness.back.progressed++; changed() }
            override fun handleOnBackCancelled() { harness.back.cancelled++; changed() }
            override fun handleOnBackPressed() {
                harness.back.committed++
                selectTab(paths.initialTab)
            }
        }
        onBackPressedDispatcher.addCallback(this, tabRootBack)
        overlayBack = OverlayBack(this, harness) { visiblePage()?.emit("back", JSONObject()) == true }
    }

    private companion object {
        const val TAG = "Navigator"
        const val KEY_SELECTED = "selected_tab"
        const val KEY_STACKS = "stacks"
        const val EXTRA_LOCALE_SWITCHED = "par.locale_switched"
        const val POLL_MS = 250L
        const val TAP_WINDOW_NS = 1_500_000_000L
        /** A neutral same-origin page of the SPA shell, never the measured recipe. */
        const val STANDBY_PATH = "/"
    }
}

/** One tab: a child FragmentManager whose back stack is the tab's stack of screens. */
class TabFragment : Fragment() {
    val tabId: String get() = requireArguments().getString(ARG_TAB)!!
    private val nav: NavigatorActivity get() = requireActivity() as NavigatorActivity
    private var popping = false

    private val stackListener = object : FragmentManager.OnBackStackChangedListener {
        override fun onBackStackChanged() = nav.stackChanged(this@TabFragment)

        override fun onBackStackChangeStarted(fragment: Fragment, pop: Boolean) {
            if (!pop || popping) return
            popping = true
            nav.harness.back.started++
        }

        override fun onBackStackChangeProgressed(backEventCompat: BackEventCompat) {
            nav.harness.back.progressed++
        }

        override fun onBackStackChangeCancelled() {
            if (!popping) return
            popping = false
            nav.harness.back.cancelled++
            nav.changed()
        }

        override fun onBackStackChangeCommitted(fragment: Fragment, pop: Boolean) {
            if (!popping) return
            popping = false
            nav.harness.back.committed++
            nav.changed()
        }
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View =
        FrameLayout(inflater.context).apply { id = R.id.par_stack }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        childFragmentManager.addOnBackStackChangedListener(stackListener)
        if (childFragmentManager.fragments.isNotEmpty()) return
        var below: WebScreen? = null
        for (url in nav.initialStack(tabId)) {
            below = push(nav.newPage(url).first, nav.isFullscreen(url), animate = false, below = below)
        }
    }

    override fun onDestroyView() {
        childFragmentManager.removeOnBackStackChangedListener(stackListener)
        super.onDestroyView()
    }

    fun screens(): List<WebScreen> = childFragmentManager.fragments.filterIsInstance<WebScreen>().filterNot { it.isRemoving }

    fun top(): WebScreen? = screens().lastOrNull()

    fun push(page: WebPage, fullscreen: Boolean, animate: Boolean, below: WebScreen? = top()): WebScreen {
        val screen = WebScreen.create(page, fullscreen)
        val transaction = childFragmentManager.beginTransaction().setReorderingAllowed(true)
        if (below == null) {
            transaction.add(R.id.par_stack, screen).commit()
            return screen
        }
        if (animate) transaction.setCustomAnimations(R.animator.push_enter, R.animator.push_exit, R.animator.pop_enter, R.animator.pop_exit)
        transaction.hide(below).add(R.id.par_stack, screen).addToBackStack(null).commit()
        if (animate) childFragmentManager.executePendingTransactions()
        return screen
    }

    fun popToRoot() {
        val fm = childFragmentManager
        if (fm.backStackEntryCount > 0) fm.popBackStack(fm.getBackStackEntryAt(0).id, FragmentManager.POP_BACK_STACK_INCLUSIVE)
    }

    companion object {
        private const val ARG_TAB = "tab"

        fun create(tab: String): TabFragment = TabFragment().apply { arguments = bundleOf(ARG_TAB to tab) }
    }
}
