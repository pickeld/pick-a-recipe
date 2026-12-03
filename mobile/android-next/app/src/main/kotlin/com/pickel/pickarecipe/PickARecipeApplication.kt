package com.pickel.pickarecipe

import android.app.Application
import android.content.Context

class PickARecipeApplication : Application() {
    val graph by lazy { AppGraph(this) }

    override fun onCreate() {
        super.onCreate()
        // Profiles a sign-out left behind, whatever stopped their deletion before.
        graph.profiles.sweep()
    }
}

val Context.appGraph: AppGraph get() = (applicationContext as PickARecipeApplication).graph
