package com.pickel.pickarecipe.web

/**
 * QA bug E: what one document of a WebPage opened natively. When the document
 * goes (a renderer crash, a new load, the page's end), every native dialog or
 * sheet it opened closes, and a reply it was still owed is dropped instead of
 * reaching the document that replaced it.
 */
class DocumentScope {
    /** Counts documents; P1-4e's file picker results check it too. */
    var generation = 0L
        private set

    private val closers = LinkedHashMap<Long, () -> Unit>()
    private var nextKey = 0L

    /** The document is gone: each closer runs once, and the next document starts with none. */
    fun reset() {
        generation++
        val closing = closers.values.toList()
        closers.clear()
        // One failing close (a window already gone) leaves the others to close.
        closing.forEach { runCatching(it) }
    }

    /** Runs [close] when this document goes; the returned function forgets it, once the dialog closed by itself. */
    fun onGone(close: () -> Unit): () -> Unit {
        val key = nextKey++
        closers[key] = close
        return { closers.remove(key) }
    }

    /** [send], bound to the current document: once it is gone, calls do nothing. */
    fun <T> guard(send: (T) -> Unit): (T) -> Unit {
        val document = generation
        return { if (document == generation) send(it) }
    }
}
