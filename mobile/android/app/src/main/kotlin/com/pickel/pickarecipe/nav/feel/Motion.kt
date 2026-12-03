package com.pickel.pickarecipe.nav.feel

import android.content.Context
import android.provider.Settings
import com.pickel.pickarecipe.R

/**
 * P3-1 Reduce Motion: the shell's own animations (screen pushes and pops, the
 * splash cover's fade) are off when the user turned animations off. Android's
 * "Remove animations" accessibility switch and the developer option both set
 * the animator duration scale to 0, so that one setting covers them.
 */
object Motion {
    /** The four animators of a pushed screen: enter, exit, pop enter, pop exit. */
    val SCREEN = intArrayOf(R.animator.screen_enter, R.animator.screen_exit, R.animator.screen_pop_enter, R.animator.screen_pop_exit)

    /** Whether motion is off for [animatorScale]; null (the setting could not be read) keeps it on. */
    fun reducedFor(animatorScale: Float?): Boolean = animatorScale == 0f

    /** Read each time: the user can change it while the app runs. */
    fun reduced(context: Context): Boolean = reducedFor(
        runCatching { Settings.Global.getFloat(context.contentResolver, Settings.Global.ANIMATOR_DURATION_SCALE, 1f) }.getOrNull(),
    )

    /** The animators for a pushed screen, or null to show and hide it in place. */
    fun screenAnimations(reduced: Boolean): IntArray? = if (reduced) null else SCREEN

    /** [ms] when motion is on, else 0. */
    fun durationMs(reduced: Boolean, ms: Long): Long = if (reduced) 0 else ms
}
