package com.pickel.pickarecipe.nav.feel

import android.content.Context
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.view.isVisible
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.web.WebPage
import com.pickel.pickarecipe.web.WebViewPool

/** Whether the device has a default network; WebPage reads it to pick a start load's cache mode. */
object NetworkState {
    @Volatile
    var offline = false
        internal set
}

/**
 * A thin native banner at the top of [root] while the device has no default
 * network. Any network counts, validated or not: the server may sit on a LAN
 * with no internet. [onOnline] runs on the main thread when the network comes back.
 */
class OfflineBanner private constructor(
    context: Context,
    private val banner: TextView,
    private val onOnline: () -> Unit,
) : DefaultLifecycleObserver {
    private val connectivity = context.getSystemService(ConnectivityManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private var registered = false

    private val callback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) = post(offline = false)
        // Another default network, if any, follows with onAvailable.
        override fun onLost(network: Network) = post(offline = true)
    }

    override fun onStart(owner: LifecycleOwner) {
        update(connectivity.activeNetwork == null)
        registered = runCatching { connectivity.registerDefaultNetworkCallback(callback) }.isSuccess
    }

    override fun onStop(owner: LifecycleOwner) {
        if (registered) runCatching { connectivity.unregisterNetworkCallback(callback) }
        registered = false
    }

    private fun post(offline: Boolean) {
        main.post { update(offline) }
    }

    private fun update(offline: Boolean) {
        val wasOffline = NetworkState.offline
        NetworkState.offline = offline
        banner.isVisible = offline
        if (wasOffline && !offline) onOnline()
    }

    companion object {
        fun attach(owner: LifecycleOwner, context: Context, root: ViewGroup, onOnline: () -> Unit) {
            val pad = (4 * context.resources.displayMetrics.density).toInt()
            val banner = TextView(context).apply {
                setText(R.string.offline_banner)
                setTextAppearance(com.google.android.material.R.style.TextAppearance_Material3_LabelMedium)
                setTextColor(Color.WHITE)
                setBackgroundColor(BANNER_COLOR)
                gravity = Gravity.CENTER
                setPadding(pad, pad, pad, pad)
                accessibilityLiveRegion = android.view.View.ACCESSIBILITY_LIVE_REGION_POLITE
                isVisible = false
            }
            root.addView(banner, 0, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            owner.lifecycle.addObserver(OfflineBanner(context, banner, onOnline))
        }

        private const val BANNER_COLOR = 0xFF334155.toInt()
    }
}

/**
 * onRenderProcessGone for one WebView. The callback already returned true,
 * so the app survives; this swaps the dead WebView for a fresh one.
 */
fun RendererRecovery.recover(page: WebPage, pool: WebViewPool) {
    when (onGone(standby = page === pool.standby)) {
        RendererRecovery.Action.REFILL_STANDBY -> {
            pool.discard(page)
            pool.refill()
        }
        RendererRecovery.Action.DROP_STANDBY -> pool.discard(page)
        RendererRecovery.Action.RECREATE -> page.recreate(reload = true)
        RendererRecovery.Action.SHOW_ERROR -> page.recreate(reload = false)
    }
}
