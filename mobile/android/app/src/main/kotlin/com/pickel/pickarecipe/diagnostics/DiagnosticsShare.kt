package com.pickel.pickarecipe.diagnostics

import android.app.ActivityManager
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.os.Build
import android.widget.Toast
import androidx.core.content.FileProvider
import com.pickel.pickarecipe.BuildConfig
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.locale.AppLocales
import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import com.pickel.pickarecipe.server.APP_MIN_BRIDGE_LEVEL
import com.pickel.pickarecipe.webview.WebViewVersion
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.Locale

/**
 * P3-3 "Share diagnostics": a plain-text report the user chooses to send through the system
 * share sheet. Nothing is sent by the app itself.
 */
object DiagnosticsShare {
    /** The report goes in EXTRA_TEXT too while it is at most this long. */
    private const val INLINE_LIMIT = 4_000

    fun collect(context: Context, server: String?): DiagnosticsInput {
        val webView = runCatching { WebViewVersion.current(context) }.getOrNull()
        return DiagnosticsInput(
            generatedAt = Instant.now(),
            versionName = BuildConfig.VERSION_NAME,
            versionCode = BuildConfig.VERSION_CODE,
            buildType = BuildConfig.BUILD_TYPE,
            androidRelease = Build.VERSION.RELEASE,
            sdkInt = Build.VERSION.SDK_INT,
            device = "${Build.MANUFACTURER} ${Build.MODEL}",
            webViewPackage = webView?.packageName,
            webViewVersion = webView?.versionName,
            locale = Locale.getDefault().toLanguageTag(),
            appLanguage = runCatching { AppLocales.forWeb().code }.getOrDefault("unknown"),
            bridgeLevel = APP_BRIDGE_LEVEL,
            minBridgeLevel = APP_MIN_BRIDGE_LEVEL,
            server = server,
            handshake = AppLog.lastHandshake,
            exits = exits(context),
            logLines = AppLog.recent(),
        )
    }

    private fun exits(context: Context): List<ExitRecord>? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return null
        val manager = context.getSystemService(ActivityManager::class.java) ?: return emptyList()
        return try {
            manager.getHistoricalProcessExitReasons(null, 0, DiagnosticsReport.MAX_EXITS).map {
                ExitRecord(it.reason, it.timestamp, it.importance, it.status, it.description)
            }
        } catch (e: RuntimeException) {
            AppLog.w(TAG, "exit reasons unavailable", e)
            emptyList()
        }
    }

    /** Writes [report] to the cache, replacing the last one; null if it could not. Call off the main thread. */
    fun writeReport(context: Context, report: String): File? {
        val dir = File(context.cacheDir, "diagnostics/share")
        return try {
            dir.mkdirs()
            dir.listFiles()?.forEach { it.delete() }
            File(dir, "pick-a-recipe-diagnostics.txt").apply { writeText(report) }
        } catch (e: IOException) {
            AppLog.w(TAG, "could not write the report", e)
            null
        }
    }

    fun share(context: Context, report: String, file: File?) {
        val subject = context.getString(R.string.diagnostics_subject)
        val intent = Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_SUBJECT, subject)
        val uri = file?.let { runCatching { FileProvider.getUriForFile(context, "${context.packageName}.files", it) }.getOrNull() }
        if (uri != null) {
            intent.putExtra(Intent.EXTRA_STREAM, uri)
            intent.clipData = ClipData.newRawUri(subject, uri)
            intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        if (uri == null || report.length <= INLINE_LIMIT) intent.putExtra(Intent.EXTRA_TEXT, report)
        try {
            context.startActivity(Intent.createChooser(intent, context.getString(R.string.diagnostics_chooser_title)))
        } catch (e: ActivityNotFoundException) {
            Toast.makeText(context, R.string.diagnostics_share_failed, Toast.LENGTH_LONG).show()
        }
    }

    private const val TAG = "Diagnostics"
}
