package com.pickel.pickarecipe.timers

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.os.Build
import android.provider.Settings
import androidx.annotation.RequiresApi
import androidx.core.content.edit
import androidx.core.net.toUri
import androidx.fragment.app.FragmentActivity
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.pickel.pickarecipe.R

/**
 * Once per install, when the first timer starts without `SCHEDULE_EXACT_ALARM`: explain why
 * on-time alarms matter and offer the system page that grants them. The grant's broadcast and
 * [KitchenTimers.resumed] then move running timers to exact alarms.
 */
object ExactAlarmPrompt {
    private const val PREFS = "kitchen-timers"
    private const val KEY_EXPLAINED = "exactAlarmExplained"

    /** Only in [AlarmMode.WINDOW], and only if it was never shown. */
    fun shouldExplain(mode: AlarmMode, explained: Boolean): Boolean = mode == AlarmMode.WINDOW && !explained

    /** Shows the explanation over [activity] if it is due; it counts as shown once it is on screen. */
    fun showIfDue(activity: FragmentActivity) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
        val prefs = activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        if (!shouldExplain(KitchenTimers.mode(activity), prefs.getBoolean(KEY_EXPLAINED, false))) return
        if (activity.isFinishing || activity.supportFragmentManager.isStateSaved) return
        MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.timers_exact_title)
            .setMessage(R.string.timers_exact_message)
            .setPositiveButton(R.string.timers_exact_open) { _, _ -> openSettings(activity) }
            .setNegativeButton(R.string.timers_exact_later, null)
            .show()
        prefs.edit { putBoolean(KEY_EXPLAINED, true) }
    }

    /** "Alarms & reminders" for this package. */
    @RequiresApi(Build.VERSION_CODES.S)
    private fun openSettings(activity: FragmentActivity) {
        val intent = Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, "package:${activity.packageName}".toUri())
        try {
            activity.startActivity(intent)
        } catch (e: ActivityNotFoundException) {
            // A device without the page: the service keeps ringing on time.
        }
    }
}
