package com.pickel.pickarecipe.diagnostics

import java.time.Instant

/** The handshake fields a report carries; never the features or anything account-specific. */
data class HandshakeSummary(val schema: Int, val bridgeMin: Int, val bridgeMax: Int, val webBuild: String) {
    fun describe() = "schema $schema, bridge $bridgeMin..$bridgeMax, web_build ${webBuild.take(64)}"
}

/** One ApplicationExitInfo, as plain values so the report builds on the JVM. */
data class ExitRecord(val reason: Int, val timestamp: Long, val importance: Int, val status: Int, val description: String?)

data class DiagnosticsInput(
    val generatedAt: Instant,
    val versionName: String,
    val versionCode: Int,
    val buildType: String,
    val androidRelease: String,
    val sdkInt: Int,
    val device: String,
    val webViewPackage: String?,
    val webViewVersion: String?,
    val locale: String,
    val appLanguage: String,
    val bridgeLevel: Int,
    val minBridgeLevel: Int,
    /** The saved server's address; the report keeps only its origin. */
    val server: String?,
    val handshake: HandshakeSummary?,
    /** Null below API 30, where Android keeps no exit history. */
    val exits: List<ExitRecord>?,
    val logLines: List<String>,
)

object DiagnosticsReport {
    const val MAX_EXITS = 5

    fun build(input: DiagnosticsInput): String = buildString {
        appendLine("Pick-a-Recipe diagnostics")
        appendLine("Generated: ${input.generatedAt}")
        appendLine()
        appendLine("App: ${input.versionName} (${input.versionCode}), ${input.buildType}")
        appendLine("Android: ${input.androidRelease} (SDK ${input.sdkInt})")
        appendLine("Device: ${Redact.text(input.device)}")
        val webView = input.webViewPackage?.let { "$it ${input.webViewVersion ?: "unknown version"}" } ?: "none"
        appendLine("WebView: $webView")
        appendLine("Locale: ${input.locale}, app language: ${input.appLanguage}")
        appendLine("Bridge: ${input.bridgeLevel} (lowest spoken ${input.minBridgeLevel})")
        appendLine("Server: ${input.server?.let(Redact::origin) ?: "none"}")
        appendLine("Last handshake: ${input.handshake?.let { Redact.text(it.describe()) } ?: "none this run"}")
        appendLine()
        appendLine("Recent exits:")
        when {
            input.exits == null -> appendLine("  not available below Android 11")
            input.exits.isEmpty() -> appendLine("  none recorded")
            else -> input.exits.sortedByDescending { it.timestamp }.take(MAX_EXITS).forEach { appendLine("  ${exitLine(it)}") }
        }
        appendLine()
        appendLine("Recent app log (${input.logLines.size} lines):")
        if (input.logLines.isEmpty()) appendLine("  none")
        input.logLines.forEach { appendLine("  ${Redact.text(it)}") }
    }

    fun exitLine(exit: ExitRecord): String {
        val description = exit.description?.takeIf { it.isNotBlank() }?.let { ", ${Redact.text(it).take(200)}" }.orEmpty()
        return "${Instant.ofEpochMilli(exit.timestamp)} ${reasonName(exit.reason)}, " +
            "${importanceName(exit.importance)}, status ${exit.status}$description"
    }

    /** ApplicationExitInfo.REASON_* names; the values are fixed API constants. */
    fun reasonName(reason: Int): String = when (reason) {
        0 -> "UNKNOWN"
        1 -> "EXIT_SELF"
        2 -> "SIGNALED"
        3 -> "LOW_MEMORY"
        4 -> "CRASH"
        5 -> "CRASH_NATIVE"
        6 -> "ANR"
        7 -> "INITIALIZATION_FAILURE"
        8 -> "PERMISSION_CHANGE"
        9 -> "EXCESSIVE_RESOURCE_USAGE"
        10 -> "USER_REQUESTED"
        11 -> "USER_STOPPED"
        12 -> "DEPENDENCY_DIED"
        13 -> "OTHER"
        14 -> "FREEZER"
        15 -> "PACKAGE_STATE_CHANGE"
        16 -> "PACKAGE_UPDATED"
        else -> "REASON_$reason"
    }

    /** RunningAppProcessInfo.IMPORTANCE_* names. */
    fun importanceName(importance: Int): String = when (importance) {
        100 -> "foreground"
        125 -> "foreground service"
        150 -> "perceptible pre-26"
        200 -> "visible"
        230 -> "perceptible"
        300 -> "service"
        325 -> "top sleeping"
        350 -> "can't save state"
        400 -> "cached"
        1000 -> "gone"
        else -> "importance $importance"
    }
}
