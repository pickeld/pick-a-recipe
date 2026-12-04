package com.pickel.pickarecipe.web

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.net.http.SslError
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.SslErrorHandler
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import androidx.webkit.JavaScriptReplyProxy
import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.Envelope
import com.pickel.pickarecipe.bridge.Origins
import com.pickel.pickarecipe.bridge.ParBridge
import com.pickel.pickarecipe.cook.WakeLock
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.nav.MintWait
import com.pickel.pickarecipe.nav.ShellHost
import com.pickel.pickarecipe.nav.feel.ErrorOverlay
import com.pickel.pickarecipe.nav.feel.ReconnectBanner
import com.pickel.pickarecipe.nav.feel.FailureKind
import com.pickel.pickarecipe.nav.feel.FilesOwner
import com.pickel.pickarecipe.nav.feel.LoadErrorPolicy
import com.pickel.pickarecipe.nav.feel.LoadFailure
import com.pickel.pickarecipe.nav.feel.NetworkState
import com.pickel.pickarecipe.nav.feel.PageFiles
import com.pickel.pickarecipe.nav.feel.RendererBudget
import com.pickel.pickarecipe.nav.feel.WebFeel
import com.pickel.pickarecipe.session.bindProfile
import com.pickel.pickarecipe.session.profileCookies
import com.pickel.pickarecipe.voice.VoiceBridge
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

interface PageHost {
    /** The canonical server URL from LaunchActivity, without a trailing slash. */
    val server: String
    val userAgent: String

    /** The WebView profile every page of this host uses; never the default one. */
    val profile: String
    fun onMessage(page: WebPage, envelope: Envelope)

    /** shouldOverrideUrlLoading for a main-frame navigation; true cancels it. */
    fun intercept(page: WebPage, request: WebResourceRequest): Boolean
    fun onUrlChanged(page: WebPage)
    fun onRendererGone(page: WebPage)

    /** onPageFinished for a main-frame document of [page], with its final URL; [ok] as [MainFrameLoad.ok] since the last [WebPage.load]. */
    fun onPageFinished(page: WebPage, url: String, ok: Boolean) {}

    /**
     * A main-frame document outside the mount got past [intercept], as a POST
     * does. The page has already stopped it and gone back to its last URL.
     */
    fun onForeignDocument(page: WebPage, url: String, getable: Boolean) {}

    /** P1-4d: [page]'s document went away with its overlay open; Back is no longer the page's. */
    fun onOverlayClosed(page: WebPage) {}

    /** Retry or a renderer rebuild loads [url] again; a host may route it through its session gate. */
    fun reload(page: WebPage, url: String, scroll: Int) {
        page.load(url, scroll = scroll)
    }
}

/**
 * One document in one WebView, inside [view] so a renderer crash can swap
 * the WebView without the screen noticing.
 */
