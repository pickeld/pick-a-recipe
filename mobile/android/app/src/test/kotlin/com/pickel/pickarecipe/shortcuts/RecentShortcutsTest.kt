package com.pickel.pickarecipe.shortcuts

import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionSnapshot
import com.pickel.pickarecipe.auth.TokenPair
import com.pickel.pickarecipe.session.watchSessionEnds
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RecentShortcutsTest {
    private val server = "https://recipes.test"
    private val soup = RecentRecipe("12", "Lentil soup")

    private class Sink(var max: Int = 15) : ShortcutSink {
        val events = mutableListOf<String>()

        override fun maxPerActivity() = max

        override fun publish(shortcuts: List<RecipeShortcut>, owner: ShortcutOwner) {
            events += "publish:" + shortcuts.joinToString(",") { it.path }
        }

        override fun clear() {
            events += "clear"
        }
    }

    private var owner: ShortcutOwner? = ShortcutOwner(server, "acct", 1)
    private var now = 0L
    private val sink = Sink()
    private val asked = mutableListOf<Int>()
    private var answer: suspend () -> List<RecentRecipe>? = { listOf(soup) }

    private fun TestScope.shortcuts() = RecentShortcuts(
        { _, max -> asked += max; answer() },
        sink,
        backgroundScope,
        owner = { owner },
        clock = { now },
    )

    @Test
    fun pullsOnStartAtMostEveryFifteenMinutesPerSession() = runTest {
        val shortcuts = shortcuts()
        shortcuts.foregrounded()?.join()
        assertNull(shortcuts.foregrounded()) // too soon
        now += RecentShortcuts.REFRESH_MILLIS
        shortcuts.foregrounded()?.join()
        owner = owner!!.copy(generation = 2) // another sign-in pulls at once
        shortcuts.foregrounded()?.join()
        assertEquals(List(3) { "publish:/library/12" }, sink.events)
        assertEquals(listOf(3, 3, 3), asked)
    }

    @Test
    fun signedOutOrNoAnswerPublishesNothing() = runTest {
        val shortcuts = shortcuts()
        answer = { null }
        shortcuts.foregrounded()?.join()
        owner = null
        assertNull(shortcuts.foregrounded())
        assertEquals(emptyList<String>(), sink.events)
    }

    @Test
    fun aPullWithNoAnswerDoesNotHoldOffTheNextStart() = runTest {
        val shortcuts = shortcuts()
        answer = { null } // offline at the first start
        shortcuts.foregrounded()!!.join()
        answer = { listOf(soup) }
        now += 1000
        shortcuts.foregrounded()!!.join() // back online: pulls at once
        assertNull(shortcuts.foregrounded())
        assertEquals(listOf("publish:/library/12"), sink.events)
        assertEquals(listOf(3, 3), asked)
    }

    @Test
    fun noRoomLeftPublishesAnEmptyListWithoutAsking() = runTest {
        sink.max = 5
        shortcuts().foregrounded()?.join()
        assertEquals(listOf("publish:"), sink.events)
        assertEquals(emptyList<Int>(), asked)
    }

    @Test
    fun aFetchThatEndsAfterTheSessionDidPublishesNothing() = runTest {
        val shortcuts = shortcuts()
        val reply = CompletableDeferred<List<RecentRecipe>?>()
        answer = { reply.await() }
        val pull = shortcuts.foregrounded()!!
        runCurrent()
        owner = null // signed out while the cook log loads
        shortcuts.ended().join()
        reply.complete(listOf(soup))
        pull.join()
        assertEquals(listOf("clear"), sink.events)
    }

    @Test
    fun clearsOnSessionEndAndPullsAgainForTheNextOne() = runTest {
        val shortcuts = shortcuts()
        fun state(generation: Long, signedIn: Boolean, at: String = server) =
            SessionSnapshot(at, Session(at, TokenPair("a", "r")).takeIf { signedIn }, generation)
        val states = MutableStateFlow(SessionSnapshot(null, null, 0))
        backgroundScope.launch { watchSessionEnds(states, ended = { shortcuts.ended() }) }
        runCurrent()
        states.value = state(0, signedIn = false)
        runCurrent()
        states.value = state(1, signedIn = true) // the stored session loads
        runCurrent()
        shortcuts.foregrounded()?.join()
        states.value = state(2, signedIn = false) // signed out
        runCurrent()
        owner = owner!!.copy(generation = 3)
        states.value = state(3, signedIn = true)
        runCurrent()
        shortcuts.foregrounded()?.join() // pulls despite the 15 minutes: a new session
        states.value = state(3, signedIn = true, at = "https://other.test") // server switch
        runCurrent()
        // The stored session loading ends nothing, nor does a sign-in after the sign-out already did.
        assertEquals(listOf("publish:/library/12", "clear", "publish:/library/12", "clear"), sink.events)
    }
}
