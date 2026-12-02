// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.hotwire

import android.util.Log
import dev.hotwire.core.logging.HotwireLogLevel
import dev.hotwire.core.logging.HotwireLogger

/**
 * Hotwire's logger, plus the only view the app has of TurboSessionChannel's
 * trust decisions: the channel is internal, so the channel audit reads its log
 * lines. Fragile by design; the strings come from hotwire-native-android 1.4.1
 * (JavascriptChannel.receive and Session.dispatchTurboSessionMessage).
 */
object SpikeLogger : HotwireLogger {
    override var logLevel = HotwireLogLevel.DEBUG

    /** Called on the main thread, where the message listener delivers. */
    var onTurboChannel: ((accepted: Boolean, mainFrame: Boolean?) -> Unit)? = null

    override fun v(tag: String, msg: () -> String) {
        if (logLevel.priority <= HotwireLogLevel.VERBOSE.priority) Log.v(tag, msg())
    }

    override fun d(tag: String, msg: () -> String) {
        if (logLevel.priority <= HotwireLogLevel.DEBUG.priority) Log.d(tag, msg())
    }

    override fun i(tag: String, msg: () -> String) {
        if (logLevel.priority <= HotwireLogLevel.INFO.priority) Log.i(tag, msg())
    }

    override fun w(tag: String, msg: () -> String) {
        val message = msg()
        observe(message)
        if (logLevel.priority <= HotwireLogLevel.WARN.priority) Log.w(tag, message)
    }

    override fun e(tag: String, throwable: Throwable?, msg: () -> String) {
        if (logLevel.priority <= HotwireLogLevel.ERROR.priority) Log.e(tag, msg(), throwable)
    }

    private fun observe(message: String) {
        if (!message.contains("channel: $TURBO_CHANNEL")) return
        when {
            message.startsWith("javascriptMessageBlockedForUntrustedOrigin") ->
                onTurboChannel?.invoke(false, message.contains("isMainFrame: true"))
            // The probe's {name: "log"} passes the frame and origin gate, then is unknown.
            // Hotwire checks the main frame first, so an accepted message is a main-frame one.
            message.startsWith("javascriptMessageUnknown") && message.contains("name: log") ->
                onTurboChannel?.invoke(true, null)
        }
    }

    private const val TURBO_CHANNEL = "TurboSessionChannel"
}
