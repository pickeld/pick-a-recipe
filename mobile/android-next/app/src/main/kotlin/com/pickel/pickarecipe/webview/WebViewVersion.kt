package com.pickel.pickarecipe.webview

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import androidx.core.net.toUri
import androidx.webkit.WebViewCompat

object WebViewVersion {
    /** Vite 8's default build target and Tailwind 4 both need Chrome 111. */
    const val MIN_WEBVIEW_MAJOR = 111

    private const val DEFAULT_PROVIDER = "com.google.android.webview"
    private val MAJOR = Regex("^(\\d+)(\\.|$)")

    /** The decimal major of a WebView `versionName`, or null if there is none. */
    fun parseMajor(versionName: String?): Int? =
        versionName?.let { MAJOR.find(it) }?.groupValues?.get(1)?.toIntOrNull()

    fun isSupported(versionName: String?): Boolean = (parseMajor(versionName) ?: 0) >= MIN_WEBVIEW_MAJOR

    fun current(context: Context): PackageInfo? = WebViewCompat.getCurrentWebViewPackage(context)

    /** Opens the provider's store page in Google Play, else on the web. False if neither opens. */
    fun openStorePage(context: Context): Boolean {
        val provider = current(context)?.packageName ?: DEFAULT_PROVIDER
        val market = Intent(Intent.ACTION_VIEW, "market://details?id=$provider".toUri())
            .setPackage("com.android.vending")
        val web = Intent(Intent.ACTION_VIEW, "https://play.google.com/store/apps/details?id=$provider".toUri())
        return listOf(market, web).any { intent ->
            try {
                context.startActivity(intent)
                true
            } catch (e: ActivityNotFoundException) {
                false
            }
        }
    }
}
