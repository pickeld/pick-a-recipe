package com.pickel.pickarecipe.nav.feel

import android.content.Context
import android.content.res.Configuration
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.TextView
import android.view.ContextThemeWrapper
import androidx.core.view.isVisible
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.google.android.material.bottomnavigation.BottomNavigationView
import com.google.android.material.snackbar.Snackbar
import com.pickel.pickarecipe.R
import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * P3-1: the native chrome at font scale 2.0 (Android 14's largest), in English
 * and Hebrew, on a small phone (360 x 640 dp). Every shown text view must have
 * room for all its lines, with nothing ellipsized.
 */
@RunWith(AndroidJUnit4::class)
class LargeFontDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()

    private fun context(language: String, scale: Float = 2f): Context {
        val base = instrumentation.targetContext
        val config = Configuration(base.resources.configuration).apply {
            fontScale = scale
            setLocale(Locale.forLanguageTag(language))
            setLayoutDirection(locale)
        }
        return ContextThemeWrapper(base.createConfigurationContext(config), R.style.Theme_PickARecipe)
    }

    private fun layOut(view: View, context: Context) {
        val density = context.resources.displayMetrics.density
        view.measure(
            View.MeasureSpec.makeMeasureSpec((360 * density).toInt(), View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec((640 * density).toInt(), View.MeasureSpec.EXACTLY),
        )
        view.layout(0, 0, view.measuredWidth, view.measuredHeight)
    }

    private fun cutTexts(root: View): List<String> {
        val cut = mutableListOf<String>()
        fun visit(view: View) {
            if (!view.isVisible) return
            if (view is TextView && view.text.isNotEmpty()) {
                val layout = view.layout
                val needed = (layout?.height ?: 0) + view.compoundPaddingTop + view.compoundPaddingBottom
                val ellipsized = layout != null && (0 until layout.lineCount).any { layout.getEllipsisCount(it) > 0 }
                if (layout == null || ellipsized || view.height < needed) cut += "'${view.text}' (${view.height} < $needed px, ellipsized=$ellipsized)"
            }
            if (view is ViewGroup) (0 until view.childCount).forEach { visit(view.getChildAt(it)) }
        }
        visit(root)
        return cut
    }

    /**
     * Every label whole on one line at each font scale up to 2.0 (the QA bug: "Planne/r"), fitted
     * by the production hook: [keepLabelsOnOneLine] queues the fit after a layout. With
     * labelMaxLines 1 a line count can't show an overflow, so each label's full text width is
     * compared with the room its view gives it.
     */
    @Test
    fun tabBarLabelsFitOnOneLine() = listOf("en", "he").forEach { language ->
        listOf(1f, 1.3f, 1.5f, 2f).forEach { scale ->
            lateinit var root: View
            lateinit var bar: BottomNavigationView
            lateinit var context: Context
            val tabs = listOf(R.string.tab_extraction, R.string.tab_library, R.string.tab_planner, R.string.tab_shopping, R.string.nav_more)
            instrumentation.runOnMainSync {
                context = context(language, scale)
                root = LayoutInflater.from(context).inflate(R.layout.activity_main, null)
                bar = root.findViewById(R.id.tab_bar)
                tabs.forEachIndexed { order, label -> bar.menu.add(0, View.generateViewId(), order, label).setIcon(R.drawable.ic_tab_more) }
                bar.keepLabelsOnOneLine()
                layOut(root, context)
            }
            instrumentation.waitForIdleSync() // runs the fit the layout queued
            instrumentation.runOnMainSync {
                layOut(root, context)
                val where = "$language tab bar at $scale"
                assertEquals(where, emptyList<String>(), cutTexts(bar))
                val titles = tabs.map(context::getString).toSet()
                val overflowing = mutableListOf<String>()
                fun visit(view: View) {
                    if (view is TextView && view.isVisible && view.text.toString() in titles) {
                        val room = view.width - view.compoundPaddingLeft - view.compoundPaddingRight
                        val width = view.paint.measureText(view.text.toString())
                        if (width > room) overflowing += "'${view.text}' ($width > $room px)"
                    }
                    if (view is ViewGroup) (0 until view.childCount).forEach { visit(view.getChildAt(it)) }
                }
                visit(bar)
                assertEquals(where, emptyList<String>(), overflowing)
            }
        }
    }

    @Test
    fun errorOverlayFitsAtDoubleFontScale() = listOf("en", "he").forEach { language ->
        instrumentation.runOnMainSync {
            val context = context(language)
            val parent = FrameLayout(context)
            val overlay = ErrorOverlay(parent, onRetry = {}, onChangeServer = {})
            overlay.show(LoadFailure(FailureKind.SSL, "-11", "https://recipes.example.com/library/a-long-recipe-path"))
            layOut(parent, context)
            assertEquals("$language error overlay", emptyList<String>(), cutTexts(parent))
        }
    }

    @Test
    fun snackbarWrapsLongText() = instrumentation.runOnMainSync {
        val context = context("en")
        val bar = Snackbar.make(FrameLayout(context), "x", Snackbar.LENGTH_LONG).wrapLongText()
        val text = bar.view.findViewById<TextView>(com.google.android.material.R.id.snackbar_text)
        assertTrue(text.maxLines >= SNACKBAR_LINES)
    }
}
