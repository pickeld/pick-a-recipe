package com.pickel.pickarecipe.nav.feel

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
 * WebView until Retry, a new load or the document rendering again hides it.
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
    private var details: TextView? = null
    private var detailsToggle: View? = null
    /** P3-1: the page's siblings hidden from TalkBack while the overlay covers them, with their modes before. */
    private var hidden: List<Pair<View, Int>> = emptyList()

    fun show(failure: LoadFailure) {
        this.failure = failure
        val view = root ?: build().also { root = it }
        // PAR-042: while the overlay is already showing, a new reason is announced by the live
        // region; when it appears, the pane title reads the heading first, so no live region then.
        message?.accessibilityLiveRegion = if (view.isVisible) View.ACCESSIBILITY_LIVE_REGION_POLITE else View.ACCESSIBILITY_LIVE_REGION_NONE
        message?.setText(messageFor(failure.kind))
        details?.text = parent.context.getString(R.string.error_details_text, failure.code, failure.url)
        showDetails(false)
        // PAR-042: TalkBack reads the pane title when the overlay appears: the heading, then the reason.
        val context = parent.context
        val paneTitle = context.getString(R.string.error_pane_title, context.getString(R.string.error_title), context.getString(messageFor(failure.kind)))
        ViewCompat.setAccessibilityPaneTitle(view, paneTitle)
        view.isVisible = true
        view.bringToFront()
        hidePage(view)
    }

    fun hide() {
        failure = null
        root?.isVisible = false
        restorePage()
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
            ViewCompat.setAccessibilityHeading(this, true)
        }
        val message = TextView(context).apply {
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_BodyMedium)
            gravity = Gravity.CENTER
            // PAR-042: no live region on arrival, which read the reason before the heading; the pane title (show) reads both in order.
            setPadding(0, pad / 3, 0, pad / 2)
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
            // title (a heading), the reason and the buttons are read one by one.
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            addView(title)
            addView(message)
            addView(button(R.string.error_retry, com.google.android.material.R.attr.materialButtonStyle) {
                failure?.let { hide(); onRetry(it) }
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
            // PAR-042: attached hidden, so show() makes it visible after the pane title is set and TalkBack hears "pane appeared".
            isVisible = false
        }
        this.message = message
        this.details = details
        this.detailsToggle = toggle
        parent.addView(scroll, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        return scroll
    }
}
