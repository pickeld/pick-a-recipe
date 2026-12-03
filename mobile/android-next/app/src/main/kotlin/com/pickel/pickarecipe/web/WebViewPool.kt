package com.pickel.pickarecipe.web

/**
 * One standby WebView with the SPA shell loaded, never on screen. A push
 * takes it only once its document has rendered (see [DocumentGate]), and
 * then still loads cold if the `navigate` it sends is never confirmed;
 * otherwise the push is a pool miss and loads cold.
 */
class WebViewPool(private val create: () -> WebPage, private val shellUrl: () -> String) {
    /** Off until the first screen's visitRendered, so the standby never competes with startup. */
    var enabled = false
        private set
    var standby: WebPage? = null
        private set

    fun enable() {
        enabled = true
        refill()
    }

    fun refill() {
        if (enabled && standby == null) standby = create().also { it.load(shellUrl()) }
    }

    fun take(): WebPage? = standby?.takeIf { it.canEmit }?.also { standby = null }

    /** True when [page] was the standby; it is gone and will be refilled later. */
    fun discard(page: WebPage): Boolean {
        if (page !== standby) return false
        drop()
        return true
    }

    fun drop() {
        standby?.destroy()
        standby = null
    }
}
