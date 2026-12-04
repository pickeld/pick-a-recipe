package com.pickel.pickarecipe.voice

import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.speech.RecognitionListener
import android.speech.RecognitionSupport
import android.speech.RecognitionSupportCallback
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.Voice
import androidx.annotation.RequiresApi
import com.pickel.pickarecipe.voice.VoiceRules.FAILED
import com.pickel.pickarecipe.voice.VoiceRules.TIMEOUT
import com.pickel.pickarecipe.voice.VoiceRules.UNAVAILABLE
import com.pickel.pickarecipe.voice.VoiceRules.failure
import com.pickel.pickarecipe.voice.VoiceRules.spoken
import kotlin.coroutines.resume
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject

private val main = Handler(Looper.getMainLooper())

/**
 * The activity's one TextToSpeech, shared by its pages' [TtsSpeech]. It binds when a recipe page
 * shows ([warm]) so cook mode's first `voice.status` finds it ready, stays bound while the activity
 * lives, and is rebuilt after it fails to bind or dies mid-utterance.
 */
class TtsEngine(private val context: Context) {
    private var tts: TextToSpeech? = null
    private var ready: CompletableDeferred<Boolean>? = null
    private var boundAt = 0L
    private var connectedAt = 0L
    private val utterances = Utterances(SystemClock::uptimeMillis)
    private val tick = Runnable { check() }

    /** Starts the bind, if none runs, without waiting for it. */
    fun warm() {
        bind()
    }

    private fun bind(): CompletableDeferred<Boolean> {
        ready?.let { pending ->
            // A service that dies before onInit never calls back: past the bound, bind anew.
            if (pending.isCompleted || !VoiceRules.bindStuck(boundAt, SystemClock.uptimeMillis())) return pending
            drop()
        }
        return newBind()
    }

    private fun newBind(): CompletableDeferred<Boolean> = CompletableDeferred<Boolean>().also { deferred ->
        ready = deferred
        boundAt = SystemClock.uptimeMillis()
        // The listener may run inside the constructor (no engine at all), so a failed bind is
        // dropped from a post: waiters see false, and the next call binds again.
        tts = TextToSpeech(context.applicationContext) { status ->
            val ok = status == TextToSpeech.SUCCESS
            if (ok) connectedAt = SystemClock.uptimeMillis()
            deferred.complete(ok)
            if (!ok) main.post { if (ready === deferred) drop() }
        }.apply {
            setOnUtteranceProgressListener(Progress())
        }
    }

    /**
     * The bound engine, waiting at most [waitMs]; a failed bind is dropped so the next call binds
     * again, and so is one still pending after [VoiceRules.BIND_STUCK_MS] (see [bind]).
     */
    private suspend fun engine(waitMs: Long): TextToSpeech? {
        val wait = bind()
        val ok = withTimeoutOrNull(waitMs) { wait.await() } ?: return null
        if (!ok) {
            if (ready === wait) drop()
            return null
        }
        return tts
    }

    /**
     * The offline voice for [lang] within [waitMs]; a freshly bound engine may still list no voices.
     * Right after its service was killed, a bind can fail at once while the system restarts it:
     * that bind is retried within the same wait, so a speak or status never gives up early.
     */
    suspend fun voice(lang: String, waitMs: Long): Voice? {
        val until = SystemClock.uptimeMillis() + waitMs
        while (true) {
            val left = until - SystemClock.uptimeMillis()
            if (left <= 0) return null
            val engine = engine(left)
            if (engine == null) {
                if (!VoiceRules.retryBind(SystemClock.uptimeMillis(), until)) return null
                delay(VoiceRules.BIND_RETRY_MS)
                continue
            }
            while (true) {
                // Null is the framework's "not bound": the service was killed between utterances, when no
                // watchdog runs. Nothing reconnects that object, so drop it and bind a new one in this wait.
                val listed = runCatching { engine.voices }.getOrNull()
                if (listed == null) {
                    if (tts === engine) drop()
                    break
                }
                val voices = listed
                // Right after onInit an engine can list voices before its offline ones are installed or
                // flagged (QA: unavailable at 0.2 s, speak:true 50 ms later): keep looking while it's fresh.
                val found = if (voices.isNotEmpty()) offlineVoice(engine, voices, lang) else null
                if (found != null) return found
                if (voices.isNotEmpty() && !VoiceRules.engineFresh(connectedAt, SystemClock.uptimeMillis())) return null
                if (tts !== engine) break // dropped while polling: bind again within the wait
                if (SystemClock.uptimeMillis() + VOICE_POLL_MS > until) return null
                delay(VOICE_POLL_MS)
            }
        }
    }