class WebPage(
    private val context: Context,
    private val host: PageHost,
    /** P1-4d: the screen's renderer budget; the host keeps it per screen, so it outlives this page. */
    var budget: RendererBudget = RendererBudget({ SystemClock.elapsedRealtime() }),
) {
    val view = FrameLayout(context).also(WebFeel::container).apply { // P1-4
        // PAR-042: the frame is never a TalkBack stop of its own; the WebView's tree and the overlays in it stay.
        importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        // P3-1: it holds input focus for a pushed screen until the page rendered (see [focusContent]):
        // not a TalkBack node, so the move is silent, and Back never gets focus meanwhile.
        isFocusable = true
        isFocusableInTouchMode = true
        defaultFocusHighlightEnabled = false
        // A tap, a key press or the error view took focus: the wait is over (see [focusContent]).
        setOnFocusChangeListener { _, has -> if (!has) endFocusWait() }
    }
    val mount = ServerMount(host.server)
    val origin: String = mount.origin
    private val profile = host.profile
    private val cookies: CookieManager by lazy { profileCookies(profile) }

    /** The content URL a one-time handoff load stands for, so a retry never replays its code. */
    private var handoffFallback: String? = null

    /** The committed URL; never one outside the mount. */
    var url: String = ""
        private set
    var title: String? = null
    private val overlay = OverlayState { host.onOverlayClosed(this) } // P1-4d
    val overlayOpen: Boolean get() = overlay.open

    private val main = Handler(Looper.getMainLooper())
    private val gate = DocumentGate()
    private val queuedData = HashMap<String, JsonObject>() // P1-9: payloads of the gate's queued events
    private val mainFrame = MainFrameLoad()
    // P1-4e: one generation per document, so a file picker result never reaches a later one;
    // QA bug E: the native dialogs a document opened close with it, and its late replies are dropped.
    private val document = DocumentScope()
    /** Whether the shell shows this page, which the page sees as `document.visibilityState`. */
    var shown = false
        private set
    private var restore: ScrollRestore? = null
    private val restoreStep = Runnable { restoreScroll() }
    private var pendingVisit: String? = null
    private var visitMissed: (() -> Unit)? = null
    private val visitTimeout = Runnable { missVisit() }
    /**
     * P3-1: the bridge path a `navigate` must render before the document sees it is shown.
     * The standby's own first screen ("/") waits to be shown to focus its h1; a push that
     * showed it before the new route rendered (a lazy chunk still loading) had TalkBack
     * read the old screen's title. Held at most [REVEAL_CAP_MS].
     */
    private var revealAfter: String? = null
    /** P3-1: the held visit started, so the next render reveals, even of a route it redirected to. */
    private var revealOnRender = false
    private val revealCap = Runnable { reveal() }
    /** P3-1: the route last loaded or navigated to has rendered (shown, if a reveal held it). */
    private var routeRendered = false
    /** P3-1: [focusContent] waits for [routeRendered] to hand input focus to the WebView. */
    private var focusOnRender = false
    private val focusStep = Runnable { focusWhenSettled() }
    /** Bumped when a poll chain starts, so a script answer from an earlier chain posts no second one. */
    private var focusRun = 0
    /** When [focusWebSoon] started waiting for the web's focus to settle. */
    private var focusWaitStarted = 0L
    /** P3-1: a route that never counts as rendered still gets its hand-off after [RENDER_CAP_MS]. */
    private val focusFallback = Runnable {
        if (focusOnRender) {
            focusOnRender = false
            focusWaitStarted = SystemClock.uptimeMillis() - FOCUS_CAP_MS
            focusWhenSettled()
        }
    }
    /** P3-1: told true while the frame holds input focus for the web, false once that wait ends. */
    private var focusWaiting: ((Boolean) -> Unit)? = null
    /** Whether [focusContent]'s `waiting` was told true and not yet false. */
    val waitingForFocus: Boolean get() = focusWaiting != null
    /** However the hand-off goes (a hung renderer answers no script), Back comes back. */
    private val focusWaitCap = Runnable { endFocusWait() }
    /** P3-1: offline, a route that never renders (its lazy chunk can't load) shows the error view. */
    private val renderCap = Runnable { renderMissed() }

    /** The last main-frame request's URL and method, from the network thread. */
    @Volatile private var mainFrameRequest: Pair<String, String>? = null
    // P1-4d: null only while renderer deaths spent the budget; Retry builds the next one.
    private var webView: WebView? = if (budget.parked) null else build()

    // P1-4d errors: the native error view over this page.
    private val errors = ErrorOverlay(view, { retry(it.url) }, { (host as? ShellHost)?.changeServer() })
    private var lastScroll = 0
    private val reconnect = ReconnectBanner(view)

    /** The session gate waits for the server on this page's behalf; [hideReconnecting] once it answered. */
    fun showReconnecting(wait: MintWait) = reconnect.show(wait)

    fun hideReconnecting() = reconnect.hide()

    /** The path and query under the server, for routing. */
    val path: String get() = pathUnder(host.server, url)

    /** Unsolicited emits wait for onPageFinished and the first visitRendered (see [DocumentGate]). */
    val canEmit: Boolean get() = gate.ready

    val scrollY: Int get() = webView?.scrollY ?: lastScroll

    /** What to load to show this page again: [url], unless that is still a handoff's one-time URL. */
    val restartUrl: String get() = restartTarget(host.server, url, handoffFallback)

    /**
     * [fallback] marks a handoff load: the content URL to retry instead of [target].
     * False when nothing was loaded, because the renderer budget parked the page.
     */
    fun load(target: String, headers: Map<String, String> = emptyMap(), scroll: Int? = null, fallback: String? = null): Boolean {
        url = target
        handoffFallback = fallback
        mainFrame.loading()
        resetDocument()
        dropRestore()
        restore = scroll?.takeIf { it > 0 }?.let { ScrollRestore(it, SystemClock.uptimeMillis()) }
        // P1-4d: out of renderer budget, a navigation only moves the error view's Retry target.
        // A page built for a screen that was unloaded while parked starts parked too.
        if (budget.parked) webView?.let { webView = null; discard(it) }
        val web = webView ?: run {
            scroll?.takeIf { it > 0 }?.let { lastScroll = it }
            errors.show(LoadErrorPolicy.renderer(target))
            return false
        }
        if (!errors.retrying) errors.hide() // P1-4d; P3-1: after Retry, until it renders or fails
        web.settings.cacheMode = LoadErrorPolicy.startCacheMode(NetworkState.offline) // P1-4d, P2-11
        armRenderCap()
        web.loadUrl(target, headers)
        return true
    }

    fun emit(event: String, data: JsonObject = JsonObject(emptyMap())): Boolean {
        val web = webView
        if (!canEmit || web == null) return false
        web.evaluateJavascript(BridgeCodec.emitScript(event, data, url), null)
        return true
    }

    /** Sends [event] now, or once this document is ready if it is still loading; queued again, the last [data] wins. */
    fun emitWhenReady(event: String, data: JsonObject = JsonObject(emptyMap())) {
        if (gate.queue(event)) queuedData[event] = data else emit(event, data)
    }

    /**
     * Runs `navigate` to the bridge [path] and expects that visit to start
     * within [VISIT_CONFIRM_MS]. [onMissed] runs when the document can't take
     * it or never starts it; it should load the screen cold.
     */
    fun navigate(path: String, action: String, onMissed: () -> Unit) {
        val data = buildJsonObject {
            put("path", path)
            put("action", action)
        }
        clearVisit()
        if (!emit("navigate", data)) return onMissed()
        if (ServerMount.sameVisit(path, pathUnder(origin, url))) return
        routeRendered = false
        armRenderCap()
        if (!shown) {
            revealAfter = path
            revealOnRender = false
            main.removeCallbacks(revealCap)
            main.postDelayed(revealCap, REVEAL_CAP_MS)
        }
        pendingVisit = path
        visitMissed = onMissed
        main.postDelayed(visitTimeout, VISIT_CONFIRM_MS)
    }

    /** Replies go out as soon as the request arrives. */
    fun reply(request: Envelope, data: JsonObject) {
        webView?.evaluateJavascript(BridgeCodec.receiveScript(BridgeCodec.reply(request, data, url)), null)
    }

    /** QA bug E: the reply to [request], for a handler that may answer later; dropped once this document is gone. */
    fun replier(request: Envelope): (JsonObject) -> Unit = document.guard { reply(request, it) }

    /** QA bug E: [close] runs when this document goes, a renderer crash included; call the result once it closed by itself. */
    fun onDocumentGone(close: () -> Unit): () -> Unit = document.onGone(close)

    // P1-4 insets: shell-side page styling such as the inset CSS variables.
    fun evaluate(script: String) { webView?.evaluateJavascript(script, null) }

    /** Every WebView not on screen reports `visibilityState` hidden. */
    fun setShown(value: Boolean) {
        if (shown == value) return
        shown = value
        if (value && revealAfter != null) return // P3-1: shown once the navigate renders
        // P3-1 round 5: shown again with the frame still holding focus (the watch stopped while hidden).
        if (value && routeRendered && !focusOnRender && view.isFocused && webView?.hasFocus() == false) pollFocus(0L)
        webView?.let { if (value) it.onResume() else it.onPause() }
    }

    /**
     * P3-1: a pushed screen's content takes input focus, which TalkBack follows, so Back never holds it.
     * The frame holds it first, silently; the WebView gets it only once the route rendered and the web
     * had time to focus its h1. Chromium turns that DOM focus into TalkBack's focus only while the WebView
     * has input focus, and a WebView focused earlier is read as itself: "Webview" with the title of
     * whatever its document showed (the standby's stale "Extraction").
     */
    fun focusContent(web: Boolean = true, waiting: (Boolean) -> Unit = {}) {
        if (errors.failure != null) return errors.focus()
        val webView = webView ?: return
        if (!web || webView.hasFocus()) return
        view.requestFocus()
        // Round 4: TalkBack puts its own focus on the first node of a changed screen while the input
        // focus is on a view it can't read; the screen hides its Back from TalkBack meanwhile.
        if (view.isFocused) {
            endFocusWait()
            focusWaiting = waiting
            waiting(true)
            main.postDelayed(focusWaitCap, RENDER_CAP_MS + FOCUS_CAP_MS)
        }
        if (routeRendered) return focusWebSoon()
        focusOnRender = true
        main.removeCallbacks(focusFallback)
        main.postDelayed(focusFallback, RENDER_CAP_MS)
    }

    /**
     * After the route rendered, the web may still wait up to 3 s for its h1 (data loading, see
     * route-focus.tsx). The WebView takes input focus once the web marked the screen settled, or
     * after [FOCUS_CAP_MS]; an older web without the mark is settled once its h1 has focus.
     */
    private fun focusWebSoon() {
        focusOnRender = false
        main.removeCallbacks(focusFallback)
        focusWaitStarted = SystemClock.uptimeMillis()
        // Round 5: a render after the fallback waits again, so Back stays hidden until this wait is over too.
        if (focusWaiting != null) {
            main.removeCallbacks(focusWaitCap)
            main.postDelayed(focusWaitCap, FOCUS_CAP_MS + FOCUS_GRACE_MS)
        }
        pollFocus(FOCUS_POLL_MS)
    }

    private fun pollFocus(delay: Long) {
        focusRun++
        main.removeCallbacks(focusStep)
        main.postDelayed(focusStep, delay)
    }

    private fun focusWhenSettled() {
        val web = webView ?: return endFocusWait()
        if (!view.isFocused || errors.failure != null) return endFocusWait()
        if (!shown) return // setShown(true) asks again; the cap brings Back back meanwhile
        val timedOut = SystemClock.uptimeMillis() - focusWaitStarted >= FOCUS_CAP_MS
        val generation = document.generation
        val run = focusRun
        web.evaluateJavascript(ROUTE_SETTLED_SCRIPT) { result ->
            if (webView !== web) return@evaluateJavascript endFocusWait()
            if (run != focusRun) return@evaluateJavascript
            // A new document since: the answer was the old one's, so ask the new one.
            if (document.generation != generation) {
                main.postDelayed(focusStep, FOCUS_POLL_MS)
                return@evaluateJavascript
            }
            when (focusHandoff(result, timedOut)) {
                FocusHandoff.WAIT -> main.postDelayed(focusStep, FOCUS_POLL_MS)
                FocusHandoff.FOCUS -> focusWeb()
                FocusHandoff.SKIP -> {
                    // Round 5: Back comes back, but while the frame keeps input focus, a later DOM focus (a late
                    // h1, a dialog, a tapped control) still hands off: Chromium reports it only to a focused WebView.
                    endFocusWait()
                    main.postDelayed(focusStep, FOCUS_WATCH_MS)
                }
            }
        }
    }

    /**
     * Only while the frame still holds input focus: a tap or a key press since then wins. A TalkBack
     * swipe moves only accessibility focus, so it does not stop this. [NamedWebView] keeps its own
     * focus event quiet, so TalkBack hears only Chromium's event for the focused element; with
     * needInitialFocus off, Chromium leaves that element focused instead of moving to the first control.
     */
    private fun focusWeb() {
        if (view.isFocused && errors.failure == null) webView?.requestFocus()
        endFocusWait()
    }

    private fun endFocusWait() {
        val waiting = focusWaiting ?: return
        focusWaiting = null
        main.removeCallbacks(focusWaitCap)
        waiting(false)
    }

    private fun armRenderCap() {
        main.removeCallbacks(renderCap)
        main.postDelayed(renderCap, RENDER_CAP_MS)
    }

    private fun renderMissed() {
        // During Retry the old failure is still set; the queue in ErrorOverlay.show keeps "Trying again…" up.
        if (routeRendered || (errors.failure != null && !errors.retrying) || !NetworkState.offline) return
        reveal()
        errors.show(LoadErrorPolicy.unrendered(url))
    }

    private fun reveal() {
        if (revealAfter == null) return
        revealAfter = null
        revealOnRender = false
        main.removeCallbacks(revealCap)
        if (shown) webView?.onResume()
    }

    /**
     * P1-4d: the current WebView's renderer died. The dead view is detached
     * and invalidated first; within budget a fresh one goes back to the last
     * URL and scroll, otherwise the error view shows and no WebView exists
     * until Retry.
     */
    fun rendererGone() {
        val dead = webView ?: return
        lastScroll = dead.scrollY.takeIf { it > 0 } ?: lastScroll
        webView = null
        discard(dead)
        if (budget.onDeath()) {
            webView = build()
            host.reload(this, restartUrl, lastScroll)
        } else {
            errors.show(LoadErrorPolicy.renderer(url))
        }
    }

    /** P1-4d: back online, the cache stops winning and a network failure retries itself; true when it reloads. */
    fun networkBack(): Boolean {
        webView?.settings?.cacheMode = LoadErrorPolicy.startCacheMode(offline = false)
        // Through the host, as Retry does: a handoff's one-time URL is never loaded again.
        val target = networkRetry(host.server, errors.failure, restartUrl) ?: return false
        host.reload(this, target, lastScroll)
        return true
    }

    fun destroy() {
        dropRestore()
        main.removeCallbacks(revealCap)
        main.removeCallbacks(focusStep)
        main.removeCallbacks(focusFallback)
        main.removeCallbacks(renderCap)
        endFocusWait()
        WakeLock.documentGone(context, view) // P2-6
        VoiceBridge.documentGone(context, view) // wave 2: engines go with the page
        webView?.let(::discard)
        webView = null
    }

    /** P1-4d: Retry is the user's call, so it rebuilds a WebView the budget had parked. */
    private fun retry(target: String) {
        if (webView == null) {
            budget.reset()
            webView = build()
        }
        host.reload(this, retryTarget(host.server, target, restartUrl), lastScroll)
    }

    private fun discard(old: WebView) {
        resetDocument()
        // A view only: a dead renderer's WebView takes no WebView calls but destroy().
        old.setOnScrollChangeListener(null)
        view.removeView(old)
        // Never from inside the dying WebView's own callback.
        main.post { runCatching { old.destroy() } }
    }

    private fun resetDocument() {
        document.reset()
        WakeLock.documentGone(context, view) // P2-6: a new document holds no lease
        VoiceBridge.documentGone(context, view) // wave 2: no speech or listen outlives it
        gate.reset()
        queuedData.clear()
        overlay.reset()
        clearVisit()
        reveal()
        routeRendered = false
    }

    private fun clearVisit() {
        main.removeCallbacks(visitTimeout)
        pendingVisit = null
        visitMissed = null
    }

    private fun missVisit() {
        val missed = visitMissed
        clearVisit()
        missed?.invoke()
    }

    private fun handle(envelope: Envelope, reply: JavaScriptReplyProxy) {
        // P1-4e: a save answers through the sending frame's own proxy, however long it takes.
        val files = (context as? FilesOwner)?.files
        if (files != null && envelope.component == PageFiles.COMPONENT) {
            return files.onBridge(origin, envelope) { ParBridge.reply(reply, envelope, it) }
        }
        if (envelope.component == BridgeCodec.APP) {
            when (envelope.event) {
                "visitStarted" -> {
                    // Another visit in a document that already rendered: the saved offset was for the first.
                    if (gate.ready) dropRestore()
                    confirmVisit(envelope)
                    revealAfter?.let { held -> if (envelope.string("path")?.let { ServerMount.sameVisit(held, it) } == true) revealOnRender = true }
                }
                "visitRendered" -> {
                    confirmVisit(envelope)
                    val held = revealAfter
                    val current = held == null || revealOnRender || envelope.string("path")?.let { ServerMount.sameVisit(held, it) } == true
                    if (current) {
                        reveal()
                        routeRendered = true
                        main.removeCallbacks(renderCap)
                    }
                    gate.rendered().forEach(::emitQueued)
                    if (restore != null) {
                        main.removeCallbacks(restoreStep)
                        main.post(restoreStep)
                    }
                    errors.hide() // P1-4d; P3-1: with focus on the view, the frame takes it back
                    if (current && (focusOnRender || view.isFocused)) focusWebSoon()
                }
                "overlayState" -> overlay.reported(envelope.data["open"]?.toString() == "true")
            }
        }
        host.onMessage(this, envelope)
    }

    private fun emitQueued(event: String) {
        emit(event, queuedData.remove(event) ?: JsonObject(emptyMap()))
    }

    private fun confirmVisit(envelope: Envelope) {
        val expected = pendingVisit ?: return
        if (envelope.string("path")?.let { ServerMount.sameVisit(expected, it) } == true) clearVisit()
    }

    /** Retried until the page is tall enough for the offset, or [ScrollRestore]'s cap passes; then forgotten. */
    private fun restoreScroll() {
        val target = restore ?: return
        val web = webView ?: return
        web.scrollTo(0, target.y)
        if (target.tick(web.scrollY, SystemClock.uptimeMillis())) restore = null else main.postDelayed(restoreStep, SCROLL_RETRY_MS)
    }

    private fun dropRestore() {
        main.removeCallbacks(restoreStep)
        restore = null
    }

    /** After a stopped foreign document: back through history when [lastGood] is the entry before it, else a reload. */
    private fun returnTo(view: WebView, lastGood: String) {
        val history = view.copyBackForwardList()
        val previous = history.currentIndex.takeIf { it > 0 }?.let { history.getItemAtIndex(it - 1)?.url }
        if (view.canGoBack() && previous == lastGood) view.goBack() else if (lastGood.isNotEmpty()) view.loadUrl(lastGood)
    }

    // The web app is the UI; only the server's own origin gets the bridge. The touch listener only watches.
    @SuppressLint("SetJavaScriptEnabled", "ClickableViewAccessibility")
    private fun build(): WebView = NamedWebView(context).apply {
        // Before anything else touches it: this WebView never uses the default profile.
        bindProfile(this, profile)
        layoutParams = FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setSupportMultipleWindows(false)
        // Round 4: focusing the WebView must not move the page's focus (its h1) to the first control.
        settings.setNeedInitialFocus(false)
        settings.userAgentString = host.userAgent
        WebFeel.install(this) // P1-4: background, text zoom, long-press
        cookies.setAcceptCookie(true)
        cookies.setAcceptThirdPartyCookies(this, false)
        webViewClient = Client()
        PageFiles.attach(this, context) { document.generation } // P1-4e: file chooser and downloads
        // The user took over: a saved offset no longer applies.
        setOnTouchListener { _, event ->
            if (event.actionMasked == MotionEvent.ACTION_DOWN) dropRestore()
            false
        }
        val self = this
        ParBridge.install(this, origin) { envelope, reply -> if (webView === self) handle(envelope, reply) }
        if (!shown) onPause()
        setOnScrollChangeListener { _, _, y, _, _ -> if (webView === self) lastScroll = y } // P1-4d
        view.addView(this, 0)
    }

    private inner class Client : WebViewClient() {
        override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
            if (view !== webView) return
            // A new document after the one the saved offset was for.
            if (gate.ready) dropRestore()
            resetDocument()
            if (url == null || url.startsWith("about:") || mount.routeOf(url) != null) {
                mainFrame.committed()
                return committed(url)
            }
            // shouldOverrideUrlLoading stops a foreign GET; it never sees a POST, so this keeps that document out.
            mainFrame.failed()
            view.stopLoading()
            val getable = mainFrameRequest?.let { (requested, method) -> requested == url && method == "GET" } == true
            val lastGood = this@WebPage.url
            main.post { if (view === webView) returnTo(view, lastGood) }
            host.onForeignDocument(this@WebPage, url, getable)
        }

        override fun onPageFinished(view: WebView, url: String?) {
            if (view !== webView) return
            gate.finished().forEach(::emitQueued)
            cookies.flush()
            // P3-1: a document that never says visitRendered hides the view; a retry that failed unnamed shows it again.
            // Offline, a document from the cache may still fail to render (its lazy chunk can't load): the view stays
            // up until visitRendered hides it or the render cap shows the failure again.
            if (errors.retrying) if (!mainFrame.ok) errors.retryFailed() else if (!NetworkState.offline) errors.hide()
            url?.let { host.onPageFinished(this@WebPage, it, mainFrame.ok) }
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
            if (view === webView) committed(url)
        }

        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
            request.isForMainFrame && host.intercept(this@WebPage, request)

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            if (request.isForMainFrame) mainFrameRequest = request.url.toString() to request.method
            return null
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            AppLog.w(TAG, "renderer gone, crashed=${detail.didCrash()}")
            // P1-4d: never rethrow from here; returning true is what keeps the app alive.
            if (view === webView) runCatching { host.onRendererGone(this@WebPage) }.onFailure { AppLog.e(TAG, "recovery failed", it) }
            return true
        }

        // P1-4d errors: begin. Main-frame failures show the native view, never Chrome's error page.
        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (view !== webView) return
            if (request.isForMainFrame) mainFrame.failed()
            fail(LoadErrorPolicy.network(request.isForMainFrame, error.errorCode, error.description?.toString(), request.url.toString()))
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
            if (view !== webView) return
            if (request.isForMainFrame) mainFrame.failed()
            fail(LoadErrorPolicy.http(request.isForMainFrame, response.statusCode, request.url.toString(), NetworkState.offline))
        }

        override fun onReceivedSslError(view: WebView, handler: SslErrorHandler, error: SslError) {
            handler.cancel() // Refused, never proceeded.
            if (view === webView) fail(LoadErrorPolicy.ssl(Origins.same(origin, error.url), error.primaryError, error.url))
        }

        private fun fail(failure: LoadFailure?) {
            if (failure != null) errors.show(failure)
        }
        // P1-4d errors: end.

        private fun committed(raw: String?) {
            val route = raw?.let(mount::routeOf) ?: return
            url = raw
            WakeLock.visited(context, view, raw) // P2-6
            VoiceBridge.visited(context, view, raw, route) // wave 2: navigation away stops voice
            host.onUrlChanged(this@WebPage)
        }
    }

    private companion object {
        const val TAG = "WebPage"
        const val VISIT_CONFIRM_MS = 1_000L
        const val SCROLL_RETRY_MS = 100L
        const val REVEAL_CAP_MS = 3_000L
        /** After visitRendered: how often to ask whether the web's focus settled, and how long at most (its cap is 3 s). */
        const val FOCUS_POLL_MS = 100L
        const val FOCUS_CAP_MS = 3_500L
        /** Past [FOCUS_CAP_MS], time for the last script answer before Back comes back regardless. */
        const val FOCUS_GRACE_MS = 1_000L
        /** After a skip, how often to ask whether the web focused an element since. */
        const val FOCUS_WATCH_MS = 500L
        /**
         * Two digits for [focusHandoff]: settled (route-focus.tsx marked this screen; with an older web,
         * its h1 has focus), then whether any element other than the body has focus.
         */
        const val ROUTE_SETTLED_SCRIPT =
            "(function(){var e=document.documentElement,a=document.activeElement;" +
                "var f=!!a&&a!==document.body&&a!==e;var d=e.getAttribute('data-route-settled');" +
                "var s=d!==null?d===location.pathname:f&&a.hasAttribute('data-route-focus');" +
                "return (s?'1':'0')+(f?'1':'0')})()"
        const val RENDER_CAP_MS = 5_000L
    }
}

