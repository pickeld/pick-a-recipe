// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.hotwire

import android.annotation.SuppressLint
import android.webkit.WebSettings
import dev.hotwire.core.turbo.webview.HotwireWebView

/**
 * Hotwire's WebView with our user agent and `par` channel. Hotwire creates one
 * per tab session through `Hotwire.config.makeCustomWebView`, before the
 * session's first load, so both are in place for the first request.
 */
@SuppressLint("ViewConstructor")
class ParWebView(private val host: HotwireHost) : HotwireWebView(host, null) {
    val bridge = ParBridge(this, host.launch.server, host)
    var goneReported = false
    private var destroyed = false

    init {
        // HotwireWebView's init just set Hotwire's UA, which puts its own tokens
        // before the stock UA. Replace it: stock first, our suffix last.
        settings.userAgentString = ParProtocol.userAgent(WebSettings.getDefaultUserAgent(host), BuildConfig.VERSION_CODE.toString())
        bridge.install()
        live++
        host.onWebViewsChanged()
    }

    override fun destroy() {
        if (!destroyed) {
            destroyed = true
            live--
            host.onWebViewsChanged()
        }
        super.destroy()
    }

    companion object {
        /** Live instances, for the status JSON. */
        var live = 0
            private set
    }
}
