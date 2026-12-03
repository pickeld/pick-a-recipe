package com.pickel.pickarecipe.push

import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionSnapshot
import com.pickel.pickarecipe.auth.TokenPair
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NoticeGateTest {
    private var generation: Long? = 3
    private val gate = NoticeGate { generation }
    private val posted = mutableListOf<String>()

    @Test
    fun postsOnlyWhileTheSessionItWasOpenedForLasts() = runTest {
        assertTrue(gate.show(3) { posted += "a" })
        generation = 4 // another account signed in after the push was opened
        assertFalse(gate.show(3) { posted += "b" })
        generation = null // signed out
        assertFalse(gate.show(4) { posted += "c" })
        assertEquals(listOf("a"), posted)
    }

    @Test
    fun aSignOutWaitsForANoticeBeingPostedThenClearsIt() = runTest {
        var clearer: Job? = null
        gate.show(3) {
            // The session ends while this notice is going up: its clear waits for the lock.
            generation = 4
            clearer = launch { gate.ended { posted.clear() } }
            posted += "a"
        }
        clearer!!.join()
        assertEquals(emptyList<String>(), posted)
        assertFalse(gate.show(3) { posted += "late" })
    }

    @Test
    fun watchesSessionsEndingAndStarting() = runTest {
        fun state(generation: Long, signedIn: Boolean) =
            SessionSnapshot("https://recipes.test", Session("https://recipes.test", TokenPair("a", "r")).takeIf { signedIn }, generation)
        val states = MutableStateFlow(state(0, signedIn = false))
        val events = mutableListOf<String>()
        val watcher = launch { watchSessions(states, ended = { events += "ended" }, started = { events += "started" }) }
        runCurrent()
        states.value = state(1, signedIn = true) // loaded
        runCurrent()
        states.value = state(2, signedIn = false) // signed out
        runCurrent()
        states.value = state(3, signedIn = true) // another account
        runCurrent()
        states.value = state(5, signedIn = true) // switched again, the sign-out between missed
        runCurrent()
        watcher.cancel()
        assertEquals(listOf("started", "ended", "started", "ended", "started"), events)
    }
}
