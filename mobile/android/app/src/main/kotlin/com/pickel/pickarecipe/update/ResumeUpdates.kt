package com.pickel.pickarecipe.update

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Build
import android.os.SystemClock
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.net.toUri
import androidx.core.view.isVisible
import androidx.lifecycle.LifecycleCoroutineScope
import com.google.android.material.button.MaterialButton
import com.pickel.pickarecipe.BuildConfig
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.Handshake
import com.pickel.pickarecipe.server.appUserAgent
import kotlinx.coroutines.launch

/** One per process, like the session: LaunchActivity's check starts it, MainActivity's resumes use it. */
object SessionUpdates {
    val check = ResumeCheck(BuildConfig.VERSION_CODE, BuildConfig.DEBUG)

    fun started(server: String, handshake: Handshake, keepPages: Boolean = false) =
        check.started(server, handshake, SystemClock.elapsedRealtime(), keepPages)
}

/**
 * P3-2: the shell's side of [ResumeCheck]. On a return from the background it
 * asks the server's handshake again, with startup's client, and shows a banner
 * above the tabs for an offer, or calls [onBlocked] for a refusal.
 */
class ResumeUpdates(
    private val context: Context,
    private val scope: LifecycleCoroutineScope,
    private val server: String,
    root: ViewGroup,
    before: View,
    private val onReload: () -> Unit,
    private val onBlocked: () -> Unit,
    private val check: ResumeCheck = SessionUpdates.check,
    private val client: HandshakeClient = HandshakeClient(appUserAgent(BuildConfig.VERSION_CODE)),
) {
    private val banner = Banner(context, root, before, ::act, ::dismiss)

    init {
        banner.show(check.current)
    }

    /** From onStart; [backgrounded] when the activity was stopped before. */
    fun foregrounded(backgrounded: Boolean) {
        if (!check.due(server, backgrounded, SystemClock.elapsedRealtime())) return
        scope.launch {
            val outcome = check.apply(server, client.fetch(server))
            if (outcome is ResumeOutcome.Block) return@launch onBlocked()
            if (outcome == ResumeOutcome.SkippedMinBuild) Log.i(TAG, "Debug build: ignoring the server's minimum Android build")
            banner.show(check.current) // Also hides a withdrawn offer.
        }
    }

    private fun act(offer: Offer) {
        when (offer) {
            Offer.Reload -> onReload()
            Offer.AppUpdate -> openUpdate()
        }
        banner.show(check.done(offer))
    }

    private fun dismiss(offer: Offer) {
        banner.show(check.done(offer))
    }

    private fun openUpdate() {
        UpdateSource.links(installer(), context.packageName).any { link ->
            val intent = Intent(Intent.ACTION_VIEW, link.toUri())
            if (link.startsWith("market:")) intent.setPackage(UpdateSource.PLAY_STORE)
            try {
                context.startActivity(intent)
                true
            } catch (e: ActivityNotFoundException) {
                false
            }
        }
    }

    private fun installer(): String? = try {
        val pm = context.packageManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            pm.getInstallSourceInfo(context.packageName).installingPackageName
        } else {
            @Suppress("DEPRECATION")
            pm.getInstallerPackageName(context.packageName)
        }
    } catch (e: PackageManager.NameNotFoundException) {
        null
    } catch (e: IllegalArgumentException) {
        null
    }

    /** A thin bar like the offline banner: the message, its action and Dismiss, read out when it appears. */
    private class Banner(
        context: Context,
        root: ViewGroup,
        before: View,
        private val onAction: (Offer) -> Unit,
        private val onDismiss: (Offer) -> Unit,
    ) {
        private val message = TextView(context).apply {
            setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_BodyMedium)
            setTextColor(Color.WHITE)
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        private val action = button(context)
        private val dismiss = button(context).apply { setText(R.string.update_dismiss) }
        private val bar = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(BANNER_COLOR)
            val pad = (12 * context.resources.displayMetrics.density).toInt()
            setPaddingRelative(pad, 0, pad / 2, 0)
            addView(message, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            addView(action)
            addView(dismiss)
            isVisible = false
        }

        init {
            root.addView(bar, root.indexOfChild(before), LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }

        fun show(offer: Offer?) {
            bar.isVisible = offer != null
            offer ?: return
            message.setText(if (offer == Offer.Reload) R.string.update_web_ready else R.string.update_app_available)
            action.setText(if (offer == Offer.Reload) R.string.update_reload else R.string.update_open)
            // Read with the message, so TalkBack says what Reload or Update applies to.
            action.contentDescription = action.context.getString(
                if (offer == Offer.Reload) R.string.update_reload_description else R.string.update_open_description,
            )
            dismiss.contentDescription = dismiss.context.getString(R.string.update_dismiss_description, message.text)
            action.setOnClickListener { onAction(offer) }
            dismiss.setOnClickListener { onDismiss(offer) }
        }

        private fun button(context: Context) =
            MaterialButton(context, null, androidx.appcompat.R.attr.borderlessButtonStyle).apply { setTextColor(Color.WHITE) }
    }

    private companion object {
        const val TAG = "ResumeUpdates"
        const val BANNER_COLOR = 0xFF334155.toInt() // The offline banner's.
    }
}
