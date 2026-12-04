package com.pickel.pickarecipe.nav.feel

import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.isVisible
import com.google.android.material.button.MaterialButton
import com.pickel.pickarecipe.R

/**
 * The native error view over one screen's page, so a failed load never shows
 * Chrome's error page. It sits on top of the page's container and covers the
 * WebView until a new load starts or the document renders again; after
 * Retry it stays up until the reload renders or fails.
 */
class ErrorOverlay(
    private val parent: FrameLayout,
    private val onRetry: (LoadFailure) -> Unit,
    private val onChangeServer: () -> Unit,
) {
    var failure: LoadFailure? = null
        private set
    private var root: View? = null
    private var message: TextView? = null
    /** P3-1: the title and the reason, one TalkBack node that reads the heading first. */
    private var head: View? = null
    private var details: TextView? = null
    private var detailsToggle: View? = null
    /** P3-1: the page's siblings hidden from TalkBack while the overlay covers them, with their modes before. */
    private var hidden: List<Pair<View, Int>> = emptyList()

    /** P3-1: Retry was tapped; the overlay stays up until the reload renders or fails again. */
    var retrying = false
        private set
    /** P3-1: a Retry that neither renders nor fails within [RETRY_CAP_MS] gives the failure back. */
    private val retryCap = Runnable { retryFailed() }
    /** P3-1: when Retry was tapped, so "Trying again…" stays up [RETRY_MIN_MS] before a failure replaces it. */
    private var retryStarted = 0L
    private var queued: LoadFailure? = null
    private val showQueued = Runnable { queued?.let { queued = null; showNow(it) } }

    fun show(failure: LoadFailure) {
        // P3-1: offline, the reload fails in the same moment; TalkBack would only hear the error again.
        val wait = if (retrying) retryHoldMs(retryStarted, SystemClock.uptimeMillis()) else 0L
        if (wait > 0) {
            queued = failure
            parent.removeCallbacks(showQueued)
            parent.postDelayed(showQueued, wait)
            return
        }
        showNow(failure)
    }

    private fun showNow(failure: LoadFailure) {
        dropQueued()
        this.failure = failure
        retrying = false
        parent.removeCallbacks(retryCap)
        val view = root ?: build().also { root = it }
        val arriving = !view.isVisible
        val context = parent.context
        message?.setText(messageFor(failure.kind))
        details?.text = context.getString(R.string.error_details_text, failure.code, failure.url)
        showDetails(false)
        // PAR-042, P3-1: the head reads the heading, then the reason. Already showing (a new
        // reason, or Retry failed again), its live region announces the change; arriving, it
        // takes input focus instead, which TalkBack follows, so the offline banner or Back
        // never gets there first once the page under it is hidden.
        head?.let {
            it.accessibilityLiveRegion = if (arriving) View.ACCESSIBILITY_LIVE_REGION_NONE else View.ACCESSIBILITY_LIVE_REGION_POLITE
            it.contentDescription = context.getString(R.string.error_pane_title, context.getString(R.string.error_title), context.getString(messageFor(failure.kind)))
        }
        view.isVisible = true
        view.bringToFront()
        hidePage(view)
        if (arriving && view.isShown) head?.requestFocus()
    }

    /**
     * P3-1: Retry keeps the overlay up, with a "Trying again" reason its live region
     * announces; a failure within [RETRY_MIN_MS] waits until then (see [show]), so
     * the reason is heard before the error is announced again, instead of a hide and
     * show TalkBack merges into nothing.
     */
    fun retry() {
        val head = head ?: return
        retrying = true
        retryStarted = SystemClock.uptimeMillis()
        dropQueued()
        head.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        message?.setText(R.string.error_retrying)
        val context = parent.context
        head.contentDescription = context.getString(R.string.error_pane_title, context.getString(R.string.error_title), context.getString(R.string.error_retrying))
        parent.removeCallbacks(retryCap)
        parent.postDelayed(retryCap, RETRY_CAP_MS)
    }

    /**
     * P3-1: the retried load ended without a failure the view could name (an aborted
     * load, a 4xx page that is not the app's, a stopped foreign redirect) or took too
     * long: the old failure shows again, announced, with a working Retry.
     */
    fun retryFailed() {
        // A failure the retry already queued is the newer one; it shows when the hold ends.
        if (retrying && queued == null) failure?.let(::show)
    }

    /** P3-1: a screen shown again with the view up puts input focus on its heading, which TalkBack follows. */
    fun focus() {
        if (root?.isShown == true) head?.takeIf { !it.hasFocus() }?.requestFocus()
    }

    fun hide() {
        failure = null
        retrying = false
        dropQueued()
        parent.removeCallbacks(retryCap)
        val view = root ?: return
        val hadFocus = view.hasFocus()
        restorePage()
        // P3-1: focus goes back to the page, not to the first focusable view (Back) when the head disappears:
        // to the page's own frame when it can hold focus, which hands it to the WebView once the page rendered.
        if (hadFocus && !(parent.isFocusable && parent.requestFocus())) (0 until parent.childCount).map(parent::getChildAt).firstOrNull { it !== view && it.isVisible }?.requestFocus()
        view.isVisible = false
    }

    /**
     * P3-1: the overlay is only drawn on top of the page, so TalkBack could still
     * swipe into the stale or blank WebView underneath. Hide every sibling until
     * [hide], as SplashCover does. A repeated [show] keeps the modes saved first.
     */
    private fun hidePage(overlay: View) {
        if (hidden.isNotEmpty()) return
        hidden = (0 until parent.childCount).map(parent::getChildAt).filter { it !== overlay }.map { it to it.importantForAccessibility }
        hidden.forEach { (view, _) -> view.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS }
    }

    private fun restorePage() {
        hidden.forEach { (view, mode) -> view.importantForAccessibility = mode }
        hidden = emptyList()
    }

    private fun dropQueued() {
        queued = null
        parent.removeCallbacks(showQueued)
    }

    /** P3-1: the Details toggle tells TalkBack whether the details are showing. */
    private fun showDetails(open: Boolean) {
        details?.isVisible = open
        detailsToggle?.let { ViewCompat.setStateDescription(it, it.context.getString(if (open) R.string.a11y_expanded else R.string.a11y_collapsed)) }
    }

    private fun messageFor(kind: FailureKind) = when (kind) {
        FailureKind.NETWORK -> R.string.error_message_network
        FailureKind.HTTP -> R.string.error_message_server
        FailureKind.SSL -> R.string.error_message_ssl
        FailureKind.RENDERER -> R.string.error_message_renderer
    }

    private fun build(): View {
        val context = parent.context
        val pad = (24 * context.resources.displayMetrics.density).toInt()
        val title = TextView(context).apply {
            setText(R.string.error_title)
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_TitleLarge)
            gravity = Gravity.CENTER
        }
        val message = TextView(context).apply {
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_BodyMedium)
            gravity = Gravity.CENTER
            setPadding(0, pad / 3, 0, pad / 2)
        }
        // P3-1: one heading node with the description show() sets, in that order in RTL too.
        val head = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            isFocusable = true
            isFocusableInTouchMode = true
            ViewCompat.setAccessibilityHeading(this, true)
            addView(title, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(message, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val details = TextView(context).apply {
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_BodySmall)
            gravity = Gravity.CENTER
            setTextIsSelectable(true)
            isVisible = false
        }
        fun button(label: Int, style: Int, action: () -> Unit) = MaterialButton(context, null, style).apply {
            setText(label)
            setOnClickListener { action() }
        }
        val column = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(pad, pad, pad, pad)
            setBackgroundResource(R.color.background)
            // Covers the WebView entirely, touches included.
            isClickable = true
            isFocusable = true
            // P3-1: not one TalkBack node with a dead "double-tap to activate"; the
            // head (heading and reason) and the buttons are read one by one.
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            addView(head)
            addView(button(R.string.error_retry, com.google.android.material.R.attr.materialButtonStyle) {
                failure?.takeIf { !retrying }?.let { retry(); onRetry(it) }
            })
            addView(button(R.string.error_change_server, com.google.android.material.R.attr.materialButtonOutlinedStyle) {
                onChangeServer()
            })
            addView(details)
        }
        val toggle = button(R.string.error_details, androidx.appcompat.R.attr.borderlessButtonStyle) { showDetails(!details.isVisible) }
        column.addView(toggle, column.childCount - 1)
        // P3-1: at large font sizes the column is taller than the screen, so it scrolls instead of clipping.
        val scroll = ScrollView(context).apply {
            isFillViewport = true
            setBackgroundResource(R.color.background)
            addView(column, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            // Attached hidden: show() makes it visible once its head says why.
            isVisible = false
        }
        this.message = message
        this.head = head
        this.details = details
        this.detailsToggle = toggle
        parent.addView(scroll, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        return scroll
    }

    private companion object {
        const val RETRY_CAP_MS = 15_000L
    }
}

/** P3-1: how long "Trying again…" ([ErrorOverlay.retry]) still stays up at [now] before a failure may replace it. */
internal fun retryHoldMs(startedAt: Long, now: Long, min: Long = RETRY_MIN_MS): Long = (startedAt + min - now).coerceIn(0, min)

/** P3-1: long enough for TalkBack to finish saying "Trying again…". */
internal const val RETRY_MIN_MS = 1_200L
