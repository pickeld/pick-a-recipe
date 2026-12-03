package com.pickel.pickarecipe.cook

import android.content.Context
import android.view.View
import android.view.WindowManager
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import com.pickel.pickarecipe.R

/**
 * P2-6: one activity's wake lock, `FLAG_KEEP_SCREEN_ON` on its window. Pages are keyed by
 * their container view, which outlives a renderer swap but not the page.
 *
 * In the background the flag is off and the leases stay; back on screen the flag returns only
 * if a page still holds one. The web drops its lease while hidden, so it usually has.
 */
class WakeLock private constructor(private val activity: FragmentActivity) : DefaultLifecycleObserver {
    private val leases = WakeLeases<View>()

    fun take(page: View, leaseId: String, url: String) = change { take(page, leaseId, WakeLeases.pathOf(url)) }

    fun release(page: View, leaseId: String) = change { release(page, leaseId) }

    override fun onStart(owner: LifecycleOwner) = apply()

    override fun onStop(owner: LifecycleOwner) = apply()

    override fun onDestroy(owner: LifecycleOwner) = change { clear() }

    private fun change(edit: WakeLeases<View>.() -> Unit) {
        leases.edit()
        apply()
    }

    private fun apply() {
        val started = activity.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
        val window = activity.window
        if (keepScreenOn(leases.held, started)) {
            window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        } else {
            window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        }
    }

    companion object {
        fun of(activity: FragmentActivity): WakeLock {
            val decor = activity.window.decorView
            return decor.getTag(R.id.wake_lock) as? WakeLock ?: WakeLock(activity).also {
                decor.setTag(R.id.wake_lock, it)
                activity.lifecycle.addObserver(it)
            }
        }

        private fun existing(context: Context): WakeLock? =
            (context as? FragmentActivity)?.window?.decorView?.getTag(R.id.wake_lock) as? WakeLock

        /** WebPage hook: [page]'s document went away (a new load, a renderer death, or destroy). */
        fun documentGone(context: Context, page: View) {
            existing(context)?.change { drop(page) }
        }

        /** WebPage hook: [page] committed [url]; a lease from another path is over. */
        fun visited(context: Context, page: View, url: String) {
            existing(context)?.change { visited(page, WakeLeases.pathOf(url)) }
        }
    }
}
