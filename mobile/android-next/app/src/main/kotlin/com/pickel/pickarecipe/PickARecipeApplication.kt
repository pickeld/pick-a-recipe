package com.pickel.pickarecipe

import android.app.Application
import android.content.Context

class PickARecipeApplication : Application() {
    val graph by lazy { AppGraph(this) }
}

val Context.appGraph: AppGraph get() = (applicationContext as PickARecipeApplication).graph
