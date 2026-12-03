package com.pickel.pickarecipe.diagnostics

import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DiagnosticsReportTest {
    private val input = DiagnosticsInput(
        generatedAt = Instant.parse("2026-12-03T10:00:00Z"),
        versionName = "26.12.03",
        versionCode = 2612030,
        buildType = "release",
        androidRelease = "14",
        sdkInt = 34,
        device = "Google Pixel 8",
        webViewPackage = "com.google.android.webview",
        webViewVersion = "131.0.6778.39",
        locale = "he-IL",
        appLanguage = "he",
        bridgeLevel = 2,
        minBridgeLevel = 1,
        server = "https://recipes.example/home?token=abc",
        handshake = HandshakeSummary(1, 1, 2, "3f9a1c0e7b2d4a68"),
        exits = listOf(
            ExitRecord(4, 1_000, 100, 0, "crash in WebView, see https://r.example/x?code=secret1"),
            ExitRecord(10, 3_000, 400, 0, null),
        ),
        logLines = listOf("W/WebPage: renderer gone", "W/Downloads: bad download URL https://r.example/f?sig=secret2"),
    )

    private val report = DiagnosticsReport.build(input)

    @Test
    fun carriesTheBuildDeviceAndServer() {
        listOf(
            "App: 26.12.03 (2612030), release",
            "Android: 14 (SDK 34)",
            "Device: Google Pixel 8",
            "WebView: com.google.android.webview 131.0.6778.39",
            "Locale: he-IL, app language: he",
            "Bridge: 2 (lowest spoken 1)",
            "Server: https://recipes.example:443\n",
            "Last handshake: schema 1, bridge 1..2, web_build 3f9a1c0e7b2d4a68",
        ).forEach { assertTrue("missing '$it' in:\n$report", report.contains(it)) }
    }

    @Test
    fun listsExitsNewestFirstAndRedacted() {
        val crash = report.indexOf("CRASH, foreground")
        val user = report.indexOf("USER_REQUESTED, cached")
        assertTrue(report, user in 0 until crash)
        assertEquals(
            "1970-01-01T00:00:01Z CRASH, foreground, status 0, crash in WebView, see https://r.example/x?[redacted]",
            DiagnosticsReport.exitLine(input.exits!![0]),
        )
    }

    @Test
    fun keepsAtMostFiveExits() {
        val many = input.copy(exits = (1..8).map { ExitRecord(1, it * 1_000L, 100, 0, "n$it") })
        val text = DiagnosticsReport.build(many)
        assertEquals(5, Regex("EXIT_SELF").findAll(text).count())
        assertTrue(text.contains("n8") && !text.contains("n3"))
    }

    @Test
    fun saysWhenExitHistoryIsUnavailable() {
        assertTrue(DiagnosticsReport.build(input.copy(exits = null)).contains("not available below Android 11"))
        assertTrue(DiagnosticsReport.build(input.copy(exits = emptyList())).contains("none recorded"))
    }

    @Test
    fun leaksNoSecret() {
        listOf("token=abc", "/home", "secret1", "secret2").forEach { assertFalse("'$it' in:\n$report", report.contains(it)) }
    }

    @Test
    fun handlesMissingParts() {
        val bare = DiagnosticsReport.build(input.copy(webViewPackage = null, server = null, handshake = null, logLines = emptyList()))
        listOf("WebView: none", "Server: none", "Last handshake: none this run", "Recent app log (0 lines):\n  none")
            .forEach { assertTrue("missing '$it' in:\n$bare", bare.contains(it)) }
    }

    @Test
    fun namesReasonsAndImportance() {
        assertEquals("ANR", DiagnosticsReport.reasonName(6))
        assertEquals("REASON_99", DiagnosticsReport.reasonName(99))
        assertEquals("visible", DiagnosticsReport.importanceName(200))
        assertEquals("importance 7", DiagnosticsReport.importanceName(7))
    }
}