    private fun offlineVoice(engine: TextToSpeech, voices: Set<Voice>, lang: String) = runCatching {
        val options = voices.map {
            VoiceRules.VoiceOption(
                it.name, it.locale.toLanguageTag(), !it.isNetworkConnectionRequired,
                TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features.orEmpty(), it.quality,
            )
        }
        val name = VoiceRules.pickVoice(options, lang, engine.defaultVoice?.name)
        voices.firstOrNull { it.name == name }
    }.getOrNull()

    /** Speaks [text]; [done] gets exactly one reply, `failed` by [deadline] at the latest. Null when nothing was queued. */
    fun speak(text: String, voice: Voice, deadline: Long, done: (JsonObject) -> Unit): String? {
        val engine = tts ?: return null.also { done(failure(FAILED)) }
        val id = utterances.start(deadline, done)
        val queued = runCatching {
            engine.voice = voice
            engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, id)
        }.getOrNull() == TextToSpeech.SUCCESS
        // An engine that refuses to queue has usually lost its service: rebind for the next speak.
        if (!queued) return null.also { fail() }
        main.removeCallbacks(tick)
        main.postDelayed(tick, Utterances.TICK_MS)
        return id
    }

    /** Ends [id] without a reply (the caller sent one), silencing the engine while it still speaks it. */
    fun cancel(id: String) {
        if (utterances.cancel(id)) runCatching { tts?.stop() }
    }

    private fun check() {
        val engine = tts ?: return fail()
        when (utterances.tick(runCatching { engine.isSpeaking }.getOrDefault(false))) {
            Utterances.Tick.DEAD -> return fail()
            Utterances.Tick.EXPIRED -> runCatching { engine.stop() }
            Utterances.Tick.FINE -> Unit
        }
        if (!utterances.isEmpty) main.postDelayed(tick, Utterances.TICK_MS)
    }

    /** The engine is gone: every waiting speak replies `failed`, and the next call binds a new one. */
    private fun fail() {
        utterances.failAll()
        drop()
    }

    private fun drop() {
        main.removeCallbacks(tick)
        tts?.let { runCatching { it.shutdown() } }
        tts = null
        ready = null
    }

    /** The activity is gone: its sessions replied already. */
    fun shutdown() {
        utterances.cancelAll()
        drop()
    }

    /** Called on a binder thread; the reply goes out on the main thread. */
    private inner class Progress : UtteranceProgressListener() {
        override fun onStart(utteranceId: String) {}
        override fun onDone(utteranceId: String) { main.post { utterances.finish(utteranceId, spoken(false)) } }
        override fun onStop(utteranceId: String, interrupted: Boolean) { main.post { utterances.finish(utteranceId, spoken(true)) } }

        @Deprecated("Deprecated in Java")
        override fun onError(utteranceId: String) { main.post { utterances.finish(utteranceId, failure(FAILED)) } }
        override fun onError(utteranceId: String, errorCode: Int) { main.post { utterances.finish(utteranceId, failure(FAILED)) } }
    }

    private companion object {
        const val VOICE_POLL_MS = 250L
    }
}

/** One page's speech on the activity's [TtsEngine], speaking only with voices that need no network. */
class TtsSpeech(private val engine: TtsEngine, private val scope: CoroutineScope) : Speech {
    private var generation = 0
    private var current: String? = null

    override suspend fun canSpeak(lang: String) = engine.voice(lang, VoiceRules.STATUS_WAIT_MS) != null

    override fun speak(text: String, lang: String, done: (JsonObject) -> Unit) {
        val mine = generation
        // The page's clock starts now, so the deadline does too, before any wait for the bind.
        val deadline = SystemClock.uptimeMillis() + VoiceRules.speakDeadlineMs(text.length)
        scope.launch {
            val voice = engine.voice(lang, INIT_MS)
            if (mine != generation) return@launch
            if (voice == null) return@launch done(failure(UNAVAILABLE))
            current = engine.speak(text, voice, deadline, done)
        }
    }

