package com.pickel.pickarecipe.timers

import java.io.File
import java.io.IOException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json

/**
 * P2-7: the timers on disk, so they survive process death. Written whole to a temporary file
 * and moved over the old one, so a crash mid-write leaves the previous list.
 */
class TimerFile(private val file: File) {
    fun read(): TimerState = try {
        if (file.isFile) JSON.decodeFromString(TimerState.serializer(), file.readText()) else TimerState()
    } catch (e: IOException) {
        TimerState()
    } catch (e: SerializationException) {
        TimerState()
    } catch (e: IllegalArgumentException) {
        TimerState()
    }

    fun write(state: TimerState) {
        file.parentFile?.mkdirs()
        val temp = File(file.path + ".tmp")
        temp.writeText(JSON.encodeToString(TimerState.serializer(), state))
        Files.move(temp.toPath(), file.toPath(), StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE)
    }

    private companion object {
        val JSON = Json { ignoreUnknownKeys = true }
    }
}

/**
 * The one list of timers, on the main thread. [update] saves before it tells the listeners,
 * so every `timersChanged` describes a list a new process would also read.
 */
class TimerStore(private val file: TimerFile) {
    var state: TimerState = file.read()
        private set
    private val listeners = LinkedHashSet<(TimerState) -> Unit>()

    /** The state before and after [change], or null when it changed nothing. */
    fun update(change: (TimerState) -> TimerState): Pair<TimerState, TimerState>? {
        val old = state
        val next = change(old)
        if (next == old) return null
        try {
            file.write(next)
        } catch (e: IOException) {
            // Still applied: the alarm and the pages follow it; only a process death forgets it.
        }
        state = next
        listeners.toList().forEach { it(next) }
        return old to next
    }

    fun listen(listener: (TimerState) -> Unit) {
        listeners += listener
    }

    fun unlisten(listener: (TimerState) -> Unit) {
        listeners -= listener
    }
}
