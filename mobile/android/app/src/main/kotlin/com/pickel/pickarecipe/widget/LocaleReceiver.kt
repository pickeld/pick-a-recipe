package com.pickel.pickarecipe.widget

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.pickel.pickarecipe.appGraph

/**
 * The system language changed: every placed widget is redrawn in it, without waiting for the app
 * to open. ACTION_LOCALE_CHANGED is one of the implicit broadcasts a manifest receiver still gets.
 */
class LocaleReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_LOCALE_CHANGED) return
        val pending = goAsync()
        context.appGraph.widgets.localeChanged().invokeOnCompletion { pending.finish() }
    }
}
