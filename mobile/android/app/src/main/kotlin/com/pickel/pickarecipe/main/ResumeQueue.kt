package com.pickel.pickarecipe.main

/**
 * Fragment work asked for while the activity's state is saved, when a commit would throw:
 * done once it resumes instead of dropped (PAR-069 `pop`, PAR-070 the held cold-start tap).
 * One entry per [key]: a later ask replaces an earlier one, so a page that proposes twice
 * while the app is in the background gets one navigation.
 */
class ResumeQueue(private val stateSaved: () -> Boolean) {
    private val pending = LinkedHashMap<String, () -> Unit>()

    /** [action] now if fragments can commit, otherwise on [resumed]. */
    fun run(key: String, action: () -> Unit) {
        if (!stateSaved()) return action()
        pending.remove(key)
        pending[key] = action
    }

    /** From `onPostResume`: everything held, in the order asked. */
    fun resumed() {
        if (stateSaved()) return
        val due = pending.values.toList()
        pending.clear()
        due.forEach { it() }
    }
}
