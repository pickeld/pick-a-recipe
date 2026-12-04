package com.pickel.pickarecipe.main

import android.Manifest
import android.animation.ValueAnimator
import android.content.ActivityNotFoundException
import android.content.ComponentCallbacks2
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import androidx.activity.OnBackPressedCallback
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.ActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.core.net.toUri
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentManager
import androidx.fragment.app.commitNow
import androidx.lifecycle.lifecycleScope
import androidx.webkit.WebViewFeature
import com.google.android.material.bottomnavigation.BottomNavigationView
import com.google.android.material.snackbar.Snackbar
import com.pickel.pickarecipe.BuildConfig
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.Envelope
import com.pickel.pickarecipe.bridge.handlers.ChromeHandlers
import com.pickel.pickarecipe.bridge.handlers.NotificationPermission
import com.pickel.pickarecipe.bridge.handlers.ThemeHost
import com.pickel.pickarecipe.bridge.webViewUserAgent
import com.pickel.pickarecipe.cook.CookChrome
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.timers.KitchenTimers
import com.pickel.pickarecipe.timers.TimerState
import com.pickel.pickarecipe.timers.TimerTap
import com.pickel.pickarecipe.timers.TimerWire
import com.pickel.pickarecipe.launch.LaunchActivity
import com.pickel.pickarecipe.more.MoreFragment
import com.pickel.pickarecipe.nav.AuthExpiredResult
import com.pickel.pickarecipe.nav.FirstLoad
import com.pickel.pickarecipe.nav.BackOwner
import com.pickel.pickarecipe.nav.MoreScreenFactory
import com.pickel.pickarecipe.nav.NavIntercept
import com.pickel.pickarecipe.nav.PathConfig
import com.pickel.pickarecipe.nav.PathConfigLoader
import com.pickel.pickarecipe.nav.PopStep
import com.pickel.pickarecipe.nav.Presentation
import com.pickel.pickarecipe.nav.Retention
import com.pickel.pickarecipe.nav.ScreenHost
import com.pickel.pickarecipe.nav.ShellHost
import com.pickel.pickarecipe.nav.TabFragment
import com.pickel.pickarecipe.nav.ToastDeduper
import com.pickel.pickarecipe.nav.WebScreenFragment
import com.pickel.pickarecipe.nav.WebSessionGate
import com.pickel.pickarecipe.nav.WebSheetFragment
import com.pickel.pickarecipe.nav.feel.FilesOwner
import com.pickel.pickarecipe.nav.feel.InsetController
import com.pickel.pickarecipe.nav.feel.Motion
import com.pickel.pickarecipe.nav.feel.keepLabelsOnOneLine
import com.pickel.pickarecipe.nav.feel.RefreshHost
import com.pickel.pickarecipe.nav.feel.ReselectStep
import com.pickel.pickarecipe.nav.feel.ScreenChrome
import com.pickel.pickarecipe.nav.feel.StatusBars
import com.pickel.pickarecipe.nav.feel.reselectStep
import com.pickel.pickarecipe.nav.feel.scrollTopScript
import com.pickel.pickarecipe.nav.backOwner
import com.pickel.pickarecipe.nav.popStep
import com.pickel.pickarecipe.nav.stackOddities
import com.pickel.pickarecipe.nav.feel.SplashCover
import com.pickel.pickarecipe.nav.feel.wrapLongText
import com.pickel.pickarecipe.nav.feel.NetworkState
import com.pickel.pickarecipe.nav.feel.OfflineBanner
import com.pickel.pickarecipe.nav.feel.PageFiles
import com.pickel.pickarecipe.nav.feel.RendererBudget
import com.pickel.pickarecipe.nav.feel.RendererBudgets
import com.pickel.pickarecipe.server.appUserAgent
import com.pickel.pickarecipe.session.SessionAccess
import com.pickel.pickarecipe.session.safeNext
import com.pickel.pickarecipe.ui.BlockingScreen
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme
import com.pickel.pickarecipe.update.ResumeUpdates
import com.pickel.pickarecipe.voice.MicAsk
import com.pickel.pickarecipe.voice.MicPermission
import com.pickel.pickarecipe.web.PageHost
import com.pickel.pickarecipe.web.ServerMount
import com.pickel.pickarecipe.web.WebPage
import com.pickel.pickarecipe.web.WebViewPool
import com.pickel.pickarecipe.web.pathUnder
import com.pickel.pickarecipe.web.rehandoffNext
import com.pickel.pickarecipe.webview.WebViewVersion
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * The navigator: a bottom tab bar, a back stack per tab, one retained WebView
 * per web screen and one standby. The path configuration decides what each
 * proposed visit becomes (ADR 0001, Option B).
 */
class MainActivity : AppCompatActivity(), ShellHost, ScreenHost, PageHost, RefreshHost, FilesOwner, ThemeHost, NotificationPermission, MicPermission {
    override lateinit var server: String
    override lateinit var userAgent: String
    override lateinit var profile: String
    private lateinit var mount: ServerMount
    private lateinit var loader: PathConfigLoader
    private lateinit var config: PathConfig
    private lateinit var pool: WebViewPool
    private lateinit var tabBar: BottomNavigationView
    private lateinit var tabs: List<String>
    private lateinit var overlayBack: OnBackPressedCallback
    private lateinit var homeBack: OnBackPressedCallback
    private lateinit var gate: WebSessionGate
    private lateinit var session: SessionAccess

    /** The native session this shell started with. */
    private var generation = 0L

    /** Screens whose session handoff failed, for the "Couldn't reconnect" toast's Retry to reload. */
    private val reconnectScreens = LinkedHashSet<String>()
    private val moreScreens: MoreScreenFactory = MoreFragment.Factory

    override val files = PageFiles(this) // P1-4e: restores its picker launches in onCreate

    /** Download results belong to this shell's profile: another account's shell never shows them. */
    override val filesSession: String? get() = if (::profile.isInitialized) profile else null

