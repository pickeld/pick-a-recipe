package com.pickel.pickarecipe.update

import com.pickel.pickarecipe.launch.BlockReason
import com.pickel.pickarecipe.launch.GateVerdict
import com.pickel.pickarecipe.launch.StartupGate
import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import com.pickel.pickarecipe.server.Handshake
import com.pickel.pickarecipe.server.HandshakeResponse
import com.pickel.pickarecipe.server.ParsedHandshake
import com.pickel.pickarecipe.server.parseHandshake

/** A soft offer in the update banner, in the order they show. */
enum class Offer {
    /** The server serves a newer web build than the open pages: reload them. */
    Reload,

    /** The server speaks a newer bridge level than this build: update the app. */
    AppUpdate,
}

/** What a resume check asks the shell to do. */
sealed interface ResumeOutcome {
    /** Nothing new: unchanged, already offered, or a check that failed or could not be read. */
    data object Quiet : ResumeOutcome

    /** The banner should show [offer] (the first pending one). */
    data class Show(val offer: Offer) : ResumeOutcome

    /** The offer the banner showed was withdrawn and none is left: hide the banner. */
    data object Hide : ResumeOutcome

    /** The startup gate refuses this server now: show the screen startup shows for [reason]. */
    data class Block(val reason: BlockReason) : ResumeOutcome

    /** A debug build ignored `min_app_build.android`, as startup does; log it and carry on. */
    data object SkippedMinBuild : ResumeOutcome
}

/**
 * P3-2: the handshake again when the app comes back to the foreground. Main thread only.
 *
 * [started] records the handshake the session's startup check passed; a sign-in
 * over the running shell (`keepPages`) keeps the open pages' build and offers. A check is
 * [due] only after the app was in the background, and at most once per
 * [MIN_INTERVAL_MS] (the startup check counts). A reply that fails or can't be
 * read is silent and keeps the session; a 404 too, since a server mid-deploy can
 * answer one, and the next cold start applies startup's 404 rule. A newer
 * `schema` and every rule [StartupGate.compatibility] applies block as at startup.
 * A web build other than the pages' offers [Offer.Reload]; a `bridge_api.max`
 * above [appLevel] offers [Offer.AppUpdate] once per new level in this process.
 */
class ResumeCheck(
    private val versionCode: Int,
    private val debug: Boolean,
    private val appLevel: Int = APP_BRIDGE_LEVEL,
) {
    private var server: String? = null
    private var lastCheckAt: Long? = null

    /** The web build the open pages loaded; null until a handshake for [server] was seen. */
    private var pagesBuild: String? = null
    private var serverBuild: String? = null
    private var offeredLevel = appLevel
    private val pending = sortedSetOf<Offer>()

    /** The first offer the banner should show, if any. */
    val current: Offer? get() = pending.firstOrNull()

    /**
     * The startup gate passed [handshake]. With [keepPages] (a sign-in over the
     * running shell, whose pages stay open) the same server's pages keep their
     * build, so a pending Reload stays or is offered.
     */
    fun started(server: String, handshake: Handshake, now: Long, keepPages: Boolean = false) {
        if (keepPages && server == this.server && pagesBuild != null) {
            lastCheckAt = now
            compare(handshake)
            return
        }
        reset(server)
        pagesBuild = handshake.webBuild
        serverBuild = handshake.webBuild
        lastCheckAt = now
    }

    /** Whether to check [server] now; a true answer counts as the check. */
    fun due(server: String, backgrounded: Boolean, now: Long): Boolean {
        if (server != this.server) reset(server)
        val last = lastCheckAt
        if (!backgrounded || last != null && now - last < MIN_INTERVAL_MS) return false
        lastCheckAt = now
        return true
    }

    fun apply(server: String, response: HandshakeResponse): ResumeOutcome {
        if (server != this.server) return ResumeOutcome.Quiet // Another shell's server took over meanwhile.
        val body = (response as? HandshakeResponse.Body)?.text ?: return ResumeOutcome.Quiet
        val handshake = when (val parsed = parseHandshake(body)) {
            ParsedHandshake.NewerSchema -> return ResumeOutcome.Block(BlockReason.UpdateApp)
            ParsedHandshake.Malformed -> return ResumeOutcome.Quiet
            is ParsedHandshake.Valid -> parsed.handshake
        }
        val verdict = StartupGate.compatibility(handshake, versionCode, debug)
        if (verdict is GateVerdict.Blocked) return ResumeOutcome.Block(verdict.reason)
        val before = current
        compare(handshake)
        val now = current
        return when {
            now != before -> if (now != null) ResumeOutcome.Show(now) else ResumeOutcome.Hide
            (verdict as GateVerdict.Compatible).skippedMinBuild -> ResumeOutcome.SkippedMinBuild
            else -> ResumeOutcome.Quiet
        }
    }

    private fun compare(handshake: Handshake) {
        val build = handshake.webBuild
        // Without a startup handshake (a shell started another way) the first reply becomes the pages' build.
        if (pagesBuild == null) pagesBuild = build
        if (build != serverBuild) {
            serverBuild = build
            if (build != pagesBuild) pending += Offer.Reload else pending -= Offer.Reload
        }
        val level = handshake.bridgeApi.max
        if (level > offeredLevel) {
            offeredLevel = level
            pending += Offer.AppUpdate
        }
    }

    /** The user dismissed [offer], or took it; returns the next one to show. */
    fun done(offer: Offer): Offer? {
        pending -= offer
        if (offer == Offer.Reload) pagesBuild = serverBuild
        return current
    }

    private fun reset(server: String) {
        this.server = server
        lastCheckAt = null
        pagesBuild = null
        serverBuild = null
        offeredLevel = appLevel
        pending.clear()
    }

    companion object {
        const val MIN_INTERVAL_MS = 60_000L
    }
}

/** Where "Update" sends the user: Google Play for a Play install, else the GitHub release page. */
object UpdateSource {
    const val PLAY_STORE = "com.android.vending"
    const val RELEASES = "https://github.com/pickeld/pick-a-recipe/releases/latest"

    /** The links to try in order. */
    fun links(installer: String?, applicationId: String): List<String> = if (installer == PLAY_STORE) {
        listOf("market://details?id=$applicationId", "https://play.google.com/store/apps/details?id=$applicationId")
    } else {
        listOf(RELEASES)
    }
}
