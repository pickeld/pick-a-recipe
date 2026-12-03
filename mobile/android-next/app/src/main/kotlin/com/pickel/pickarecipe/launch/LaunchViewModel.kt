package com.pickel.pickarecipe.launch

import android.util.Log
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.pickel.pickarecipe.server.HandshakeClient
import com.pickel.pickarecipe.server.ServerStore
import com.pickel.pickarecipe.server.hasServerSubPath
import com.pickel.pickarecipe.server.normaliseServerUrl
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

sealed interface LaunchState {
    data object Reading : LaunchState

    /** [subPath]: the address parsed, but is under a sub-path the web app can't serve from yet. */
    data class Picker(val input: String = "", val invalid: Boolean = false, val subPath: Boolean = false) : LaunchState

    /** [baseUrl] is shown, so a rewrite such as a dropped `user@` prefix is visible. */
    data class Checking(val baseUrl: String) : LaunchState

    data object Saving : LaunchState

    data class Blocked(val reason: BlockReason, val playFailed: Boolean = false) : LaunchState

    data class Ready(val baseUrl: String) : LaunchState
}

/**
 * Startup: read the saved server, check it, commit it, check the WebView. One
 * attempt runs at a time; starting another cancels it, so a superseded attempt
 * never writes state. A server under a sub-path is refused unless
 * [subPathsSupported].
 */
class LaunchViewModel(
    private val store: ServerStore,
    private val client: HandshakeClient,
    private val webViewSupported: () -> Boolean,
    private val versionCode: Int,
    private val debug: Boolean,
    private val subPathsSupported: Boolean = false,
) : ViewModel() {
    private val mutableState = MutableStateFlow<LaunchState>(LaunchState.Reading)
    val state: StateFlow<LaunchState> = mutableState.asStateFlow()

    private var job: Job? = null
    private var saved: String? = null
    private var candidate = ""
    private var retryAction: () -> Unit = {}

    init {
        start { readSaved() }
    }

    fun submit(input: String) {
        val url = normaliseServerUrl(input)
        val busy = mutableState.value.let { it is LaunchState.Checking || it == LaunchState.Saving }
        when {
            url == null -> mutableState.value = LaunchState.Picker(input, invalid = true)
            refused(url) -> mutableState.value = LaunchState.Picker(input, subPath = true)
            // A second tap before the picker goes away must not start a second request.
            busy && url == candidate -> Unit
            else -> start { check(url) }
        }
    }

    fun retry() = retryAction()

    /** Back to the picker with the last address tried; the saved one stays until another passes. */
    fun changeServer() {
        job?.cancel()
        mutableState.value = LaunchState.Picker(candidate)
    }

    fun playStoreUnavailable() {
        (mutableState.value as? LaunchState.Blocked)?.let { mutableState.value = it.copy(playFailed = true) }
    }

    private fun refused(url: String) = !subPathsSupported && hasServerSubPath(url)

    private fun start(work: suspend () -> Unit) {
        job?.cancel()
        job = viewModelScope.launch { work() }
    }

    private fun block(reason: BlockReason, retry: () -> Unit) {
        retryAction = retry
        mutableState.value = LaunchState.Blocked(reason)
    }

    private suspend fun readSaved() {
        mutableState.value = LaunchState.Reading
        val value = attempt { store.read() }.getOrElse { return block(BlockReason.StorageRead) { start { readSaved() } } }
        saved = value
        val url = value?.let(::normaliseServerUrl)
        when {
            value == null -> mutableState.value = LaunchState.Picker()
            // The stored text is never shown: it might hold credentials.
            url == null -> mutableState.value = LaunchState.Picker(invalid = true)
            refused(url) -> mutableState.value = LaunchState.Picker(url, subPath = true)
            else -> check(url)
        }
    }

    private suspend fun check(url: String) {
        candidate = url
        mutableState.value = LaunchState.Checking(url)
        when (val verdict = StartupGate.evaluate(client.fetch(url), versionCode, debug)) {
            is GateVerdict.Blocked -> block(verdict.reason) { start { check(url) } }
            is GateVerdict.Compatible -> {
                if (verdict.skippedMinBuild) Log.i(TAG, "Debug build: ignoring the server's minimum Android build")
                commit(url)
            }
        }
    }

    private suspend fun commit(url: String) {
        if (url != saved) {
            mutableState.value = LaunchState.Saving
            attempt { store.save(url) }.onFailure { return block(BlockReason.StorageWrite) { start { commit(url) } } }
            saved = url
        }
        checkWebView(url)
    }

    private fun checkWebView(url: String) {
        if (webViewSupported()) {
            mutableState.value = LaunchState.Ready(url)
        } else {
            block(BlockReason.WebView) { checkWebView(url) }
        }
    }

    private suspend fun <T> attempt(action: suspend () -> T): Result<T> = try {
        Result.success(action())
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Result.failure(e)
    }

    private companion object {
        const val TAG = "LaunchViewModel"
    }
}
