package com.pickel.pickarecipe.timers

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/** P2-7: the `timersChanged` payload and `timers.list` reply, `{revision, timers}`; native-only fields stay out. */
object TimerWire {
    fun snapshot(state: TimerState): JsonObject = buildJsonObject {
        put("revision", state.revision)
        put("timers", buildJsonArray {
            for (t in state.timers) {
                add(buildJsonObject {
                    put("id", t.id)
                    put("label", t.label)
                    put("recipe", t.recipe)
                    put("endsAt", t.endsAt)
                    put("duration", t.duration)
                    t.pausedLeft?.let { put("pausedLeft", it) }
                    put("done", t.done)
                })
            }
        })
    }
}
