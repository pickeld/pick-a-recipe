package com.pickel.pickarecipe.nav.feel

import android.view.View
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsAnimationCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.isVisible
import com.pickel.pickarecipe.web.WebPage

/**
 * Applies [insetLayout] to the navigator [root] and follows the keyboard
 * frame by frame, so a bottom-fixed field (the shopping add-item input)
 * rides above it. Fullscreen is "the tab bar is hidden": MainActivity hides
 * it for fullscreen screens only. The visible page gets the bars it must
 * avoid as CSS variables ([insetScript]).
 */
class InsetController(
    private val root: View,
    private val tabBar: View,
    private val visiblePage: () -> WebPage?,
) {
    private val density = root.resources.displayMetrics.density
    private var last: WindowInsetsCompat? = null
    private var animating = false
    private var animatedIme = 0
    private var appliedIme = 0
    private var exported: Pair<WebPage, Edges>? = null

    init {
        ViewCompat.setOnApplyWindowInsetsListener(root) { _, insets ->
            last = insets
            // While the keyboard animates, the frames own the IME padding.
            apply(insets, if (animating) animatedIme else imeOf(insets))
        }
        ViewCompat.setWindowInsetsAnimationCallback(root, object : WindowInsetsAnimationCompat.Callback(DISPATCH_MODE_STOP) {
            override fun onPrepare(animation: WindowInsetsAnimationCompat) {
                if (isIme(animation)) {
                    animating = true
                    animatedIme = appliedIme
                }
            }

            override fun onProgress(
                insets: WindowInsetsCompat,
                running: MutableList<WindowInsetsAnimationCompat>,
            ): WindowInsetsCompat {
                if (animating && running.any(::isIme)) {
                    animatedIme = imeOf(insets)
                    apply(insets, animatedIme)
                }
                return insets
            }

            override fun onEnd(animation: WindowInsetsAnimationCompat) {
                if (!isIme(animation)) return
                animating = false
                last?.let { apply(it, imeOf(it)) }
            }
        })
    }

    /** Sets the CSS variables on [page]; [force] after a document load, which drops them. */
    fun export(page: WebPage? = visiblePage(), force: Boolean = false) {
        page ?: return
        val edges = layout(last ?: return, appliedIme).page
        if (!force && exported?.first === page && exported?.second == edges) return
        exported = page to edges
        page.evaluate(insetScript(edges, density))
    }

    private fun layout(insets: WindowInsetsCompat, ime: Int) =
        insetLayout(barsOf(insets), ime, fullscreen = !tabBar.isVisible)

    private fun apply(insets: WindowInsetsCompat, ime: Int): WindowInsetsCompat {
        appliedIme = ime
        val layout = layout(insets, ime)
        with(layout.padding) { root.setPadding(left, top, right, bottom) }
        export()
        val bars = insets.getInsets(BARS)
        val consumed = layout.consumed
        return WindowInsetsCompat.Builder(insets)
            .setInsets(
                BARS,
                Insets.of(
                    (bars.left - consumed.left).coerceAtLeast(0),
                    (bars.top - consumed.top).coerceAtLeast(0),
                    (bars.right - consumed.right).coerceAtLeast(0),
                    (bars.bottom - consumed.bottom).coerceAtLeast(0),
                ),
            )
            .setInsets(WindowInsetsCompat.Type.ime(), Insets.NONE)
            .build()
    }

    private companion object {
        val BARS = WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()

        fun isIme(animation: WindowInsetsAnimationCompat) = (animation.typeMask and WindowInsetsCompat.Type.ime()) != 0

        fun imeOf(insets: WindowInsetsCompat) = insets.getInsets(WindowInsetsCompat.Type.ime()).bottom

        fun barsOf(insets: WindowInsetsCompat) = insets.getInsets(BARS).let { Edges(it.left, it.top, it.right, it.bottom) }
    }
}
