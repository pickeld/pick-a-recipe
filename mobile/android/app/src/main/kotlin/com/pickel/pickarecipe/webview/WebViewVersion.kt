package com.pickel.pickarecipe.webview

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.webkit.WebSettings
import androidx.core.net.toUri
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.bridge.ParBridge

object WebViewVersion {
    /** Vite 8's default build target and Tailwind 4 both need Chrome 111. */
    const val MIN_WEBVIEW_MAJOR = 111

    private const val DEFAULT_PROVIDER = "com.google.android.webview"

    /** Providers whose `versionName` is the Chromium version. */
    private val CHROMIUM_VERSIONED = setOf(DEFAULT_PROVIDER, "com.android.webview")

    // [0-9], not \d: Android's ICU regex matches any Unicode digit with \d.
    private val MAJOR = Regex("^([0-9]+)(\\.|$)")
    private val CHROME_MAJOR = Regex("Chrome/([0-9]+)\\.")

    /** The decimal major of a WebView `versionName`, or null if there is none. */
    fun parseMajor(versionName: String?): Int? =
        versionName?.let { MAJOR.find(it) }?.groupValues?.get(1)?.toIntOrNull()

    /** The Chromium major in a WebView user agent, or null if there is none. */
    fun parseChromeMajor(userAgent: String?): Int? =
        userAgent?.let { CHROME_MAJOR.find(it) }?.groupValues?.get(1)?.toIntOrNull()

    fun isSupported(versionName: String?): Boolean = (parseMajor(versionName) ?: 0) >= MIN_WEBVIEW_MAJOR

    /**
     * Whether the [provider] package can run the web app. Other vendors' WebViews
     * use their own `versionName`, so for them the Chromium major comes from the
     * user agent; if that can't be read either, the app lets them through rather
     * than block a WebView it can't judge.
     */
    fun isSupported(provider: String?, versionName: String?, userAgent: () -> String?): Boolean = when (provider) {
        null -> false
        in CHROMIUM_VERSIONED -> isSupported(versionName)
        else -> parseChromeMajor(userAgent())?.let { it >= MIN_WEBVIEW_MAJOR } ?: true
    }

    fun isSupported(context: Context): Boolean {
        val info = current(context)
        return try {
            isSupported(info?.packageName, info?.versionName) { WebSettings.getDefaultUserAgent(context) } &&
                ParBridge.isSupported() &&
                // P1-3c: each account gets its own profile; without them nothing may load.
                WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE)
        } catch (e: RuntimeException) {
            // The provider can't be loaded (missing, disabled, mid-update): block, so
            // "Try again" rechecks, rather than hand off to a WebView that won't start.
            false
        }
    }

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
