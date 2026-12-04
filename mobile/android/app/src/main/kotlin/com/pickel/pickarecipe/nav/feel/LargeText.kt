package com.pickel.pickarecipe.nav.feel

import android.os.Handler
import android.os.Looper
import android.text.TextUtils
import android.util.TypedValue
import android.view.View
import android.view.ViewGroup
import android.widget.TextView
import androidx.core.view.children
import androidx.core.view.isGone
import androidx.core.view.size
import com.google.android.material.navigation.NavigationBarView
import com.google.android.material.snackbar.Snackbar
import com.pickel.pickarecipe.R

/**
 * P3-1 large fonts: Material cuts a snackbar's message at two lines, which at
 * font scale 2.0 drops most of a toast. It wraps to [SNACKBAR_LINES] instead.
 */
fun Snackbar.wrapLongText(): Snackbar = apply {
    view.findViewById<TextView>(com.google.android.material.R.id.snackbar_text)?.maxLines = SNACKBAR_LINES
}

const val SNACKBAR_LINES = 6

/** Below this a tab label is not shrunk to fit (Material's unscaled label size); it ellipsizes instead. */
const val TAB_LABEL_MIN_DP = 12f

/**
 * P3-1 large fonts, the tab bar: a label is one line (labelMaxLines 1) and scales with the font
 * as far as the widest label still fits its tab, never below [TAB_LABEL_MIN_DP]. At font scale
 * 2.0 a 12sp label is 24dp, so "Shopping" broke mid-word in a 72dp tab; Material's guidance is
 * that navigation labels neither wrap nor truncate, and this keeps that while letting short
 * labels (Hebrew's) scale fully. Only the chrome label is capped: TalkBack reads the item's title
 * as before, and page text scales in full.
 */
fun NavigationBarView.keepLabelsOnOneLine() {
    // The main looper, not View.post: that waits for a window, and the device test lays the bar out without one.
    addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ -> mainHandler.post { fitTabLabels(this) } }
}

private val mainHandler by lazy { Handler(Looper.getMainLooper()) }

/** One fitting pass over [bar]'s laid-out labels; [keepLabelsOnOneLine] runs it after each layout. */
fun fitTabLabels(bar: NavigationBarView) {
    val count = bar.menu.size
    if (count == 0 || bar.width == 0) return
    val titles = bar.menu.children.mapNotNull { it.title?.toString() }.toSet()
    val tabWidth = bar.width / count + 1
    val labels = mutableListOf<TextView>()
    fun visit(view: View) {
        if (view.isGone) return
        if (view is TextView && view.text.toString() in titles) labels += view
        if (view is ViewGroup) view.children.forEach(::visit)
    }
    visit(bar)
    if (labels.isEmpty()) return
    val density = bar.resources.displayMetrics.density
    val factor = labels.minOf { label ->
        val base = label.getTag(R.id.tab_label_base_size) as? Float ?: label.textSize.also { label.setTag(R.id.tab_label_base_size, it) }
        val width = label.paint.measureText(label.text.toString()) * base / label.textSize
        tabLabelFactor(width, labelRoom(label, tabWidth))
    }
    for (label in labels) {
        label.ellipsize = TextUtils.TruncateAt.END
        val target = tabLabelSize(label.getTag(R.id.tab_label_base_size) as Float, TAB_LABEL_MIN_DP * density, factor)
        if (kotlin.math.abs(label.textSize - target) > 0.5f) label.setTextSize(TypedValue.COMPLEX_UNIT_PX, target)
    }
}

/** The width the label's tab leaves it: its outermost ancestor no wider than one tab, less padding. */
private fun labelRoom(label: TextView, tabWidth: Int): Float {
    var item: View = label
    var parent = label.parent as? View
    while (parent != null && parent.width in 1..tabWidth) {
        item = parent
        parent = parent.parent as? View
    }
    val padding = item.paddingLeft + item.paddingRight + label.totalPaddingLeft + label.totalPaddingRight
    return (item.width - padding - 2).toFloat()
}

/** How much a label [width] px wide at its scaled size must shrink to fit [room]: at most 1. */
fun tabLabelFactor(width: Float, room: Float): Float = if (width <= 0f || width <= room) 1f else (room / width).coerceAtLeast(0f)

/** The label's size: [basePx] (font-scaled) times [factor], but not below [minPx] unless [basePx] already is. */
fun tabLabelSize(basePx: Float, minPx: Float, factor: Float): Float = maxOf(minOf(basePx, minPx), basePx * factor.coerceAtMost(1f))
