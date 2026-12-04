package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PickerSlotTest {
    private val slot = PickerSlot<String, String>()
    private val first = mutableListOf<List<String>?>()
    private val second = mutableListOf<List<String>?>()

    @Test
    fun aSecondRequestWhileOneIsOpenGetsNullAtOnce() {
        assertTrue(slot.begin { first += it })
        slot.launching("launch-1")
        assertFalse(slot.begin { second += it })
        assertEquals(listOf<List<String>?>(null), second)
        assertTrue(first.isEmpty())
        // The open request still gets its own result.
        assertTrue(slot.finish("launch-1", listOf("content://a/1")))
        assertEquals(listOf<List<String>?>(listOf("content://a/1")), first)
    }

    @Test
    fun eachRequestCompletesExactlyOnce() {
        slot.begin { first += it }
        slot.launching("launch-1")
        assertTrue(slot.finish("launch-1", listOf("x")))
        assertFalse(slot.finish("launch-1", listOf("y")))
        slot.cancel()
        assertEquals(listOf<List<String>?>(listOf("x")), first)
        assertFalse(slot.isOpen)
    }

    @Test
    fun anEarlierLaunchsResultNeverFillsALaterRequest() {
        // Same picker kind both times: only the launch id tells them apart.
        slot.begin { first += it }
        slot.launching("launch-1")
        slot.cancel() // the owner was torn down
        slot.begin { second += it }
        slot.launching("launch-2")
        assertFalse(slot.finish("launch-1", listOf("content://a/old")))
        assertTrue(second.isEmpty())
        assertTrue(slot.finish("launch-2", listOf("content://a/new")))
        assertEquals(listOf<List<String>?>(listOf("content://a/new")), second)
        assertEquals(listOf<List<String>?>(null), first)
    }

    @Test
    fun aResultForADocumentThatChangedCompletesWithNull() {
        var current = true
        slot.begin({ current }) { first += it }
        slot.launching("launch-1")
        current = false
        assertFalse(slot.finish("launch-1", listOf("content://a/1")))
        assertEquals(listOf<List<String>?>(null), first)
        assertFalse(slot.isOpen)
        // An empty result completes with null too.
        slot.begin { second += it }
        slot.launching("launch-2")
        assertFalse(slot.finish("launch-2", emptyList()))
        assertEquals(listOf<List<String>?>(null), second)
    }

    @Test
    fun launchFailureAndTeardownCompleteWithNull() {
        slot.begin { first += it }
        slot.cancel()
        assertEquals(listOf<List<String>?>(null), first)
        // A result arriving after teardown belongs to no request.
        assertFalse(slot.finish("launch-1", listOf("content://a/1")))
        assertTrue(slot.begin { second += it })
        slot.launching("launch-2")
        slot.cancel()
        slot.cancel()
        assertEquals(listOf<List<String>?>(null), second)
        assertEquals(1, first.size)
    }

    @Test
    fun aResultBeforeAnyLaunchIsDropped() {
        slot.begin { first += it }
        assertFalse(slot.finish("launch-1", listOf("content://a/1")))
        assertTrue(slot.isOpen)
    }

    @Test
    fun aPickThatOutlivedItsProcessReachesNoPage() {
        // QA bug F: the new process's slot never launched the old id, and no request is open.
        assertFalse(PickerSlot<String, String>().finish("launch-of-the-dead-process", listOf("content://a/1")))
        assertFalse(slot.isOpen)
    }
}
