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

/** What [TimerStore.update] did. */
sealed interface TimerUpdate {
    data object Unchanged : TimerUpdate

    data class Changed(val before: TimerState, val after: TimerState) : TimerUpdate

    /** The new list could not be saved, so it was not applied: [attempted] is what it would have been. */
    data class Failed(val attempted: TimerState, val error: IOException) : TimerUpdate
}

/**
 * The one list of timers, on the main thread. [update] applies and announces a change only
 * once it is saved, so the list in memory, every `timersChanged` and every alarm describe a
 * list a new process would also read.
 */
class TimerStore(private val file: TimerFile, now: () -> Long = System::currentTimeMillis) {
    /**
     * A timer stored by an older build gets its run length here ([TimerState.withLegacyLengths]),
     * saved at once so a later process keeps the same length instead of guessing a shorter one.
     */
    var state: TimerState = file.read().let { read ->
        read.withLegacyLengths(now()).also { seeded ->
            if (seeded != read) {
                try {
                    file.write(seeded)
                } catch (e: IOException) {
                    // Kept in memory; the next saved change writes it.
                }
            }
        }
    }
        private set
    private val listeners = LinkedHashSet<(TimerState) -> Unit>()

    fun update(change: (TimerState) -> TimerState): TimerUpdate {
        val old = state
        val next = change(old)
        if (next == old) return TimerUpdate.Unchanged
        try {
            file.write(next)
        } catch (e: IOException) {
            return TimerUpdate.Failed(next, e)
        }
        state = next
        listeners.toList().forEach { it(next) }
        return TimerUpdate.Changed(old, next)
    }

    fun listen(listener: (TimerState) -> Unit) {
        listeners += listener
    }

    fun unlisten(listener: (TimerState) -> Unit) {
        listeners -= listener
    }
}
