package com.pickel.pickarecipe.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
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

@Composable
fun PickARecipeTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = if (darkTheme) DarkColors else LightColors, content = content)
}
