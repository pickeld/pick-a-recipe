package com.pickel.pickarecipe.session

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.async
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runCurrent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

private const val A = "https://a.example.test/recipes"
private const val ACCOUNT = "SYNTHETIC-account-7f3a"

@OptIn(ExperimentalCoroutinesApi::class)
class WebProfilesTest {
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

    /** What this process has loaded; ProfileStore throws for those, as the real one does. */
    private val loaded = mutableSetOf<String>()
    private val deleted = mutableListOf<String>()

    /** One process: a new janitor is a cold start, with nothing loaded yet. */
    private fun janitor(keep: () -> String? = { null }) = ProfileJanitor(
        disk,
        scope,
        io = StandardTestDispatcher(scope.testScheduler),
        main = StandardTestDispatcher(scope.testScheduler),
        loaded = { it in loaded },
        delete = { name ->
            if (name in loaded) throw IllegalStateException("loaded")
            deleted += name
        },
        keep = keep,
    )

    private fun ProfileJanitor.profile(account: String?, server: String = A): String {
        val result = scope.async { profileFor(server, account) }
        scope.runCurrent()
        return result.getCompleted()
    }

    @Test
    fun anAccountKeepsItsProfileAcrossAnExpiryAndNamesHoldNoId() {
        val janitor = janitor()
        val name = janitor.profile(ACCOUNT)
        assertTrue(name, Regex("p_[0-9a-f]{32}").matches(name))
        assertEquals(name, janitor.profile(ACCOUNT))
        assertEquals(name, janitor().profile(ACCOUNT))
        assertNotEquals(name, janitor.profile(ACCOUNT, "https://b.example.test"))
        assertNotEquals(name, janitor.profile("SYNTHETIC-account-other"))
        assertNotEquals(janitor.profile(null), janitor.profile(null))
        assertFalse(disk.ledger.toString().contains(ACCOUNT))
    }

    @Test
    fun aRetiredProfileIsNeverHandedOutAgainEvenBeforeItIsStored() {
        val janitor = janitor()
        val old = janitor.profile(ACCOUNT)
        janitor.bind(old)
        loaded += old
        // Signed out and straight back in, before any write: a new profile, the old one queued.
        janitor.retire(old)
        val again = janitor.profile(ACCOUNT)
        assertNotEquals(old, again)
        janitor.bind(again)
        scope.runCurrent()
        assertEquals(setOf(old), disk.ledger.doomed)
        assertEquals(emptyList<String>(), deleted)
        // A later process deletes it before it loads anything; the account stays on its new profile.
        loaded.clear()
        val next = janitor(keep = { again })
        next.sweep()
        scope.runCurrent()
        assertEquals(listOf(old), deleted)
        assertEquals(again, next.profile(ACCOUNT))
        assertEquals(emptySet<String>(), disk.ledger.doomed)
    }

    @Test
    fun anotherAccountsBindRetiresThePreviousProfileButTheSameAccountKeepsIt() {
        val janitor = janitor()
        val pa = janitor.profile("SYNTHETIC-a")
        janitor.bind(pa)
        janitor.bind(pa)
        scope.runCurrent()
        assertEquals(emptyList<String>(), deleted)
        val pb = janitor.profile("SYNTHETIC-b")
        janitor.bind(pb)
        scope.runCurrent()
        assertEquals(listOf(pa), deleted)
        assertEquals(pb, disk.ledger.last)
        assertNotEquals(pa, janitor.profile("SYNTHETIC-a"))
    }

    @Test
    fun bSigningInDuringAsCooldownGetsBsOwnProfile() {
        val janitor = janitor()
        val pa = janitor.profile("SYNTHETIC-a")
        janitor.bind(pa)
        loaded += pa
        // A's session expires and its re-handoff is inside the 30 s cooldown: the web /login is
        // refused (WebSessionHandoffTest), so the next sign-in is native. B signs in there.
        val pb = janitor.profile("SYNTHETIC-b")
        assertNotEquals(pa, pb)
        janitor.bind(pb)
        scope.runCurrent()
        assertEquals(pb, disk.ledger.last)
        // A's profile is still loaded in this process, so it waits for a cold start, and is
        // never handed to B or back to A.
        assertEquals(emptyList<String>(), deleted)
        assertTrue(pa in disk.ledger.doomed)
        assertEquals(pb, janitor.profile("SYNTHETIC-b"))
        assertNotEquals(pa, janitor.profile("SYNTHETIC-a"))
        loaded.clear()
        janitor(keep = { pb }).sweep()
        scope.runCurrent()
        assertEquals(listOf(pa), deleted)
    }

    @Test
    fun neverDeletesTheCurrentLastOrKeptProfileOrOneNotOurs() {
        val pa = "p_" + "a".repeat(32)
        val pb = "p_" + "b".repeat(32)
        val pc = "p_" + "c".repeat(32)
        disk.ledger = ProfileLedger(pa, setOf(pa, pb, pc, "Default", "other"))
        val janitor = janitor(keep = { pc })
        janitor.current = pb
        janitor.sweep()
        scope.runCurrent()
        assertEquals(emptyList<String>(), deleted)
        assertEquals(setOf(pa, pb, pc), disk.ledger.doomed)
    }

    @Test
    fun aLedgerWriteThatFailedIsRetriedAndReportedToADurableCaller() {
        val janitor = janitor()
        val pa = janitor.profile(ACCOUNT)
        loaded += pa
        disk.fail = true
        janitor.retire(pa)
        val stored = scope.async { janitor.stored() }
        scope.runCurrent()
        assertFalse(stored.getCompleted())
        assertEquals(emptySet<String>(), disk.ledger.doomed)
        // A sign-in that can't store its profile fails instead of using one the ledger doesn't know.
        val failed = scope.async { runCatching { janitor.profileFor(A, "SYNTHETIC-other") } }
        scope.runCurrent()
        assertTrue(failed.getCompleted().isFailure)
        disk.fail = false
        janitor.sweep()
        scope.runCurrent()
        assertEquals(setOf(pa), disk.ledger.doomed)
        assertFalse(pa in disk.ledger.accounts.values)
    }
}
