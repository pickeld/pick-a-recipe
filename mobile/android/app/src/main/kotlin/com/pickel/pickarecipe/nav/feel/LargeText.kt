package com.pickel.pickarecipe.nav.feel

import android.widget.TextView
import com.google.android.material.snackbar.Snackbar

/**
 * P3-1 large fonts: Material cuts a snackbar's message at two lines, which at
 * font scale 2.0 drops most of a toast. It wraps to [SNACKBAR_LINES] instead.
 */
fun Snackbar.wrapLongText(): Snackbar = apply {
    view.findViewById<TextView>(com.google.android.material.R.id.snackbar_text)?.maxLines = SNACKBAR_LINES
}

const val SNACKBAR_LINES = 6
