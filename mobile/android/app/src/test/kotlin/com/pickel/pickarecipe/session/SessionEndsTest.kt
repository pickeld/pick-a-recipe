package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionSnapshot
import com.pickel.pickarecipe.auth.TokenPair
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Test

class SessionEndsTest {
    private val a = "https://a.example"
    private val b = "https://b.example"

    private fun signedIn(server: String, generation: Long, token: String = "t") =
        SessionSnapshot(server, Session(server, TokenPair(token, "r", "acct"), "p"), generation)

    private suspend fun ends(vararg states: SessionSnapshot): Int {
        var count = 0
        watchSessionEnds(flowOf(*states), ended = { count++ })
        return count
    }

    @Test
    fun processStartAndRestoreFireNothing() = runTest {
        assertEquals(0, ends(SessionSnapshot(null, null, 0)))
        assertEquals(0, ends(SessionSnapshot(null, null, 0), SessionSnapshot(a, null, 0), signedIn(a, 1)))
        // The first state seen may already be signed in: still a start.
        assertEquals(0, ends(signedIn(a, 1)))
    }

    @Test
    fun signOutFiresOnce() = runTest {
        assertEquals(1, ends(signedIn(a, 1), SessionSnapshot(a, null, 2), SessionSnapshot(a, null, 3)))
    }

    @Test
    fun generationBumpFires() = runTest {
        assertEquals(1, ends(signedIn(a, 1), signedIn(a, 2)))
    }

    @Test
    fun serverSwitchFiresEvenWhileTheOldSessionIsStillHeld() = runTest {
        val held = signedIn(a, 1)
        assertEquals(1, ends(held, held.copy(server = b)))
        // Switched back before anything else: the same session again is a start, not another end.
        assertEquals(1, ends(held, held.copy(server = b), held))
    }

    @Test
    fun unrelatedEmissionsFireNothing() = runTest {
        // A token rotation keeps the generation.
        assertEquals(0, ends(signedIn(a, 1, "t1"), signedIn(a, 1, "t2"), signedIn(a, 1, "t3")))
        // Signed-out states that move on without anyone signed in.
        assertEquals(0, ends(SessionSnapshot(a, null, 1), SessionSnapshot(b, null, 2)))
    }

    @Test
    fun signOutThenSignInThenSignOutFiresTwice() = runTest {
        assertEquals(2, ends(signedIn(a, 1), SessionSnapshot(a, null, 2), signedIn(a, 3), SessionSnapshot(a, null, 4)))
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun hookRunsEveryListenerOnceAndSurvivesAFailingOne() = runTest(UnconfinedTestDispatcher()) {
        val states = MutableStateFlow(SessionSnapshot(null, null, 0))
        val hook = SessionEnds()
        var calls = 0
        hook.add { throw IllegalStateException("boom") }
        hook.add { calls++ }
        val scope = this.backgroundScope
        hook.start(scope, states)
        hook.start(scope, states) // a second start adds no second collector
        states.value = signedIn(a, 1)
        assertEquals(0, calls)
        states.value = SessionSnapshot(a, null, 2)
        assertEquals(1, calls)
        states.value = signedIn(a, 3)
        states.value = signedIn(a, 3).copy(server = b)
        assertEquals(2, calls)
    }

    @Test
    fun startsFireAfterTheEndTheyReplace() = runTest {
        val calls = mutableListOf<String>()
        watchSessionEnds(
            flowOf(SessionSnapshot(a, null, 0), signedIn(a, 1), signedIn(a, 1, "t2"), signedIn(a, 2), SessionSnapshot(a, null, 3)),
            ended = { calls += "end" },
            started = { calls += "start" },
        )
        // The restore starts; a rotation does nothing; a sign-in over the held session ends, then starts.
        assertEquals(listOf("start", "end", "start", "end"), calls)
    }

    @OptIn(ExperimentalCoroutinesApi::class)
    @Test
    fun hookRunsStartListenersAfterEndListenersAndSurvivesAFailingOne() = runTest(UnconfinedTestDispatcher()) {
        val states = MutableStateFlow(SessionSnapshot(null, null, 0))
        val hook = SessionEnds()
        val calls = mutableListOf<String>()
        hook.addStart { throw IllegalStateException("boom") }
        hook.addStart { calls += "start" }
        hook.add { calls += "end" }
        hook.start(this.backgroundScope, states)
        states.value = signedIn(a, 1)
        states.value = signedIn(a, 1, "t2") // a rotation: nothing
        states.value = signedIn(a, 2)
        assertEquals(listOf("start", "end", "start"), calls)
    }
}