    /** Set when this activity is leaving for a sign-out or another server: nothing loads again. */
    private var closing = false

    private val pages = HashMap<String, WebPage>()

    /** Pages loading a handoff's one-time URL, until they report where it landed. */
    private val handoffPages = HashSet<WebPage>()
    private val screens = HashMap<String, WebScreenFragment>()
    private val retention = Retention<String>(MAX_SCREENS)
    private val handlers = ChromeHandlers.registry() // P2-2
    private val toasts = ToastDeduper { SystemClock.elapsedRealtime() }
    private val toastQueue = ToastQueue<Toast> { it.key }
    private var toastShown: Snackbar? = null
    private val recovery = AuthRecovery<String> { SystemClock.elapsedRealtime() }
    private val signIn = registerForActivityResult(ActivityResultContracts.StartActivityForResult(), ::signInFinished)
    private var signInOpen = false

    // P2-9: `push.enable` asks here; a recreated activity answers a pending ask with false.
    private var notificationAsk: CompletableDeferred<Boolean>? = null
    private val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        notificationAsk?.complete(granted)
        notificationAsk = null
    }
    private val mic = MicAsk(this) // wave 2: `voice.listen`'s rationale and prompt
    private val standbyBudget = RendererBudget({ SystemClock.elapsedRealtime() }) // P1-4d
    private val screenBudgets = RendererBudgets<String> { SystemClock.elapsedRealtime() } // P1-4d
    private var selected = ""
    private var foreground = false
    private var backgrounded = false
    private var splash: SplashCover? = null // P1-4
    private var insets: InsetController? = null // P1-4 insets
    private val statusBars = StatusBars(this) // P3-3
    private var heldOpen: TimerTap.HeldOpen? = null // P2-7: opens once the first page lands signed in
    private val resumeQueue = ResumeQueue { supportFragmentManager.isStateSaved } // PAR-069, PAR-070
    private var updates: ResumeUpdates? = null // P3-2

    // P2-7: every timer change reaches every loaded page; one that is still loading lists on connect.
    private val timersChanged: (TimerState) -> Unit = { state ->
        val data = TimerWire.snapshot(state)
        (pages.values + listOfNotNull(pool.standby)).forEach { it.emit("timersChanged", data) }
    }

    private val homeTab get() = tabs.first()
    private fun tag(tab: String) = "tab:$tab"
    private fun currentTab() = supportFragmentManager.findFragmentByTag(tag(selected)) as? TabFragment

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        // P1-4d: before super.onCreate restores any tab, so the first start load sees offline.
        NetworkState.seed(this)
        session = appGraph.session
        generation = session.generation
        val start = shellStart(intent.getStringExtra(EXTRA_BASE_URL)?.trimEnd('/'), session.server, session.profile, multiProfile())
            .takeIf { session.generation == generation } ?: ShellStart.Relaunch
        // Nothing restored unless this shell runs: a blocked or relaunched one has no tabs to put them in.
        super.onCreate(savedInstanceState.takeIf { start is ShellStart.Run })
        when (start) {
            ShellStart.UpdateWebView -> return showUpdateWebView()
            ShellStart.Relaunch -> {
                // Process death, or the session ended: LaunchActivity restores it, or signs in, before any WebView.
                // P2-7: a timer tap on a cold start rides along to startup's checks.
                startActivity(LaunchActivity.startIntent(this, TimerTap.held(intent)))
                finish()
                return
            }
            is ShellStart.Run -> {
                server = start.server
                profile = start.profile
            }
        }
        appGraph.profiles.bind(profile)
        mount = ServerMount(server)
        // Bound to this session: a handoff minted after another sign-in never loads in this profile.
        gate = appGraph.sessionGate.bound(generation)
        // From the session state, so a revoked or replaced session is never missed while this runs.
        lifecycleScope.launch { session.signedOut.collect { leave { Intent(this@MainActivity, LaunchActivity::class.java) } } }
        userAgent = webViewUserAgent(WebSettings.getDefaultUserAgent(this), BuildConfig.VERSION_CODE)
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        loader = PathConfigLoader(filesDir, appUserAgent(BuildConfig.VERSION_CODE), bundled = {
            assets.open(BUNDLED_PATH_CONFIG).bufferedReader().use { it.readText() }
        })
        config = loader.current(server)
        lifecycleScope.launch { loader.refresh(server)?.let { config = it } }
        pool = WebViewPool({ WebPage(this, this) }, { server + STANDBY_PATH })
        KitchenTimers.store(this).listen(timersChanged) // P2-7

        setContentView(R.layout.activity_main)
        // A sheet's dialog shows in its onStart; a toast already up moves into it then.
        supportFragmentManager.registerFragmentLifecycleCallbacks(
            object : FragmentManager.FragmentLifecycleCallbacks() {
                override fun onFragmentStarted(fm: FragmentManager, f: Fragment) {
                    if (f is WebSheetFragment) moveToast()
                }
            },
            false,
        )
        if (savedInstanceState == null) splash = SplashCover.attach(this, intent.getLongExtra(EXTRA_SPLASH_DEADLINE, 0L)) // P1-4
        tabBar = findViewById(R.id.tab_bar)
        // P1-4d: offline banner; back online, every page drops the cache-first mode.
        OfflineBanner.attach(this, this, findViewById(R.id.main_root)) { online() }
        // P3-2: the handshake again on each return from the background; a refusal goes back through startup's screens.
        updates = ResumeUpdates(
            this, lifecycleScope, server, findViewById(R.id.main_root), findViewById(R.id.tab_host),
            onReload = ::reloadPages,
            onBlocked = { leave { Intent(this, LaunchActivity::class.java) } },
        )
        setUpTabs()
        setUpInsets()
        setUpBack()
        selectTab(savedInstanceState?.getString(KEY_TAB)?.takeIf { it in tabs } ?: homeTab)
        // P2-7: the cook page a cold-start timer tap held through startup, checked again here; P2-9: or a
        // push's content path. LaunchActivity checked the tap's kind before passing it.
        // PAR-070: a recreation before it opened keeps it.
        val held = if (savedInstanceState == null) intent.getStringExtra(EXTRA_OPEN_PATH) else savedInstanceState.getString(KEY_HELD_OPEN)
        heldOpen = TimerTap.contentPath(held)?.let(TimerTap::HeldOpen)
    }

    private fun setUpTabs() {
        tabs = shownTabs(config).ifEmpty { shownTabs(PathConfig.DEFAULT) }
        tabs.forEachIndexed { order, tab ->
            val (item, label, icon) = TAB_ITEMS.getValue(tab)
            tabBar.menu.add(0, item, order, label).setIcon(icon)
        }
        tabBar.setOnItemSelectedListener { item -> tabOf(item.itemId)?.takeIf { it != selected }?.let { selectTab(it) }; true }
        tabBar.setOnItemReselectedListener { reselected() }
        tabBar.keepLabelsOnOneLine() // P3-1: one line at every font scale
    }

    /** P3-3: the selected tab tapped again pops to its root, or at the root scrolls its page to the top. */
    private fun reselected() {
        val tab = currentTab() ?: return
        when (reselectStep(tab.depth, visiblePage()?.overlayOpen == true)) {
            ReselectStep.POP_TO_ROOT -> tab.popToRoot()
            ReselectStep.SCROLL_TOP -> {
                val page = visiblePage()
                // A web page scrolls itself; the native More list scrolls its own LazyColumn.
                if (page != null) page.evaluate(scrollTopScript(ValueAnimator.areAnimatorsEnabled()))
                else (tab.top as? MoreFragment)?.scrollToTop(animate = !Motion.reduced(this))
            }
            ReselectStep.NONE -> Unit
        }
    }

    private fun shownTabs(config: PathConfig) = config.tabs.map { it.id }.filter { it in TAB_ITEMS }

    private fun tabOf(itemId: Int) = TAB_ITEMS.entries.firstOrNull { it.value.first == itemId }?.key

    private fun selectTab(tab: String, popToRoot: Boolean = false) {
        val fm = supportFragmentManager
        if (fm.isStateSaved) return
        var target = fm.findFragmentByTag(tag(tab)) as? TabFragment
        fm.commitNow {
            setReorderingAllowed(true)
            fm.fragments.filterIsInstance<TabFragment>().filter { it.tabId != tab && !it.isHidden }.forEach { hide(it) }
            target?.let { show(it) } ?: TabFragment.create(tab).also { target = it; add(R.id.tab_host, it, tag(tab)) }
            setPrimaryNavigationFragment(target)
        }
        selected = tab
        TAB_ITEMS[tab]?.first?.let { if (tabBar.selectedItemId != it) tabBar.selectedItemId = it }
        if (popToRoot) target?.popToRoot()
        visibilityChanged()
    }

    private fun setUpInsets() {
        // P1-4 insets: bars and keyboard as padding, CSS variables for fullscreen.
        insets = InsetController(findViewById(R.id.main_root), tabBar, ::visiblePage)
    }

    private fun setUpBack() {
        homeBack = object : OnBackPressedCallback(false) {
            override fun handleOnBackPressed() = selectTab(homeTab)
        }
        onBackPressedDispatcher.addCallback(this, homeBack)
        // Only a committed gesture closes the overlay; a cancelled one sends nothing.
        overlayBack = object : OnBackPressedCallback(false) {
            override fun handleOnBackPressed() {
                visiblePage()?.emit("back")
            }
        }
    }

    private fun updateBack() {
        val tab = currentTab() ?: return
        val owner = backOwner(visiblePage()?.overlayOpen == true, tab.depth, selected, homeTab)
        homeBack.isEnabled = owner == BackOwner.HOME_TAB
        val overlay = owner == BackOwner.WEB_OVERLAY
        if (overlay && !overlayBack.isEnabled) {
            // Re-added so it sits above the tab stacks' own callbacks.
            overlayBack.remove()
            onBackPressedDispatcher.addCallback(this, overlayBack)
        }
        overlayBack.isEnabled = overlay
        sheet()?.overlayChanged()
    }

    private fun sheet() = (supportFragmentManager.findFragmentByTag(WebSheetFragment.TAG) as? WebSheetFragment)
        ?.takeIf { it.isAdded && !it.isRemoving }

    private fun visibleScreen(): WebScreenFragment? = sheet()?.screen ?: currentTab()?.top as? WebScreenFragment

    private fun visiblePage(): WebPage? = visibleScreen()?.let { pages[it.screenId] }

    private fun screenChrome() = when {
        sheet() != null -> ScreenChrome.SHEET
        visibleScreen()?.fullscreen == true -> ScreenChrome.FULLSCREEN
        else -> ScreenChrome.PAGE
    }

    /** P3-3: the visible page's `theme.set`. */
    override fun webThemeReported(light: Boolean) {
        statusBars.webLight = light
        statusBars.apply(screenChrome())
    }

    private fun idOf(page: WebPage) = pages.entries.firstOrNull { it.value === page }?.key

    // ScreenHost

    override fun attachPage(screen: WebScreenFragment): WebPage {
        val id = screen.screenId
        screens[id] = screen
        pages[id]?.let {
            retention.shown(id)
            return it
        }
        val page = WebPage(this, this, screenBudgets.of(id))
        pages[id] = page
        retention.loaded(id, screen.isRoot)
        loadScreen(page, screen.url, screen.scroll)
        trim()
        return page
    }

    /** Until this session's first handoff has landed, every load goes through the gate, which shares one mint. */
    private fun loadScreen(page: WebPage, url: String, scroll: Int) {
        if (closing || pages.values.none { it === page }) return
        if (gate.webSignedIn(server)) {
            page.load(url, scroll = scroll)
            return
        }
        lifecycleScope.launch {
            val first = gate.prepareFirstLoad(server, pathUnder(server, url))
            when {
                closing || pages.values.none { it === page } -> if (first != null) gate.handoffFinished(server, null, ok = false)
                first != null -> carry(page, first, url, scroll)
                else -> page.load(url, scroll = scroll)
            }
        }
    }

    /** Loads a minted handoff; it counts once [page] lands on content, and a retry loads [fallback]. */
    private fun carry(page: WebPage, load: FirstLoad, fallback: String, scroll: Int?) {
        if (load.headers.isEmpty()) {
            page.load(load.url, scroll = scroll)
            return
        }
        handoffPages += page
        if (!page.load(load.url, load.headers, scroll, fallback)) handoffEnded(page, null, ok = false)
    }

    private fun handoffEnded(page: WebPage, url: String?, ok: Boolean) {
        if (handoffPages.remove(page)) gate.handoffFinished(server, url, ok)
    }

    override fun reload(page: WebPage, url: String, scroll: Int) {
        handoffEnded(page, null, ok = false)
        if (page === pool.standby) page.load(url, scroll = scroll) else loadScreen(page, url, scroll)
    }

    override fun detachPage(screen: WebScreenFragment) {
        pages[screen.screenId]?.view?.let { (it.parent as? ViewGroup)?.removeView(it) }
        screens.remove(screen.screenId)
    }

    override fun screenRemoved(screenId: String) {
        retention.removed(screenId)
        pages.remove(screenId)?.let {
            handoffEnded(it, null, ok = false)
            it.destroy()
        }
        screenBudgets.removed(screenId) // P1-4d
        recovery.removed(screenId).forEach(::reload)
    }

    override fun visibilityChanged() {
        if (!::tabs.isInitialized) return
        val visible = visibleScreen()
        val page = if (foreground) visible?.let { pages[it.screenId] } else null
        pages.values.forEach { it.setShown(it === page) }
        pool.standby?.setShown(false)
        visible?.let { retention.shown(it.screenId) }
        // P1-4 insets: the controller derives the tab bar from fullscreen and the keyboard.
        insets?.fullscreen = visible?.fullscreen == true && sheet() == null
        if (foreground) CookChrome.apply(this, visible?.fullscreen == true) // P2-6: immersive, landscape
        statusBars.apply(screenChrome()) // P3-3
        insets?.export(force = true) // P1-4 insets
        updateBack()
        // QA bug D: checked once the change's animations are over.
        tabBar.removeCallbacks(stackCheck)
        tabBar.postDelayed(stackCheck, STACK_CHECK_MS)
    }

    private val stackCheck = Runnable { logStackedPages() }

    /**
     * QA bug D, diagnostics only. The fixes so far cover pushes; a root tab
     * with nothing pushed has no known cause, so this records what it shows:
     * pages and WebViews on screen outside a sheet, the standby in a window,
     * or a splash cover left behind ([stackOddities]), with each tab's and
     * screen's hidden flag, view visibility and alpha. Paths without queries.
     */
    private fun logStackedPages() {
        if (!foreground || closing) return
        val inSheet = sheet()?.screen?.let { pages[it.screenId] }
        val shown = pages.values.count { it !== inSheet && it.view.isShown }
        val oddities = stackOddities(
            pagesShown = shown,
            webViewsShown = webViewsShown(window.decorView),
            standbyInWindow = pool.standby?.view?.isAttachedToWindow == true,
            coverLeft = splash?.lingering == true,
        )
        if (oddities.isEmpty()) return
        val state = supportFragmentManager.fragments.filterIsInstance<TabFragment>().joinToString("; ") { tab ->
            val stack = tab.childFragmentManager.fragments.joinToString { f ->
                val name = (f as? WebScreenFragment)?.let { pages[it.screenId]?.path?.substringBefore('?') } ?: f.javaClass.simpleName
                "$name hidden=${f.isHidden} removing=${f.isRemoving} v=${f.view?.visibility} a=${f.view?.alpha}"
            }
            "${tab.tabId} hidden=${tab.isHidden} v=${tab.view?.visibility} [$stack]"
        }
        AppLog.w("Stack", "${oddities.joinToString()}: $state")
    }

    private fun webViewsShown(view: View): Int = when {
        !view.isShown -> 0
        view is WebView -> 1
        view is ViewGroup -> (0 until view.childCount).sumOf { webViewsShown(view.getChildAt(it)) }
        else -> 0
    }

    override fun rootFor(tab: String): Fragment {
        val root = config.root(tab) ?: return moreScreens.create()
        return WebScreenFragment.create(server + root, config.route(root).titleKey, root = true)
    }

    override fun titleFor(key: String?): CharSequence? = TITLES[key]?.let(::getString)

    /** Unloads the least recently shown screens past the cap; they reload their URL and scroll when shown. */
    private fun trim(all: Boolean = false) {
        val visible = setOfNotNull(visibleScreen()?.screenId)
        for (id in retention.trim(visible, all)) {
            val page = pages.remove(id) ?: continue
            screens[id]?.let {
                it.url = page.restartUrl.ifEmpty { it.url }
                it.scroll = page.scrollY
            }
            handoffEnded(page, null, ok = false)
            (page.view.parent as? ViewGroup)?.removeView(page.view)
            page.destroy()
        }
    }

    // Routing

    /** [path] is the document's own, origin-relative; one outside the mount opens externally. */
    private fun propose(page: WebPage, path: String, action: String) {
        if (page !== visiblePage()) return
        val route = mount.route(path)
        if (route != null) route(route, action, page) else ServerMount.normalise(path)?.let { openExternal(mount.origin + it) }
    }

    private fun route(path: String, action: String = "advance", from: WebPage? = null) {
        if (action == "pop" && from != null) return pop(path, from) // P2-2
        val route = config.route(path)
        when (route.presentation) {
            Presentation.PUSH ->
                if (action == "replace" && from != null) navigateIn(from, path) else push(path, route.titleKey, fullscreen = false)
            Presentation.FULLSCREEN -> push(path, route.titleKey, fullscreen = true)
            Presentation.REPLACE_ROOT -> replaceRoot(route.tab?.takeIf { it in tabs } ?: selected, path)
            Presentation.MODAL -> if (!supportFragmentManager.isStateSaved) {
                sheet()?.dismiss()
                WebSheetFragment.create(WebScreenFragment.create(server + path, route.titleKey))
                    .show(supportFragmentManager, WebSheetFragment.TAG)
            }
            Presentation.EXTERNAL -> openExternal(server + path)
            Presentation.NATIVE_AUTH -> nativeAuth(path)
            Presentation.NONE -> Unit
        }
    }

    /** P2-2 `pop`: the top screen goes; with nothing below it, [path] replaces it ([popStep]). */
    private fun pop(path: String, from: WebPage) {
        if (supportFragmentManager.isStateSaved) {
            // PAR-069: done on resume instead of dropped, while the page that asked is still on screen.
            return resumeQueue.run(KEY_POP) { if (from === visiblePage()) pop(path, from) }
        }
        val tab = currentTab() ?: return
        when (popStep(sheet() != null, tab.depth)) {
            PopStep.DISMISS_SHEET -> sheet()?.dismiss()
            PopStep.POP -> tab.childFragmentManager.popBackStack()
            PopStep.REPLACE -> route(path, "replace", from)
        }
    }

    /** [path] is a route; the page gets it as a bridge path, and loads it cold if `navigate` isn't confirmed. */
    private fun navigateIn(page: WebPage, path: String) {
        page.navigate(mount.bridgePath(path), "replace") { page.load(server + path) }
    }

    /** A push stays on the current tab; it takes the standby when its document is ready. */
    private fun push(path: String, titleKey: String?, fullscreen: Boolean) {
        val tab = currentTab() ?: return
        if (supportFragmentManager.isStateSaved) return
        sheet()?.dismiss()
        val screen = WebScreenFragment.create(server + path, titleKey, fullscreen = fullscreen)
        pool.take()?.let { warm ->
            warm.title = null
            warm.budget = screenBudgets.of(screen.screenId) // P1-4d
            pages[screen.screenId] = warm
            retention.loaded(screen.screenId, root = false)
            navigateIn(warm, path)
            trim()
        }
        tab.push(screen)
    }

    private fun replaceRoot(tab: String, path: String) {
        sheet()?.dismiss()
        selectTab(tab, popToRoot = true)
        val root = currentTab()?.let { it.childFragmentManager.fragments.firstOrNull() } as? WebScreenFragment ?: return
        val page = pages[root.screenId] ?: return
        if (page.path != path && page.url.isNotEmpty()) navigateIn(page, path)
    }

    private fun openExternal(url: String) {
        try {
            CustomTabsIntent.Builder().build().launchUrl(this, url.toUri())
        } catch (e: ActivityNotFoundException) {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, url.toUri()))
            } catch (e: ActivityNotFoundException) {
                // Nothing on the device opens web links.
            }
        }
    }

    /** A navigation the gate wants signed in again; the page stays where it was if it can't be. */
    private fun rehandoff(page: WebPage, next: String) {
        lifecycleScope.launch {
            val load = gate.rehandoff(server, next) { wait -> if (idOf(page) != null) page.showReconnecting(wait) }
            page.hideReconnecting()
            when {
                closing -> Unit
                load == null -> noHandoff(next, setOfNotNull(idOf(page)))
                idOf(page) != null -> carry(page, load, server + safeNext(next), scroll = null)
            }
        }
    }

    private fun sessionCurrent() = session.server == server && session.generation == generation

    /**
     * The gate has no handoff. While the native session is still current that
     * is a failed reconnect (offline, a 5xx, a long 429 or the 30 s throttle),
     * never a sign-out: Retry reloads [screens], and their next expiry
     * recovers again. Otherwise the session is gone and sign-in is needed.
     */
    private fun noHandoff(path: String, screens: Set<String>) {
        if (!sessionCurrent()) return nativeAuth(path)
        reconnectScreens += screens
        offerToast(Toast(KEY_RECONNECT, getString(R.string.reconnect_failed), error = true, action = R.string.error_retry, onAction = ::reconnect))
    }

    /** P3-1: a screen loaded again; once none waits for a reconnect, the "Couldn't reconnect" toast goes. */
    private fun reconnected(page: WebPage) {
        idOf(page)?.let(reconnectScreens::remove)
        if (reconnectScreens.none { it in pages } && toastQueue.withdraw(KEY_RECONNECT)) {
            val bar = toastShown
            toastShown = null // its onDismissed then neither shows it again nor advances the queue
            bar?.dismiss()
            toastQueue.dismissed()?.let(::present)
        }
    }

    /**
     * P1-4d: back online, pages with a network error reload. P3-1: so do the screens a
     * failed reconnect left waiting, as the toast's Retry would, so "Couldn't reconnect"
     * goes without a tap; a screen that reloads for its error is not loaded twice.
     */
    private fun online() {
        val reloaded = pages.filterValues { it.networkBack() }.keys
        pool.standby?.networkBack()
        reconnectScreens -= reloaded
        reconnect()
    }

    private fun reconnect() {
        if (closing) return
        val ids = reconnectScreens.toList()
        reconnectScreens.clear()
        ids.forEach(::reload)
    }

    /** See [AuthRecovery]: each WebView recovers in place, and one burst shares one recovery. */
    private fun authExpired(page: WebPage) {
        if (pool.discard(page)) return
        val id = idOf(page) ?: return
        val path = page.path
        when (recovery.expired(id)) {
            AuthRecovery.Step.RECOVER -> lifecycleScope.launch {
                val attempt = recovery.attempt
                val result = gate.onAuthExpired(server, path) { wait ->
                    // A wait for Retry-After shows in this tab, and the burst doesn't time out under it.
                    if (recovery.isCurrent(attempt)) {
                        recovery.gateWaiting(wait.ms)
                        if (pages[id] === page) page.showReconnecting(wait)
                    }
                }
                page.hideReconnecting()
                // The mint's 401 on a current session: the device was revoked, and its sign-out retired the profile.
                if (result == AuthExpiredResult.SignedOut) return@launch signOut()
                if (closing || !recovery.isCurrent(attempt)) return@launch
                when {
                    result !is AuthExpiredResult.Load ->
                        if (sessionCurrent()) noHandoff(path, recovery.failed()) else if (recovery.gateEmpty()) nativeAuth(path)
                    pages[id] === page -> {
                        // Done once the load, or the server's redirect from the handoff, lands on the content path.
                        recovery.gateLoaded(setOf(server + path, server + safeNext(path)))
                        carry(page, result.load, server + safeNext(path), page.scrollY)
                    }
                    else -> recovery.gateLoaded(emptySet()).forEach(::reload)
                }
            }
            // The gate's load didn't hold.
            AuthRecovery.Step.SIGN_IN -> if (sessionCurrent()) noHandoff(path, recovery.failed()) else nativeAuth(path)
            AuthRecovery.Step.WAIT -> Unit
        }
    }

    /** P3-2: every loaded screen reloads its own URL where it was; the standby refills with the new build. */
    private fun reloadPages() {
        if (closing) return
        pages.keys.toList().forEach(::reload)
        pool.drop()
        if (standbyBudget.allowed) pool.refill()
    }

    /** The screen's own URL again, where it was scrolled to. */
    private fun reload(id: String) {
        val page = pages[id] ?: return
        val url = page.restartUrl.ifEmpty { screens[id]?.url ?: return }
        loadScreen(page, url, page.scrollY)
    }

    override suspend fun request(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return false // the system switch, not a prompt
        notificationAsk?.let { return it.await() }
        val ask = CompletableDeferred<Boolean>().also { notificationAsk = it }
        notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        return ask.await()
    }

    override suspend fun requestMic(): Boolean = mic.requestMic()

    private fun signInFinished(result: ActivityResult) {
        signInOpen = false
        val picked = result.data?.getStringExtra(LaunchActivity.EXTRA_SERVER)?.trimEnd('/')
        if (picked != null && picked != server) return leave { intent(this, picked) }
        val signedIn = result.resultCode == RESULT_OK
        recovery.signInFinished(signedIn).forEach(::reload)
        if (!signedIn) showSignInNeeded()
    }

    // PageHost

    override fun intercept(page: WebPage, request: WebResourceRequest): Boolean {
        val url = request.url.toString()
        if (closing || request.url.scheme != "http" && request.url.scheme != "https") return true
        // Another origin, or the same origin outside the mount: not this server's app.
        val route = mount.routeOf(url) ?: run {
            if (request.hasGesture()) openExternal(url)
            return true
        }
        return when (val decision = gate.classify(server, url)) {
            NavIntercept.Proceed -> {
                val external = config.route(route).presentation == Presentation.EXTERNAL
                if (external) openExternal(url)
                external
            }
            // To this tab's own page, pushState included: the gate's path is the last real navigation of any tab.
            is NavIntercept.Rehandoff -> true.also { rehandoff(page, rehandoffNext(server, page.restartUrl, decision.next)) }
            // Never the web login page: a web sign-in here would put another account in this profile.
            NavIntercept.NeedsSignIn -> true.also { noHandoff(page.path, setOfNotNull(idOf(page))) }
            NavIntercept.SignOut -> true.also { signOut() }
        }
    }

    override fun onUrlChanged(page: WebPage) {
        idOf(page)?.let { screens[it]?.url = page.url }
    }

    override fun onRendererGone(page: WebPage) {
        // P1-4d: the standby is dropped and refilled within its own budget; a screen rebuilds itself.
        if (pool.discard(page)) {
            if (standbyBudget.onDeath()) pool.refill()
        } else {
            handoffEnded(page, null, ok = false)
            page.rendererGone()
        }
    }

    override fun onOverlayClosed(page: WebPage) {
        if (page === visiblePage()) updateBack() // P1-4d
    }

    override fun onPageFinished(page: WebPage, url: String, ok: Boolean) {
        handoffEnded(page, url, ok)
        idOf(page)?.let { id -> recovery.finished(id, url, ok).forEach(::reload) } ?: return
        if (ok) reconnected(page)
        // P2-7: a held cold-start timer tap opens after the first handoff landed, so it loads with the cookie.
        // PAR-070: a load that lands while the state is saved opens it on resume; until then it is still held.
        if (heldOpen != null) resumeQueue.run(KEY_HELD_OPEN) { heldOpen?.take(server, url, ok)?.let { heldOpen = null; openPath(it) } }
    }

    override fun onForeignDocument(page: WebPage, url: String, getable: Boolean) {
        if (getable) openExternal(url) else offerToast(Toast(KEY_FOREIGN, getString(R.string.web_external_blocked), error = true))
    }

    override fun onMessage(page: WebPage, envelope: Envelope) {
        if (closing) return
        if (envelope.component != BridgeCodec.APP) return component(page, envelope)
        // P1-9: a root event with a registry handler (`localeChanged`) is answered there.
        if (handlers.dispatch(envelope, bridgeContext(page), page.replier(envelope))) return
        // A send() waits for exactly this, so it goes out before anything the event sets off.
        page.reply(envelope, rootReply(envelope.event))
        when (envelope.event) {
            "visitProposed" -> envelope.string("path")?.let {
                propose(page, it, envelope.string("action") ?: "advance")
            }
            "visitRendered" -> if (page !== pool.standby) {
                handoffEnded(page, page.url, ok = true)
                splash?.release() // P1-4
                // QA bug D: a cold start that stays on its root tab is checked too, once the cover has faded.
                tabBar.removeCallbacks(stackCheck)
                tabBar.postDelayed(stackCheck, STACK_CHECK_MS)
                if (page === visiblePage()) insets?.export(page, force = true) // P1-4 insets
                if (!pool.enabled) pool.enable() else if (standbyBudget.allowed) pool.refill()
            }
            "overlayState" -> if (page === visiblePage()) updateBack()
            "auth.expired" -> authExpired(page)
            "refreshDone" -> idOf(page)?.let { screens[it]?.refreshDone() } // P1-4c
        }
    }

    private fun bridgeContext(page: WebPage) =
        BridgeContext(this, page.view, page === visiblePage(), { event, data -> page.emitWhenReady(event, data) }, page::onDocumentGone)

    private fun component(page: WebPage, envelope: Envelope) {
        if (handlers.dispatch(envelope, bridgeContext(page), page.replier(envelope))) return // P2-2; QA bug E: bound to this document
        val handled = when ("${envelope.component}.${envelope.event}") {
            "page.title" -> true.also {
                page.title = envelope.string("title")
                idOf(page)?.let { id -> screens[id]?.showTitle(page.title) }
            }
            "toast.show" -> true.also { showToast(envelope) }
            else -> false
        }
        page.reply(envelope, if (handled) JsonObject(emptyMap()) else buildJsonObject { put("error", "unsupported") })
    }

    private fun showToast(envelope: Envelope) {
        val message = envelope.string("message") ?: return
        val key = envelope.string("key") ?: message
        if (!toasts.shouldShow(key)) return
        offerToast(Toast(key, message, error = envelope.string("kind") == "error"))
    }

    private class Toast(
        val key: String,
        val message: String,
        val error: Boolean,
        val action: Int = R.string.toast_dismiss,
        val onAction: () -> Unit = {},
    )

    private fun offerToast(toast: Toast) {
        toastQueue.offer(toast)?.let(::present)
    }

    /**
     * The open sheet's own window while it is up: the sheet takes every touch,
     * so a toast behind it can't be reached without dismissing the sheet.
     */
    private fun toastParent(): View = sheet()?.dialog?.takeIf { it.isShowing }?.window?.decorView ?: findViewById(R.id.tab_host)

    /** An error stays until dismissed; the next toast waits for it. */
    private fun present(toast: Toast) {
        if (isDestroyed) return
        val parent = toastParent()
        val bar = Snackbar.make(parent, toast.message, if (toast.error) Snackbar.LENGTH_INDEFINITE else Snackbar.LENGTH_LONG).wrapLongText()
        if (parent.id == R.id.tab_host && tabBar.isVisible) bar.anchorView = tabBar
        if (toast.error) bar.setAction(toast.action) { toast.onAction() }
        bar.addCallback(object : Snackbar.Callback() {
            override fun onDismissed(transientBottomBar: Snackbar?, event: Int) {
                if (toastShown !== bar) return
                toastShown = null
                // Nothing here dismisses it but a window coming or going: it shows again where it can be reached.
                if (event == DISMISS_EVENT_MANUAL) present(toast) else toastQueue.dismissed()?.let(::present)
            }
        })
        toastShown = bar
        bar.show()
    }

    /** A sheet came up over the toast on screen: the toast moves into it. */
    private fun moveToast() {
        val bar = toastShown ?: return
        if (bar.view.rootView !== toastParent().rootView) bar.dismiss()
    }

    // P1-4c RefreshHost
    override fun pullToRefresh(path: String): Boolean = config.route(path).pullToRefresh

    // ShellHost

    override fun openPath(path: String) = route(path)

    /**
     * Native sign-out. Every WebView closes and this account's profile is
     * deleted once none is left. The sign-out is noted on disk before the
     * session ends, so a process that dies now restores nothing; then
     * LaunchActivity's sign-out entry ends the native session, once, and
     * shows sign-in.
     */
    override fun signOut() {
        // Also when an expiry already ended the session: the user asked for this account's data to go.
        val retired = if (::profile.isInitialized) profile else null
        retired?.let(appGraph.profiles::retire)
        leave {
            // An I/O failure: the sign-out below still retires it and clears the session.
            retired?.let { runCatching { appGraph.sessionManager.noteSignOut(it) } }
            LaunchActivity.signOutIntent(this)
        }
    }

    /**
     * Back to the server picker. Picking the same server and account again
     * keeps the profile; another one's shell deletes it (see [ProfileJanitor.bind]).
     */
    override fun changeServer() = leave { LaunchActivity.changeServerIntent(this) }

    /** Closes this shell, every WebView with it, then starts what [next] returns. */
    private fun leave(next: suspend () -> Intent) {
        if (closing) return
        closing = true
        destroyPages()
        lifecycleScope.launch(NonCancellable) {
            startActivity(next())
            finish()
        }
    }

    private fun destroyPages() {
        for (page in pages.values) {
            handoffEnded(page, null, ok = false)
            (page.view.parent as? ViewGroup)?.removeView(page.view)
            page.destroy()
        }
        pages.clear()
        if (::pool.isInitialized) pool.close()
    }

    /** Fails closed: without per-account profiles nothing loads, so nothing lands in the default profile. */
    private fun showUpdateWebView() = setContent {
        PickARecipeTheme {
            Surface(Modifier.fillMaxSize()) {
                BlockingScreen(R.string.webview_profiles_title, R.string.startup_webview_body) {
                    Button({ WebViewVersion.openStorePage(this@MainActivity) }) { Text(stringResource(R.string.startup_open_play)) }
                    OutlinedButton({ if (multiProfile()) recreate() }) { Text(stringResource(R.string.startup_retry)) }
                }
            }
        }
    }

    private fun multiProfile() = runCatching { WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE) }.getOrDefault(false)

    /**
     * Native sign-in screens come with P1-2, so for now this only says a
     * sign-in is needed, and keeps saying it: nothing reloads and nothing opens
     * by itself. [path] is where the user was; P1-2's sign-in may use it.
     */
    override fun nativeAuth(path: String) = showSignInNeeded()

    private fun showSignInNeeded() = offerToast(
        Toast(KEY_SIGNED_OUT, getString(R.string.auth_signed_out), error = true, action = R.string.auth_sign_in, onAction = ::openSignIn),
    )

    /** LaunchActivity over this activity: every screen stays, and the waiting ones reload only after a real sign-in. */
    private fun openSignIn() {
        if (signInOpen) return
        signInOpen = true
        signIn.launch(LaunchActivity.signInIntent(this))
    }

    // Lifecycle

    override fun onStart() {
        super.onStart()
        foreground = true
        KitchenTimers.resumed(this) // exact alarms granted while away take over
        updates?.foregrounded(backgrounded)
        if (backgrounded && ::pool.isInitialized) {
            (pages.values + listOfNotNull(pool.standby)).forEach { it.emitWhenReady("appResumed") }
            timersChanged(KitchenTimers.state(this)) // P2-7: timers that ended while away
        }
        visibilityChanged()
    }

    // The manifest keeps the activity, and its WebViews, through rotation, fold and resize;
    // a fold or unfold can change whether the screen counts as large for CookChrome's orientation.
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (foreground && ::tabs.isInitialized) CookChrome.apply(this, visibleScreen()?.fullscreen == true)
    }

    /** P2-7: a tap on a timer notification opens its cook page, unless it is already on screen. */
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val path = TimerTap.path(intent, server) ?: return
        if (visiblePage()?.path?.substringBefore('?') != path) openPath(path)
    }

    override fun onStop() {
        foreground = false
        backgrounded = true
        visibilityChanged()
        super.onStop()
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        if (level >= ComponentCallbacks2.TRIM_MEMORY_BACKGROUND && ::pool.isInitialized) {
            pool.drop()
            trim(all = true)
        }
    }

    override fun onPostResume() {
        super.onPostResume()
        KitchenTimers.resumed(this) // P3-1: a notification grant from the prompt over this activity posts the countdowns
        resumeQueue.resumed() // PAR-069, PAR-070
    }

    override fun onSaveInstanceState(outState: Bundle) {
        for ((id, page) in pages) screens[id]?.scroll = page.scrollY
        outState.putString(KEY_TAB, selected)
        heldOpen?.pending?.let { outState.putString(KEY_HELD_OPEN, it) } // PAR-070
        super.onSaveInstanceState(outState)
    }

    override fun onDestroy() {
        KitchenTimers.store(this).unlisten(timersChanged) // P2-7
        destroyPages()
        super.onDestroy()
    }

    companion object {
        private const val EXTRA_BASE_URL = "com.pickel.pickarecipe.extra.BASE_URL"
        private const val EXTRA_SPLASH_DEADLINE = "com.pickel.pickarecipe.extra.SPLASH_DEADLINE"
        private const val EXTRA_OPEN_PATH = "com.pickel.pickarecipe.extra.OPEN_PATH"
        private const val KEY_TAB = "selected_tab"
        private const val KEY_HELD_OPEN = "held_open"
        private const val KEY_POP = "pop"
        private const val BUNDLED_PATH_CONFIG = "json/path-configuration.json"
        private const val KEY_SIGNED_OUT = "native:signedOut"
        private const val KEY_RECONNECT = "native:reconnect"
        private const val STACK_CHECK_MS = 1_000L
        private const val KEY_FOREIGN = "native:foreignDocument"

        /** ADR 0001: four tab roots and four deeper screens, plus the standby. */
        const val MAX_SCREENS = 8

        /** The SPA shell the standby preloads; never a push's target route. */
        private const val STANDBY_PATH = "/"

        private val TAB_ITEMS = mapOf(
            "extract" to Triple(R.id.tab_extract, R.string.tab_extraction, R.drawable.ic_tab_extract),
            "library" to Triple(R.id.tab_library, R.string.tab_library, R.drawable.ic_tab_library),
            "planner" to Triple(R.id.tab_planner, R.string.tab_planner, R.drawable.ic_tab_planner),
            "shopping" to Triple(R.id.tab_shopping, R.string.tab_shopping, R.drawable.ic_tab_shopping),
            "more" to Triple(R.id.tab_more, R.string.nav_more, R.drawable.ic_tab_more),
        )

        /** `title_key` values in contracts/parity.yaml. */
        private val TITLES = mapOf(
            "nav.extract" to R.string.nav_extract,
            "nav.extraction" to R.string.nav_extraction,
            "nav.library" to R.string.nav_library,
            "nav.planner" to R.string.nav_planner,
            "nav.shopping" to R.string.nav_shopping,
            "nav.import" to R.string.nav_import,
            "nav.cookLog" to R.string.nav_cook_log,
            "nav.tasks" to R.string.nav_tasks,
            "nav.settings" to R.string.nav_settings,
            "nav.jobProgress" to R.string.nav_job_progress,
            "cook.title" to R.string.cook_title,
            "share.sharedWithYou" to R.string.share_shared_with_you,
        )

        /**
         * [splashDeadline]: `elapsedRealtime` at which the launch splash ends; 0, or passed, shows no cover.
         * [openPath]: a cook page to open over the home tab (P2-7, a cold-start timer tap).
         */
        fun intent(context: Context, baseUrl: String, splashDeadline: Long = 0L, openPath: String? = null): Intent =
            Intent(context, MainActivity::class.java)
                .putExtra(EXTRA_BASE_URL, baseUrl)
                .putExtra(EXTRA_SPLASH_DEADLINE, splashDeadline)
                .putExtra(EXTRA_OPEN_PATH, openPath)
    }
}
