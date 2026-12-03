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

    fun show(failure: LoadFailure) {
        this.failure = failure
        val view = root ?: build().also { root = it }
        message?.setText(messageFor(failure.kind))
        details?.apply {
            text = context.getString(R.string.error_details_text, failure.code, failure.url)
            isVisible = false
        }
        view.isVisible = true
        view.bringToFront()
    }

    fun hide() {
        failure = null
        root?.isVisible = false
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
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val message = TextView(context).apply {
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_BodyMedium)
            gravity = Gravity.CENTER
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
            addView(title)
            addView(message)
            addView(button(R.string.error_retry, com.google.android.material.R.attr.materialButtonStyle) {
                failure?.let { hide(); onRetry(it) }
            })
            addView(button(R.string.error_change_server, com.google.android.material.R.attr.materialButtonOutlinedStyle) {
                onChangeServer()
            })
            addView(button(R.string.error_details, androidx.appcompat.R.attr.borderlessButtonStyle) {
                details.isVisible = !details.isVisible
            })
            addView(details)
        }
        this.message = message
        this.details = details
        parent.addView(column, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        return column
    }
}
