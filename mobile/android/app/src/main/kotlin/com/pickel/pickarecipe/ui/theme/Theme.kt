package com.pickel.pickarecipe.ui.theme

import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.Color

// Same values as res/values*/colors.xml, which the splash and window use.
private val Brand = Color(0xFF6366F1)
private val BackgroundLight = Color(0xFFFFFFFF)
private val BackgroundDark = Color(0xFF0A0A0A)

internal val LightColors = lightColorScheme(
    primary = Brand,
    background = BackgroundLight,
    surface = BackgroundLight,
)

internal val DarkColors = darkColorScheme(
    primary = Brand,
    background = BackgroundDark,
    surface = BackgroundDark,
)

/**
 * The brand colours, or the wallpaper's where [DynamicColourStore] says so. The option is read
 * once per composition: changing it recreates the activity (MoreFragment).
 */
@Composable
fun PickARecipeTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val context = LocalContext.current
    val dynamic = remember(context) { DynamicColourStore(context).active }
    // The same test as usesDynamicColour, spelled out so lint sees the API check.
    val scheme = when {
        dynamic && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ->
            if (darkTheme) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
        darkTheme -> DarkColors
        else -> LightColors
    }
    MaterialTheme(colorScheme = scheme, content = content)
}