    override fun stop() {
        generation++
        current?.let(engine::cancel)
        current = null
    }

    /** The engine belongs to the activity and outlives this page. */
    override fun shutdown() = stop()

    private companion object {
        const val INIT_MS = 4000L
    }
}

/**
 * The on-device SpeechRecognizer (API 31+), created on first use on the main thread. There is
 * no fallback to the network recognizer: audio never leaves the device.
 */
class DeviceRecognition(private val context: Context) : Recognition {
    private var recognizer: SpeechRecognizer? = null
    private var attempt = 0

    /** Tags from the last support check: the recognizer may name Hebrew `iw-IL`. */
    private var installed = emptyList<String>()

    /** Supported, then pending, tags from the last support check, for [downloadModel]. */
    private var downloadable = emptyList<String>()

    override val onDevice: Boolean get() =
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && SpeechRecognizer.isOnDeviceRecognitionAvailable(context)

    @RequiresApi(Build.VERSION_CODES.S)
    private fun recognizer() = recognizer ?: SpeechRecognizer.createOnDeviceSpeechRecognizer(context).also { recognizer = it }

    private fun intent(tag: String) = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
        .putExtra(RecognizerIntent.EXTRA_LANGUAGE, tag)
        .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 3)
        .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, false)
        .putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, true)

    override suspend fun languages(lang: String): VoiceRules.Languages? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || !onDevice) return null
        return withTimeoutOrNull(CHECK_MS) { support(VoiceRules.defaultTag(lang)) }
    }

    @RequiresApi(Build.VERSION_CODES.TIRAMISU)
    private suspend fun support(tag: String): VoiceRules.Languages? = suspendCancellableCoroutine { cont ->
        val callback = object : RecognitionSupportCallback {
            override fun onSupportResult(support: RecognitionSupport) {
                installed = support.installedOnDeviceLanguages
                downloadable = support.supportedOnDeviceLanguages + support.pendingOnDeviceLanguages
                if (cont.isActive) {
                    cont.resume(VoiceRules.Languages(installed, support.pendingOnDeviceLanguages, support.supportedOnDeviceLanguages))
                }
            }

            override fun onError(error: Int) { if (cont.isActive) cont.resume(null) }
        }
        runCatching { recognizer().checkRecognitionSupport(intent(tag), context.mainExecutor, callback) }.onFailure { cont.resume(null) }
    }

    /** Asks for the tag the service itself listed (`voice.status` ran the support check first). */
    override fun downloadModel(lang: String): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || !onDevice) return false
        return runCatching { recognizer().triggerModelDownload(intent(VoiceRules.recognizerTag(lang, downloadable))) }.isSuccess
    }

    override fun listen(lang: String, maxMs: Long, done: (JsonObject) -> Unit) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || !onDevice) return done(failure(UNAVAILABLE))
        val mine = ++attempt
        var heard = false
        fun end(result: JsonObject) {
            if (mine != attempt) return
            attempt++
            main.removeCallbacksAndMessages(this)
            done(result)
        }
        val engine = recognizer()
        engine.setRecognitionListener(object : RecognitionListener {
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() { heard = true }
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onError(error: Int) = end(failure(VoiceRules.recognizerError(error)))
            override fun onResults(results: Bundle?) = end(VoiceRules.heard(results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)))
            override fun onPartialResults(partialResults: Bundle?) {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        // maxMs with nothing heard is a timeout; mid-sentence, the recognizer gets a moment to finish.
        main.postAtTime({
            if (mine != attempt) return@postAtTime
            if (!heard) {
                engine.cancel()
                return@postAtTime end(failure(TIMEOUT))
            }
            engine.stopListening()
            main.postAtTime({ engine.cancel(); end(failure(TIMEOUT)) }, this, SystemClock.uptimeMillis() + GRACE_MS)
        }, this, SystemClock.uptimeMillis() + maxMs)
        runCatching { engine.startListening(intent(VoiceRules.recognizerTag(lang, installed))) }.onFailure { end(failure(FAILED)) }
    }

    override fun stop() {
        attempt++
        main.removeCallbacksAndMessages(this)
        recognizer?.cancel()
    }

    override fun shutdown() {
        stop()
        recognizer?.destroy()
        recognizer = null
    }

    private companion object {
        const val CHECK_MS = 2500L
        const val GRACE_MS = 3000L
    }
}
