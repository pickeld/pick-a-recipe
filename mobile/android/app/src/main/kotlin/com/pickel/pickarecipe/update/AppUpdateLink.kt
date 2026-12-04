package com.pickel.pickarecipe.update

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.net.toUri

/**
 * Where this install gets its updates: the Play listing when Play installed it, otherwise the
 * latest GitHub release ([UpdateSource.links]). Shared by the resume banner's "App update
 * available" and the startup "Update the app" screen.
 */
object AppUpdateLink {
    /** Opens the first link something can handle; false when nothing could. */
    fun open(context: Context): Boolean = UpdateSource.links(installer(context), context.packageName).any { link ->
        val intent = Intent(Intent.ACTION_VIEW, link.toUri())
        if (link.startsWith("market:")) intent.setPackage(UpdateSource.PLAY_STORE)
        try {
            context.startActivity(intent)
            true
        } catch (e: ActivityNotFoundException) {
            false
        }
    }

    private fun installer(context: Context): String? = try {
        val pm = context.packageManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            pm.getInstallSourceInfo(context.packageName).installingPackageName
        } else {
            @Suppress("DEPRECATION")
            pm.getInstallerPackageName(context.packageName)
        }
    } catch (e: PackageManager.NameNotFoundException) {
        null
    } catch (e: IllegalArgumentException) {
        null
    }
}
