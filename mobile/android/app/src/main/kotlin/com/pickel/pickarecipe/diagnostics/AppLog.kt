package com.pickel.pickarecipe.diagnostics

import android.util.Log
import com.pickel.pickarecipe.server.Handshake
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.concurrent.Executors

/** The last [capacity] lines, oldest first, each redacted and cut to [maxLine] characters. */
class LogRing(private val capacity: Int = 200, private val maxLine: Int = 300) {
    private val lines = ArrayDeque<String>()

    @Synchronized
    fun add(line: String) {
        val clean = Redact.text(line.replace('\n', ' ').replace('\r', ' ')).take(maxLine)
        lines.addLast(clean)
        while (lines.size > capacity) lines.removeFirst()
    }

    /** Puts [older] lines, such as an earlier process's, before the ones already here. */
    @Synchronized
    fun prepend(older: List<String>) {
        val newer = lines.toList()
        lines.clear()
        older.forEach(::add)
        newer.forEach(lines::addLast)
        while (lines.size > capacity) lines.removeFirst()
    }

    @Synchronized
    fun snapshot(): List<String> = lines.toList()

    companion object {
        fun format(at: Instant, level: Char, tag: String, message: String, error: Throwable?): String {
            val cause = error?.let { " (${it.javaClass.simpleName}: ${it.message.orEmpty()})" }.orEmpty()
            return "$at $level/$tag: $message$cause"
        }
    }
}

/**
 * P3-3: the app's own recent warnings for "Share diagnostics". Each call also goes to logcat.
 * Lines live in memory and, once [init] has run, in a small file in the cache directory, so
 * the report can show what led up to a crash in an earlier process. Nothing leaves the
 * device unless the user shares a report.
 */
object AppLog {
    private val ring = LogRing()
    private val writer = Executors.newSingleThreadExecutor { Thread(it, "AppLog").apply { isDaemon = true } }

    @Volatile
    private var file: File? = null

    @Volatile
    var lastHandshake: HandshakeSummary? = null
        private set

    /** Reads the previous process's lines from [cacheDir] and keeps writing there. */
    fun init(cacheDir: File) {
        val target = File(cacheDir, "diagnostics/app.log")
        file = target
        writer.execute {
            val previous = try {
                if (target.exists()) target.readLines() else emptyList()
            } catch (e: IOException) {
                emptyList()
            }
            ring.prepend(previous)
            persist()
        }
    }

    fun i(tag: String, message: String) = record('I', tag, message, null).also { Log.i(tag, message) }

    fun w(tag: String, message: String, error: Throwable? = null) =
        record('W', tag, message, error).also { Log.w(tag, message, error) }

    fun e(tag: String, message: String, error: Throwable? = null) =
        record('E', tag, message, error).also { Log.e(tag, message, error) }

    fun handshake(handshake: Handshake) {
        val summary = HandshakeSummary(handshake.schema, handshake.bridgeApi.min, handshake.bridgeApi.max, handshake.webBuild)
        lastHandshake = summary
        record('I', "Handshake", summary.describe(), null)
    }

    fun recent(): List<String> = ring.snapshot()

    private fun record(level: Char, tag: String, message: String, error: Throwable?) {
        ring.add(LogRing.format(Instant.now(), level, tag, message, error))
        if (file != null) writer.execute(::persist)
    }

    private fun persist() {
        val target = file ?: return
        try {
            target.parentFile?.mkdirs()
            target.writeText(ring.snapshot().joinToString("\n", postfix = "\n"))
        } catch (e: IOException) {
            Log.w("AppLog", "could not write the log file", e)
        }
    }
}
