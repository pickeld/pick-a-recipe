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
import androidx.annotation.RequiresApi
import com.pickel.pickarecipe.voice.VoiceRules.FAILED
import com.pickel.pickarecipe.voice.VoiceRules.TIMEOUT
import com.pickel.pickarecipe.voice.VoiceRules.UNAVAILABLE
import com.pickel.pickarecipe.voice.VoiceRules.failure
import com.pickel.pickarecipe.voice.VoiceRules.spoken
import kotlin.coroutines.resume
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject

private val main = Handler(Looper.getMainLooper())

/** TextToSpeech, created on first use, speaking only with voices that need no network. */
class TtsSpeech(private val context: Context, private val scope: CoroutineScope) : Speech {
    private var tts: TextToSpeech? = null
    private var ready: CompletableDeferred<Boolean>? = null
    private var generation = 0
    private var next = 0
    private val pending = HashMap<String, (JsonObject) -> Unit>()

    private suspend fun engine(): TextToSpeech? {
        val wait = ready ?: CompletableDeferred<Boolean>().also { deferred ->
            ready = deferred
            tts = TextToSpeech(context.applicationContext) { deferred.complete(it == TextToSpeech.SUCCESS) }.apply {
                setOnUtteranceProgressListener(Progress())
            }
        }
        return tts.takeIf { withTimeoutOrNull(INIT_MS) { wait.await() } == true }
    }

    private fun offlineVoice(engine: TextToSpeech, lang: String) = runCatching {
        val voices = engine.voices.orEmpty()
        val options = voices.map {
            VoiceRules.VoiceOption(
                it.name, it.locale.toLanguageTag(), !it.isNetworkConnectionRequired,
                TextToSpeech.Engine.KEY_FEATURE_NOT_INSTALLED !in it.features.orEmpty(), it.quality,
            )
        }
        val name = VoiceRules.pickVoice(options, lang, engine.defaultVoice?.name)
        voices.firstOrNull { it.name == name }
    }.getOrNull()

    override suspend fun canSpeak(lang: String) = engine()?.let { offlineVoice(it, lang) } != null

    override fun speak(text: String, lang: String, done: (JsonObject) -> Unit) {
        val mine = generation
        scope.launch {
            val engine = engine()
            if (mine != generation) return@launch
            val voice = engine?.let { offlineVoice(it, lang) } ?: return@launch done(failure(UNAVAILABLE))
            val id = "u${next++}"
            pending[id] = done
            engine.voice = voice
            if (engine.speak(text, TextToSpeech.QUEUE_FLUSH, null, id) != TextToSpeech.SUCCESS) finish(id, failure(FAILED))
        }
    }

    private fun finish(id: String, result: JsonObject) = pending.remove(id)?.invoke(result)

    override fun stop() {
        generation++
        pending.clear()
        tts?.stop()
    }

    override fun shutdown() {
        stop()
        tts?.shutdown()
        tts = null
        ready = null
    }

    /** Called on a binder thread; the reply goes out on the main thread. */
    private inner class Progress : UtteranceProgressListener() {
        override fun onStart(utteranceId: String) {}
        override fun onDone(utteranceId: String) { main.post { finish(utteranceId, spoken(false)) } }
        override fun onStop(utteranceId: String, interrupted: Boolean) { main.post { finish(utteranceId, spoken(true)) } }

        @Deprecated("Deprecated in Java")
        override fun onError(utteranceId: String) { main.post { finish(utteranceId, failure(FAILED)) } }
        override fun onError(utteranceId: String, errorCode: Int) { main.post { finish(utteranceId, failure(FAILED)) } }
    }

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
