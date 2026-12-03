package com.pickel.pickarecipe.nav.feel

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.core.view.ViewCompat
import androidx.swiperefreshlayout.widget.SwipeRefreshLayout
import com.google.android.material.color.MaterialColors
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.bridge.handlers.refreshHaptic
import com.pickel.pickarecipe.web.WebPage

/**
 * A screen's pull-to-refresh around its page. The page's view goes in
 * [frame], which stays the layout's only child, because SwipeRefreshLayout
 * keeps the first child it sees as its target for good.
 *
 * A pull sends the bridge `refresh` to [page]; the web invalidates its queries
 * (navigation.ts) and answers `refreshDone`, which the navigator passes to [done].
 */
class PullRefreshLayout(context: Context) : SwipeRefreshLayout(context) {
    val frame = FrameLayout(context)

    /** The route rule for a path; until it is set, nothing pulls. */
    var routeAllows: (String) -> Boolean = { false }

    /** The page shown in [frame]; null while the screen has none. */
    var page: WebPage? = null
        set(value) {
            if (field !== value) stop()
            field = value
        }

    private val main = Handler(Looper.getMainLooper())
    private val session = RefreshSession(
        scheduler = { delay, action ->
            val runnable = Runnable(action)
            main.postDelayed(runnable, delay)
            Cancel { main.removeCallbacks(runnable) }
        },
        onStop = { isRefreshing = false },
    )

    init {
        addView(frame, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        setColorSchemeColors(MaterialColors.getColor(this, androidx.appcompat.R.attr.colorPrimary))
        setProgressBackgroundColorSchemeColor(
            MaterialColors.getColor(this, com.google.android.material.R.attr.colorSurfaceContainerHigh),
        )
        // The layout's own canChildScrollUp only sees [frame]; a pull starts only where the rule allows it.
        setOnChildScrollUpCallback { _, _ -> !canPull() }
        // The listener runs after the settle animation, so refresh() checks the gate again.
        // P3-3: a pull that starts a refresh ticks, as the system's own threshold feedback does.
        setOnRefreshListener { if (refresh()) performHapticFeedback(refreshHaptic()) }
        // TalkBack users cannot pull; they get the same refresh as an action.
        ViewCompat.addAccessibilityAction(this, context.getString(R.string.pull_refresh_action)) { _, _ ->
            refresh().also { if (it) isRefreshing = true }
        }
    }

    fun canPull(): Boolean {
        val page = page ?: return false
        val owns = page.view.parent === frame && isShown
        return RefreshGate.canPull(PullState(routeAllows(page.path), page.canEmit, page.overlayOpen, page.scrollY, owns))
    }

    /** The page's `refreshDone`. */
    fun done() = session.done()

    /** The screen's view is going away. */
    fun release() {
        stop()
        page = null
    }

    /** Emits `refresh` only if the gate still holds now; otherwise stops the spinner and sends nothing. */
    private fun refresh(): Boolean = session.start(allowed = ::canPull) { page?.emit("refresh") == true }

    private fun stop() {
        session.cancel()
        isRefreshing = false
    }
}
