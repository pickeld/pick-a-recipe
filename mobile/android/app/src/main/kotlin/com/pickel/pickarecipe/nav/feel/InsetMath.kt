package com.pickel.pickarecipe.nav.feel

import java.util.Locale

/** Four physical edges in pixels; left and right do not flip in RTL. */
data class Edges(val left: Int = 0, val top: Int = 0, val right: Int = 0, val bottom: Int = 0) {
    companion object {
        val ZERO = Edges()
    }
}

/**
 * What one inset pass does, in device pixels: [padding] goes on the
 * navigator root, [consumed] is taken off the system bars the root passes
 * down (the keyboard is always consumed), and [page] is what the visible
 * document must still avoid by itself.
 */
data class InsetLayout(val padding: Edges, val consumed: Edges, val page: Edges)

/**
 * Windows shorter than this, in dp, hide the tab bar while the keyboard is
 * open. It is the compact height class (WindowSizeClass, under 480dp): a
 * phone in landscape or a short split-screen window. There the toolbar, the
 * tab bar and the keyboard together can leave the page (Shopping's add-item
 * field above all) with no height at all.
 */
const val COMPACT_HEIGHT_DP = 480

/**
 * Whether the tab bar shows. Fullscreen screens (cook mode) never show it;
 * other screens hide it only while the keyboard is open in a compact-height
 * window ([COMPACT_HEIGHT_DP]). A [windowHeightDp] of 0 or less is unknown
 * and counts as tall. Fullscreen is the screen's mode, kept apart from this
 * result: a tab screen with the tab bar hidden for the keyboard is still not
 * fullscreen.
 */
fun showTabBar(fullscreen: Boolean, imeOpen: Boolean, windowHeightDp: Int): Boolean =
    !fullscreen && !(imeOpen && windowHeightDp in 1 until COMPACT_HEIGHT_DP)

/**
 * The inset rules for the navigator root (targetSdk 36 is edge-to-edge and
 * `adjustResize` no longer resizes, so the keyboard is padding too).
 *
 * - With the tab bar: the root pads the bars at left, top and right, and the
 *   bottom navigation bar pads its own bottom inset. The keyboard part above
 *   that inset goes on the root, so the tab bar ends up right above the
 *   keyboard and nothing is padded twice. The page avoids nothing.
 * - A tab screen with the tab bar hidden for the keyboard ([showTabBar]):
 *   the root pads the bars and, at the bottom, the keyboard or the
 *   navigation bar, whichever is taller. The page avoids nothing.
 * - Fullscreen (cook mode, no tab bar): no bar padding, only the keyboard.
 *   The page pads the bars itself through the CSS variables, except the
 *   bottom bar where the keyboard already covers it.
 *
 * [bars] is system bars plus display cutout; [ime] is the keyboard's bottom
 * inset, which includes the navigation bar beneath it while it is open.
 */
fun insetLayout(bars: Edges, ime: Int, fullscreen: Boolean, tabBar: Boolean = !fullscreen): InsetLayout {
    val keyboard = ime.coerceAtLeast(0)
    if (fullscreen) {
        return InsetLayout(
            padding = Edges(bottom = keyboard),
            consumed = Edges.ZERO,
            page = bars.copy(bottom = (bars.bottom - keyboard).coerceAtLeast(0)),
        )
    }
    if (!tabBar) {
        val padding = bars.copy(bottom = maxOf(keyboard, bars.bottom))
        return InsetLayout(padding, consumed = bars, page = Edges.ZERO)
    }
    val padding = Edges(bars.left, bars.top, bars.right, (keyboard - bars.bottom).coerceAtLeast(0))
    // The tab bar still sees the navigation bar below it.
    return InsetLayout(padding, consumed = padding.copy(bottom = 0), page = Edges.ZERO)
}

/** Device pixels to CSS pixels at the default WebView zoom. */
fun cssPx(px: Int, density: Float): String {
    val value = if (density > 0f) px / density else px.toFloat()
    return String.format(Locale.ROOT, "%.2f", value).trimEnd('0').trimEnd('.') + "px"
}

/** The CSS variables the shell sets on `<html>`, edge by edge. */
val INSET_VARIABLES = listOf("top", "right", "bottom", "left")

/**
 * Sets `--native-inset-{top,right,bottom,left}` on `<html>`, and the web's own
 * `--inset-*` to the same values: an inline style wins over the
 * `html.native-app` rule that reads `env(safe-area-inset-*)`, which an Android
 * WebView may report as 0 or, under native padding, double.
 */
fun insetScript(page: Edges, density: Float): String {
    val values = listOf(page.top, page.right, page.bottom, page.left).map { cssPx(it, density) }
    val sets = INSET_VARIABLES.zip(values).joinToString("") { (edge, value) ->
        "s.setProperty('--native-inset-$edge','$value');s.setProperty('--inset-$edge','$value');"
    }
    return "(function(){var s=document.documentElement&&document.documentElement.style;if(!s)return;$sets})()"
}
