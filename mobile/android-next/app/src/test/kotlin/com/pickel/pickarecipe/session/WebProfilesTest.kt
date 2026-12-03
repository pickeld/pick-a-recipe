package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.TokenPair
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val A = "https://a.example.test/recipes"
private const val ACCOUNT = "SYNTHETIC-account-7f3a"

@OptIn(ExperimentalCoroutinesApi::class)
class WebProfilesTest {
    @Test
    fun anAccountsProfileIsStableHashedAndPerServer() {
        val name = profileName(A, ACCOUNT)
        assertEquals(name, profileName(A, ACCOUNT))
        assertTrue(name, Regex("p_[0-9a-f]{32}").matches(name))
        assertFalse(name.contains(ACCOUNT) || name.contains("7f3a"))
        assertNotEquals(name, profileName("https://b.example.test", ACCOUNT))
        assertNotEquals(name, profileName(A, "SYNTHETIC-account-other"))
        // A re-sign-in of the same account, with new tokens, keeps its profile.
        assertEquals(name, profileOf(Session(A, TokenPair("SYNTHETIC-a2", "SYNTHETIC-r2", ACCOUNT))))
    }

    @Test
    fun aSessionWithoutAnAccountIdUsesItsOwnRandomProfile() {
        val first = randomProfileId()
        assertTrue(first, Regex("[0-9a-f]{32}").matches(first))
        assertNotEquals(first, randomProfileId())
        assertEquals("p_$first", profileOf(Session(A, TokenPair("SYNTHETIC-a", "SYNTHETIC-r"), first)))
        assertNull(profileOf(Session(A, TokenPair("SYNTHETIC-a", "SYNTHETIC-r"))))
    }

    /** The ledger as SharedPreferences would keep it across processes. */
    private class Disk : ProfileLedgerStore {
        var ledger = ProfileLedger()
        var writes = 0
        var fail = false

        override fun read() = ledger

        override fun write(ledger: ProfileLedger) {
            if (fail) throw java.io.IOException("not stored")
            writes++
            this.ledger = ledger
        }
    }

    private val scope = TestScope(StandardTestDispatcher())
    private val disk = Disk()
    private val live = mutableSetOf<String>()
    private val deleted = mutableListOf<String>()

    /** One process: what WebViews say is in use, ProfileStore throws for, as the real one does. */
    private fun janitor(keep: () -> String? = { null }) = ProfileJanitor(
        disk,
        scope,
        io = StandardTestDispatcher(scope.testScheduler),
        main = StandardTestDispatcher(scope.testScheduler),
        inUse = { false },
        delete = { name ->
            if (name in live) throw IllegalStateException("in use")
            deleted += name
        },
        keep = keep,
    )

    private val pa = profileName(A, "SYNTHETIC-a")
    private val pb = profileName(A, "SYNTHETIC-b")

    @Test
    fun aSignedOutProfileIsDeletedOnceNoWebViewUsesItAndTheRetryOutlivesTheProcess() {
        val first = janitor()
        first.bind(pa)
        live += pa
        first.retire(pa)
        scope.runCurrent()
        assertEquals(emptyList<String>(), deleted)
        assertEquals(setOf(pa), disk.ledger.doomed)
        assertNull(disk.ledger.last)

        // The process died with the WebView still up; the next one deletes it at start.
        live.clear()
        janitor().sweep()
        scope.runCurrent()
        assertEquals(listOf(pa), deleted)
        assertEquals(emptySet<String>(), disk.ledger.doomed)
    }

    @Test
    fun anotherAccountOrServerDeletesThePreviousProfileButTheSameAccountKeepsIt() {
        val janitor = janitor()
        janitor.bind(pa)
        scope.runCurrent()
        // An expiry and a re-sign-in as the same account: nothing is deleted.
        janitor.bind(pa)
        scope.runCurrent()
        assertEquals(emptyList<String>(), deleted)
        janitor.bind(pb)
        scope.runCurrent()
        assertEquals(listOf(pa), deleted)
        assertEquals(ProfileLedger(pb, emptySet()), disk.ledger)
    }

    @Test
    fun neverDeletesTheCurrentOrLastProfileOrOneNotOurs() {
        disk.ledger = ProfileLedger(pa, setOf(pa, pb, "Default", "other"))
        val janitor = janitor()
        janitor.current = pb
        janitor.sweep()
        scope.runCurrent()
        assertEquals(emptyList<String>(), deleted)
        assertEquals(setOf(pa, pb), disk.ledger.doomed)
        // Signed back in as B before its deletion ran: B is no longer doomed.
        janitor.bind(pb)
        scope.runCurrent()
        assertEquals(listOf(pa), deleted)
        assertEquals(ProfileLedger(pb, emptySet()), disk.ledger)
    }

    @Test
    fun aLedgerWriteThatFailedIsRetriedAndTheStoredSessionsProfileIsNeverDeleted() {
        val first = janitor()
        first.bind(pa)
        live += pa
        first.retire(pa)
        scope.runCurrent()
        disk.fail = true
        first.bind(pa)
        scope.runCurrent()
        assertEquals(ProfileLedger(null, setOf(pa)), disk.ledger)
        disk.fail = false
        first.sweep()
        scope.runCurrent()
        assertEquals(ProfileLedger(pa, emptySet()), disk.ledger)

        // A stale ledger from a process that died first: the session about to be restored keeps its profile.
        live.clear()
        disk.ledger = ProfileLedger(null, setOf(pa, pb))
        janitor(keep = { pa }).sweep()
        scope.runCurrent()
        assertEquals(listOf(pb), deleted)
        assertEquals(setOf(pa), disk.ledger.doomed)
    }

    @Test
    fun aRetireQueuedBeforeABindLeavesThatBindsProfileCurrent() {
        val janitor = janitor()
        live += pa
        janitor.bind(pa)
        janitor.retire(pa)
        janitor.bind(pa)
        scope.runCurrent()
        assertEquals(pa, janitor.current)
        assertEquals(emptyList<String>(), deleted)
    }

    @Test
    fun theCensusReportsTheLastWebViewOfAProfile() {
        val empty = mutableListOf<String>()
        val census = WebViewCensus { empty += it }
        census.born(pa)
        census.born(pa)
        census.died(pa)
        assertTrue(census.inUse(pa))
        census.died(pa)
        census.died(pb)
        assertFalse(census.inUse(pa))
        assertEquals(listOf(pa), empty)
    }
}
