package com.pickel.pickarecipe.share

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.pickel.pickarecipe.auth.Session
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.normaliseServerUrl
import java.io.IOException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/** What the share sheet shows. [url] is the link being imported, shown so the user sees what was sent. */
sealed interface ShareState {
    /** The link is shown; nothing is sent until the user taps Import. */
    data class Confirm(val url: String) : ShareState

    data class Working(val url: String) : ShareState

    data class Started(val url: String) : ShareState

    data object NoLink : ShareState

    data object SignedOut : ShareState

    data class Unreachable(val url: String) : ShareState

    data object Refused : ShareState

    /** The saved server or sign-in could not be read. */
    data object StorageFailed : ShareState
}

/**
 * One import per share, and only after the user confirms it: the activity is
 * exported, so another app could launch it with a link of its choosing. A
 * recreated activity keeps this model, and a started import is remembered in
 * [saved] so a restored one never posts twice.
 * [session] resolves the session of the selected server and throws
 * [IOException] when it cannot be read.
 */
class ShareViewModel(
    private val link: SharedLink,
    private val saved: SavedStateHandle,
    private val session: suspend () -> Session?,
    private val importer: suspend (server: String, url: String) -> ShareOutcome,
) : ViewModel() {
    private val mutableState = MutableStateFlow(initial())
    val state: StateFlow<ShareState> = mutableState.asStateFlow()

    /** The user tapped Import. A second tap, or one after the import started, does nothing. */
    fun confirm() {
        (state.value as? ShareState.Confirm)?.let { run(it.url) }
    }

    /** Only after a failure worth repeating. */
    fun retry() {
        val url = (link as? SharedLink.Found)?.url ?: return
        when (state.value) {
            is ShareState.Unreachable, ShareState.StorageFailed -> run(url)
            else -> Unit
        }
    }

    private fun initial(): ShareState {
        val url = (link as? SharedLink.Found)?.url ?: return ShareState.NoLink
        return if (saved.get<Boolean>(KEY_STARTED) == true) ShareState.Started(url) else ShareState.Confirm(url)
    }

    private fun run(url: String) {
        mutableState.value = ShareState.Working(url)
        viewModelScope.launch {
            val current = try {
                session()
            } catch (e: IOException) {
                mutableState.value = ShareState.StorageFailed
                return@launch
            }
            if (current == null) {
                mutableState.value = ShareState.SignedOut
                return@launch
            }
            mutableState.value = when (importer(current.server, url)) {
                is ShareOutcome.Started -> {
                    saved[KEY_STARTED] = true
                    ShareState.Started(url)
                }
                ShareOutcome.SignedOut -> ShareState.SignedOut
                ShareOutcome.Unreachable -> ShareState.Unreachable(url)
                ShareOutcome.Refused -> ShareState.Refused
            }
        }
    }

    private companion object {
        const val KEY_STARTED = "share.started"
    }
}

/**
 * The session the share may use: the selected server's, read from disk when
 * startup has not run in this process yet. Startup selects the saved server
 * the same way; a stored pair for another server is never used.
 */
suspend fun selectedSession(sessions: SessionManager, servers: ServerStore): Session? {
    if (sessions.state.value.server == null) {
        val saved = servers.read()?.let(::normaliseServerUrl) ?: return null
        sessions.selectServer(saved)
    }
    val loaded = sessions.load()
    return loaded.session?.takeIf { it.server == loaded.server }
}
