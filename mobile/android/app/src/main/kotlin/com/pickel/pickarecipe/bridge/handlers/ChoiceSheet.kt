package com.pickel.pickarecipe.bridge.handlers

import android.content.Context
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.widget.NestedScrollView
import androidx.core.widget.TextViewCompat
import androidx.fragment.app.FragmentActivity
import com.google.android.material.R as M
import com.google.android.material.bottomsheet.BottomSheetBehavior
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.color.MaterialColors
import com.google.android.material.divider.MaterialDivider
import com.pickel.pickarecipe.R

/**
 * A native menu or select as a bottom sheet: an optional title, one row per
 * [ChoiceRow], a divider between sections. [onDone] runs once when the sheet
 * closes, with the chosen row's key or null.
 */
internal object ChoiceSheet {
    fun show(activity: FragmentActivity, spec: ChoiceSpec, onDone: (String?) -> Unit): BottomSheetDialog {
        val dialog = BottomSheetDialog(activity)
        var chosen: String? = null
        val list = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(8), 0, dp(8))
        }
        spec.title?.let { list.addView(title(activity, it)) }
        spec.rows.forEachIndexed { index, row ->
            if (spec.startsSection(index)) list.addView(MaterialDivider(activity), divider(list))
            list.addView(row(activity, row) {
                chosen = row.key
                dialog.dismiss()
            })
        }
        dialog.setContentView(NestedScrollView(activity).apply { addView(list) })
        // P3-1: TalkBack names the new window by its title; without one it read every row as one
        // run, last row first in RTL. Then it lands on the first row, as in LTR.
        dialog.setTitle(spec.title ?: activity.getString(R.string.choice_sheet_title))
        dialog.behavior.state = BottomSheetBehavior.STATE_EXPANDED
        dialog.behavior.skipCollapsed = true
        dialog.setOnDismissListener { onDone(chosen) }
        dialog.show()
        return dialog
    }

    private fun divider(list: View) = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
        topMargin = list.dp(8)
        bottomMargin = list.dp(8)
    }

    private fun title(context: Context, text: String) = TextView(context).apply {
        this.text = text
        TextViewCompat.setTextAppearance(this, attr(context, M.attr.textAppearanceTitleMedium))
        setPadding(dp(24), dp(12), dp(24), dp(12))
        ViewCompat.setAccessibilityHeading(this, true)
    }

    private fun row(context: Context, row: ChoiceRow, onClick: () -> Unit) = TextView(context).apply {
        text = row.label
        TextViewCompat.setTextAppearance(this, attr(context, M.attr.textAppearanceBodyLarge))
        layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        minHeight = dp(56)
        gravity = Gravity.CENTER_VERTICAL or Gravity.START
        textAlignment = View.TEXT_ALIGNMENT_VIEW_START
        // P3-1: a label that wraps at large font sizes keeps clear of the row's edges.
        setPadding(dp(24), dp(8), dp(24), dp(8))
        compoundDrawablePadding = dp(16)
        setBackgroundResource(attr(context, android.R.attr.selectableItemBackground))
        if (row.destructive) setTextColor(MaterialColors.getColor(this, androidx.appcompat.R.attr.colorError))
        val end = when {
            row.checked == true -> R.drawable.ic_check
            row.submenu -> R.drawable.ic_chevron_end
            else -> null
        }
        end?.let { setCompoundDrawablesRelativeWithIntrinsicBounds(null, null, ContextCompat.getDrawable(context, it), null) }
        row.checked?.let {
            ViewCompat.setStateDescription(this, context.getString(if (it) R.string.chrome_checked else R.string.chrome_not_checked))
        }
        if (row.disabled) {
            isEnabled = false
            alpha = DISABLED_ALPHA
        } else {
            setOnClickListener { onClick() }
        }
    }

    private fun attr(context: Context, id: Int): Int = TypedValue().also { context.theme.resolveAttribute(id, it, true) }.resourceId

    private fun View.dp(value: Int) = (value * resources.displayMetrics.density).toInt()

    private const val DISABLED_ALPHA = 0.38f
}
