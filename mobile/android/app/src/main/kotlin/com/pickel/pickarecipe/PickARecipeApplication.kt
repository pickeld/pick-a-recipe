package com.pickel.pickarecipe

import android.app.Application
import android.content.Context
import com.pickel.pickarecipe.diagnostics.AppLog
import com.pickel.pickarecipe.more.AppearanceStore
import com.pickel.pickarecipe.push.FirebaseSetup
import com.pickel.pickarecipe.ui.theme.DynamicColourStore
import kotlinx.coroutines.MainScope
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

class PickARecipeApplication : Application() {
    val graph by lazy { AppGraph(this) }

    override fun onCreate() {
        super.onCreate()
        AppLog.init(cacheDir) // P3-3: earlier runs' warnings for "Share diagnostics"
        AppearanceStore(this).applyStored() // below API 31 AppCompat forgets the night mode with the process
        DynamicColourStore.install(this) // Material You on API 31+, unless turned off in More > Appearance
        // P2-9: FCM delivers to a process it starts, so the app exists before any message or new token.
        FirebaseSetup.ready(this)
        graph.startSessionEnds() // before anything loads the stored session
        graph.widgets.startTimers()
        // Profiles a sign-out left behind, whatever stopped their deletion before. Not before the
        // stored session is loaded: a stale ledger must not doom the account about to be restored.
        MainScope().launch {
            graph.sessionManager.loaded.first { it }
            graph.widgets.refreshAll() // a widget drawn before a sign-out this process never saw
            graph.profiles.sweep()
        }
    }
}

val Context.appGraph: AppGraph get() = (applicationContext as PickARecipeApplication).graph
