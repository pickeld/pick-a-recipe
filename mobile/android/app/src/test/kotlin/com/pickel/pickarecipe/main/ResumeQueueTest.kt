package com.pickel.pickarecipe.main

import org.junit.Assert.assertEquals
import org.junit.Test

class ResumeQueueTest {
    private var saved = false
    private val queue = ResumeQueue { saved }
    private val done = mutableListOf<String>()

    @Test
    fun `runs at once while fragments can commit`() {
        queue.run("pop") { done += "pop" }
        assertEquals(listOf("pop"), done)
    }

    @Test
    fun `holds work until resumed while the state is saved`() {
        saved = true
        queue.run("pop") { done += "pop" }
        queue.run("open") { done += "open" }
        queue.resumed()
        assertEquals(emptyList<String>(), done)
        saved = false
        queue.resumed()
        assertEquals(listOf("pop", "open"), done)
        queue.resumed()
        assertEquals(listOf("pop", "open"), done)
    }

    @Test
    fun `a later ask under the same key replaces the earlier one`() {
        saved = true
        queue.run("pop") { done += "first" }
        queue.run("open") { done += "open" }
        queue.run("pop") { done += "second" }
        saved = false
        queue.resumed()
        assertEquals(listOf("open", "second"), done)
    }
}
