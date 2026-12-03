package com.pickel.pickarecipe.nav.feel

import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.view.isVisible
import com.google.android.material.button.MaterialButton
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.nav.MintWait

/**
 * "Reconnecting…" over the top of one screen's page while its session gate
 * waits out a 429's Retry-After, so the tab never looks dead. The page stays
 * usable below it. Retry mints at once; Cancel gives up, and the caller then
 * offers its "Couldn't reconnect" retry.
 */
class ReconnectBanner(private val parent: FrameLayout) {
    private var root: View? = null
    private var wait: MintWait? = null

    fun show(wait: MintWait) {
        this.wait = wait
        val view = root ?: build().also { root = it }
        view.isVisible = true
        view.bringToFront()
    }

    fun hide() {
        wait = null
        root?.isVisible = false
    }

    private fun build(): View {
        val context = parent.context
        val pad = (12 * context.resources.displayMetrics.density).toInt()
        val text = TextView(context).apply {
            setText(R.string.reconnect_waiting)
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_BodyMedium)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        fun button(label: Int, action: (MintWait) -> Unit) =
            MaterialButton(context, null, androidx.appcompat.R.attr.borderlessButtonStyle).apply {
                setText(label)
                setOnClickListener { wait?.let(action) }
            }
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPaddingRelative(pad, pad / 2, pad / 2, pad / 2)
            setBackgroundResource(R.color.background)
            elevation = pad / 3f
            addView(text, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(button(R.string.error_retry) { it.retryNow() })
            addView(button(R.string.reconnect_cancel) { hide(); it.cancel() })
        }
        parent.addView(row, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP))
        return row
    }
}
