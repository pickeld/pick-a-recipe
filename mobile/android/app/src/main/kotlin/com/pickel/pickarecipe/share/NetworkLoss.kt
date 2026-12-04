package com.pickel.pickarecipe.share

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import com.pickel.pickarecipe.diagnostics.AppLog

private const val TAG = "Share"

private val TRANSPORTS = mapOf(
    NetworkCapabilities.TRANSPORT_WIFI to "wifi",
    NetworkCapabilities.TRANSPORT_CELLULAR to "cellular",
    NetworkCapabilities.TRANSPORT_ETHERNET to "ethernet",
    NetworkCapabilities.TRANSPORT_VPN to "vpn",
)

/**
 * Tells a lost network from a switch, for [VideoUploadService]. Fed the default network
 * callback's events: [available] when a network becomes the default, [lost] when one goes.
 * The upload is given up only when the default network went and no other took its place for
 * [graceMillis]: airplane mode, or walking out of Wi-Fi with no mobile data. A switch from
 * Wi-Fi to mobile data never gives it up, whichever order Android reports it in (the new
 * default's [available] first, then the old one's [lost], or the other way round); a socket the
 * switch left dead ends on the importer's write or read timeout instead. Times are on one
 * monotonic clock in ms. Main thread only.
 */
internal class NetworkLoss(private val graceMillis: Long = GRACE_MILLIS) {
    private var current: Any? = null
    private var lastSeen: Any? = null
    private var lostAt: Long? = null

    /** True when [network] is not the default seen last: connections opened on that one should go. */
    fun available(network: Any): Boolean {
        val switched = lastSeen != null && lastSeen != network
        current = network
        lastSeen = network
        lostAt = null
        return switched
    }

    /** A network that was no longer the default (the old one after a switch) changes nothing. */
    fun lost(network: Any, now: Long) {
        if (network != current) return
        current = null
        lostAt = now
    }

    /** When to ask [gone] again after a [lost] at [now]. */
    fun checkAt(now: Long): Long = now + graceMillis

    /** The default network has been gone for the whole grace period. */
    fun gone(now: Long): Boolean = current == null && lostAt?.let { now - it >= graceMillis } == true

    internal companion object {
        /** Long enough for mobile data to take over from Wi-Fi, which is usually up already. */
        const val GRACE_MILLIS = 5_000L
    }
}

/**
 * Watches the default network while [VideoUploadService] runs an upload and calls [onGone] on
 * the main thread once [NetworkLoss] says the network is gone, and [onSwitch] when another
 * network became the default. [start] and [stop] on the main thread; both may be called more
 * than once. [describe] says what the default network is now, for the diagnostics log.
 */
internal class NetworkWatch(context: Context, private val onSwitch: () -> Unit, private val onGone: () -> Unit) {
    private val connectivity = context.getSystemService(ConnectivityManager::class.java)
    private val main = Handler(Looper.getMainLooper())
    private var loss = NetworkLoss()
    private var callback: ConnectivityManager.NetworkCallback? = null
    private val check = Runnable {
        if (loss.gone(SystemClock.elapsedRealtime())) {
            AppLog.w(TAG, "no default network for ${NetworkLoss.GRACE_MILLIS} ms: uploads dropped")
            onGone()
        }
    }

    fun start() {
        if (callback != null || connectivity == null) return
        loss = NetworkLoss()
        val watching = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                if (loss.available(network)) {
                    AppLog.i(TAG, "default network moved to ${describe()}")
                    onSwitch()
                }
            }

            override fun onLost(network: Network) {
                val now = SystemClock.elapsedRealtime()
                loss.lost(network, now)
                main.removeCallbacks(check)
                main.postDelayed(check, loss.checkAt(now) - now)
            }
        }
        try {
            // Delivered on the main thread, like the rest of the service.
            connectivity.registerDefaultNetworkCallback(watching, main)
            callback = watching
        } catch (e: RuntimeException) {
            // TooManyRequestsException or a missing ACCESS_NETWORK_STATE: the timeouts still end a dead upload.
        }
    }

    /** The default network's transports and state, never its name or addresses. */
    fun describe(): String = try {
        val network = connectivity?.activeNetwork ?: return "none"
        val caps = connectivity.getNetworkCapabilities(network) ?: return "gone"
        val transports = TRANSPORTS.filter { caps.hasTransport(it.key) }.values.ifEmpty { listOf("other") }
        val validated = caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
        "${transports.joinToString("+")}${if (validated) "" else " (not validated)"}"
    } catch (e: RuntimeException) {
        "unknown"
    }

    fun stop() {
        main.removeCallbacks(check)
        val watching = callback ?: return
        callback = null
        try {
            connectivity?.unregisterNetworkCallback(watching)
        } catch (e: IllegalArgumentException) {
            // Not registered after all.
        }
    }
}