internal enum class FocusHandoff { WAIT, FOCUS, SKIP }

/**
 * P3-1 round 4: what the frame does with `WebPage.ROUTE_SETTLED_SCRIPT`'s [result] (JSON, as evaluateJavascript
 * gives it). Once settled, or [timedOut], the WebView takes input focus only when an element has DOM focus:
 * with none, Chromium reports its root, which TalkBack reads as "<title>, Webview".
 */
internal fun focusHandoff(result: String?, timedOut: Boolean): FocusHandoff {
    val digits = result?.trim()?.removeSurrounding("\"").orEmpty()
    val settled = digits.getOrNull(0) == '1'
    if (!settled && !timedOut) return FocusHandoff.WAIT
    return if (digits.getOrNull(1) == '1') FocusHandoff.FOCUS else FocusHandoff.SKIP
}

/** What shows [url] again: never a handoff's one-time `/auth/` URL, but its content [fallback], or the root. */
fun restartTarget(server: String, url: String, fallback: String?): String =
    if (pathUnder(server, url).startsWith("/auth/")) fallback ?: "$server/" else url

/** What a retry of [target] loads: [restart] instead of any `/auth/` URL. */
fun retryTarget(server: String, target: String, restart: String): String =
    if (pathUnder(server, target).startsWith("/auth/")) restart else target

/** P1-4d: what a network [failure] retries once back online, as Retry would; null when there is none. */
fun networkRetry(server: String, failure: LoadFailure?, restart: String): String? =
    failure?.takeIf { it.kind == FailureKind.NETWORK }?.let { retryTarget(server, it.url, restart) }

/** Where a tab's re-handoff returns: its own page from [restartUrl] (pushState included), or [fallback] before it has one. */
fun rehandoffNext(server: String, restartUrl: String, fallback: String): String =
    if (restartUrl.isEmpty()) fallback else pathUnder(server, restartUrl)

/** The path, query and nothing else of a same-origin [url], relative to a [server] that may have a subpath. */
fun pathUnder(server: String, url: String): String {
    val rest = if (url.startsWith(server) && url.getOrNull(server.length) in listOf(null, '/', '?', '#')) {
        url.substring(server.length)
    } else {
        url.substringAfter("://").let { s -> s.indexOf('/').let { if (it < 0) "" else s.substring(it) } }
    }
    val path = rest.substringBefore('#')
    return if (path.startsWith("/")) path else "/$path"
}
