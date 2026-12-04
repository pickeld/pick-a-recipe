package com.pickel.pickarecipe.nav.feel

import android.annotation.SuppressLint
import android.app.Activity
import android.os.SystemClock
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageView
import androidx.core.content.ContextCompat
import com.pickel.pickarecipe.R

/**
 * The launch splash continued inside MainActivity: the system splash ends
 * when LaunchActivity hands off, so this cover (same background and icon,
 * centred in the window) stays over the tabs until the first screen's
 * `visitRendered` or the launch's one deadline, then fades out.
 */
class SplashCover private constructor(private val cover: View, private val hidden: List<Pair<View, Int>>) {
    private var gone = false

    /** QA bug D, diagnostics: released, yet still in the window (its fade never ended). */
    val lingering: Boolean get() = gone && cover.isAttachedToWindow

    fun release() {
        if (gone) return
        gone = true
        // P3-1: TalkBack reaches the page again as soon as the cover lets touches through.
        hidden.forEach { (view, mode) -> view.importantForAccessibility = mode }
        val remove = { (cover.parent as? ViewGroup)?.removeView(cover) }
        val fadeMs = Motion.durationMs(Motion.reduced(cover.context), FADE_MS)
        if (fadeMs == 0L) remove() else cover.animate().alpha(0f).setDuration(fadeMs).withEndAction { remove() }.start()
    }

    companion object {
        private const val FADE_MS = 150L
        private const val ICON_DP = 160

        /**
         * Call right after setContentView, so the cover is in the activity's
         * first frame. Draws nothing and returns null once [deadline]
         * (`elapsedRealtime`, from LaunchActivity) has passed.
         */
        @SuppressLint("ClickableViewAccessibility") // The cover only blocks touches; it has no action.
        fun attach(activity: Activity, deadline: Long): SplashCover? {
            val holdMs = SplashHold.coverMs(deadline, SystemClock.elapsedRealtime())
            if (holdMs == 0L) return null
            val root = activity.findViewById<ViewGroup>(android.R.id.content)
            val size = (ICON_DP * activity.resources.displayMetrics.density).toInt()
            val icon = ImageView(activity).apply {
                setImageResource(R.mipmap.ic_launcher)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }
            val cover = FrameLayout(activity).apply {
                setBackgroundColor(ContextCompat.getColor(activity, R.color.background))
                addView(icon, FrameLayout.LayoutParams(size, size, Gravity.CENTER))
                // P3-1: TalkBack reads "Loading" instead of the half-loaded page under the cover.
                contentDescription = activity.getString(R.string.a11y_loading)
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_YES
            }
            val hidden = (0 until root.childCount).map(root::getChildAt).map { it to it.importantForAccessibility }
            hidden.forEach { (view, _) -> view.importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS }
            root.addView(cover, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            val splash = SplashCover(cover, hidden)
            // Swallows touches meant for the half-loaded page underneath until release
            // or the deadline, whichever is first, so never during the fade. Not
            // clickable, so a refused touch falls through to the tabs.
            cover.setOnTouchListener { _, _ ->
                SplashHold.coverIntercepts(splash.gone, deadline, SystemClock.elapsedRealtime())
            }
            cover.postDelayed({ splash.release() }, holdMs)
            return splash
        }
    }
}
