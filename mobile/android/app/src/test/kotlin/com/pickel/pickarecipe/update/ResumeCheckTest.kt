package com.pickel.pickarecipe.update

import com.pickel.pickarecipe.launch.BlockReason
import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import com.pickel.pickarecipe.server.Handshake
import com.pickel.pickarecipe.server.HandshakeResponse
import com.pickel.pickarecipe.server.ParsedHandshake
import com.pickel.pickarecipe.server.fixture
import com.pickel.pickarecipe.server.minBuild
import com.pickel.pickarecipe.server.parseHandshake
import com.pickel.pickarecipe.server.range
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ResumeCheckTest {
    private val server = "https://recipes.example"
    private val minute = ResumeCheck.MIN_INTERVAL_MS

    private fun body(vararg changes: Pair<String, JsonElement?>) = HandshakeResponse.Body(fixture(*changes))

    private fun build(id: String) = "web_build" to JsonPrimitive(id)

    private fun handshake(vararg changes: Pair<String, JsonElement?>): Handshake =
        (parseHandshake(fixture(*changes)) as ParsedHandshake.Valid).handshake

    private fun started(debug: Boolean = false, versionCode: Int = 5) =
        ResumeCheck(versionCode, debug, appLevel = 2).also { it.started(server, handshake(build("a")), now = 0) }

    @Test
    fun checksOnlyAfterTheBackgroundAndAtMostOncePerMinute() {
        val check = started()
        assertFalse("startup counts as a check", check.due(server, backgrounded = true, now = minute - 1))
        assertFalse("never without a background", check.due(server, backgrounded = false, now = minute))
        assertTrue(check.due(server, backgrounded = true, now = minute))
        assertFalse(check.due(server, backgrounded = true, now = 2 * minute - 1))
        assertTrue(check.due(server, backgrounded = true, now = 2 * minute))
    }

    @Test
    fun aShellWithoutAStartupCheckChecksAtOnceAndAdoptsTheFirstBuild() {
        val check = ResumeCheck(5, debug = false, appLevel = 2)
        assertTrue(check.due(server, backgrounded = true, now = 0))
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("a"))))
        assertEquals(ResumeOutcome.Show(Offer.Reload), check.apply(server, body(build("b"))))
    }

    @Test
    fun anotherServerStartsOver() {
        val check = started()
        assertTrue(check.due("https://other.example", backgrounded = true, now = 1))
        assertEquals("a reply for the old server is dropped", ResumeOutcome.Quiet, check.apply(server, body(build("b"))))
    }

    @Test
    fun failedOrUnreadableChecksAreSilent() {
        val check = started()
        listOf(
            HandshakeResponse.Failed(tls = false),
            HandshakeResponse.Failed(tls = true),
            HandshakeResponse.NotFound,
            HandshakeResponse.TooLarge,
            HandshakeResponse.Body("<html>"),
            HandshakeResponse.Body("{}"),
        ).forEach { assertEquals(it.toString(), ResumeOutcome.Quiet, check.apply(server, it)) }
        assertNull(check.current)
    }

    @Test
    fun blocksAsStartupDoes() {
        val check = started()
        val rows = listOf(
            body("schema" to JsonPrimitive(2)) to BlockReason.UpdateApp,
            body("min_app_build" to minBuild(6)) to BlockReason.UpdateApp,
            body("bridge_api" to range(0, 0)) to BlockReason.UpdateServer,
            body("bridge_api" to range(APP_BRIDGE_LEVEL + 1, APP_BRIDGE_LEVEL + 2)) to BlockReason.UpdateApp,
        )
        rows.forEach { (response, reason) -> assertEquals(ResumeOutcome.Block(reason), check.apply(server, response)) }
    }

    @Test
    fun aDebugBuildBelowTheMinimumCarriesOn() {
        val check = started(debug = true)
        assertEquals(ResumeOutcome.SkippedMinBuild, check.apply(server, body(build("a"), "min_app_build" to minBuild(6))))
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("a"), "min_app_build" to minBuild(5))))
    }

    @Test
    fun aNewWebBuildOffersReloadOnce() {
        val check = started()
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("a"))))
        assertEquals(ResumeOutcome.Show(Offer.Reload), check.apply(server, body(build("b"))))
        assertEquals("still pending: nothing new to show", ResumeOutcome.Quiet, check.apply(server, body(build("b"))))
        assertEquals(Offer.Reload, check.current)
        assertNull(check.done(Offer.Reload))
        assertEquals("reloaded: b is the pages' build", ResumeOutcome.Quiet, check.apply(server, body(build("b"))))
        assertEquals(ResumeOutcome.Show(Offer.Reload), check.apply(server, body(build("c"))))
    }

    @Test
    fun aRollbackToThePagesBuildWithdrawsTheOffer() {
        val check = started()
        assertEquals(ResumeOutcome.Show(Offer.Reload), check.apply(server, body(build("b"))))
        assertEquals("the shown banner must hide", ResumeOutcome.Hide, check.apply(server, body(build("a"))))
        assertNull(check.current)
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("a"))))
    }

    @Test
    fun aNewerBridgeLevelOffersTheAppUpdateOncePerLevel() {
        val check = started()
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("a"), "bridge_api" to range(1, 2))))
        assertEquals(ResumeOutcome.Show(Offer.AppUpdate), check.apply(server, body(build("a"), "bridge_api" to range(1, 3))))
        assertNull(check.done(Offer.AppUpdate))
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("a"), "bridge_api" to range(1, 3))))
        assertEquals(ResumeOutcome.Show(Offer.AppUpdate), check.apply(server, body(build("a"), "bridge_api" to range(1, 4))))
    }

    @Test
    fun reloadShowsBeforeTheAppUpdate() {
        val check = started()
        assertEquals(ResumeOutcome.Show(Offer.Reload), check.apply(server, body(build("b"), "bridge_api" to range(1, 3))))
        assertEquals(Offer.AppUpdate, check.done(Offer.Reload))
        assertNull(check.done(Offer.AppUpdate))
    }

    @Test
    fun aWithdrawnReloadUncoversTheAppUpdate() {
        val check = started()
        check.apply(server, body(build("b"), "bridge_api" to range(1, 3)))
        assertEquals(ResumeOutcome.Show(Offer.AppUpdate), check.apply(server, body(build("a"), "bridge_api" to range(1, 3))))
    }

    @Test
    fun aFreshStartClearsWhatWasOffered() {
        val check = started()
        check.apply(server, body(build("b"), "bridge_api" to range(1, 3)))
        check.started(server, handshake(build("b")), now = 10)
        assertNull(check.current)
        assertFalse(check.due(server, backgrounded = true, now = 10 + minute - 1))
    }

    @Test
    fun aSignInOverTheShellKeepsThePagesBuild() {
        val check = started()
        assertEquals(ResumeOutcome.Show(Offer.Reload), check.apply(server, body(build("b"))))
        check.started(server, handshake(build("b")), now = 10, keepPages = true)
        assertEquals("the open pages still run a", Offer.Reload, check.current)
        assertFalse("the sign-in's check counts", check.due(server, backgrounded = true, now = 10 + minute - 1))
        assertNull(check.done(Offer.Reload))
        assertEquals(ResumeOutcome.Quiet, check.apply(server, body(build("b"))))
    }

    @Test
    fun aSignInOverTheShellOffersANewBuild() {
        val check = started()
        check.started(server, handshake(build("b")), now = 10, keepPages = true)
        assertEquals(Offer.Reload, check.current)
    }

    @Test
    fun aSignInOnAnotherServerStartsOver() {
        val check = started()
        check.apply(server, body(build("b")))
        check.started("https://other.example", handshake(build("c")), now = 10, keepPages = true)
        assertNull(check.current)
    }

    @Test
    fun updatesFromPlayOpenTheListingAndOtherwiseTheReleasePage() {
        val id = "com.pickel.pickarecipe"
        assertEquals(
            listOf("market://details?id=$id", "https://play.google.com/store/apps/details?id=$id"),
            UpdateSource.links("com.android.vending", id),
        )
        listOf(null, "", "com.google.android.packageinstaller", "org.fdroid.fdroid").forEach {
            assertEquals(listOf("https://github.com/pickeld/pick-a-recipe/releases/latest"), UpdateSource.links(it, id))
        }
    }
}
