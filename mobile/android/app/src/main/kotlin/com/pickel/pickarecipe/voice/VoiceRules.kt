package com.pickel.pickarecipe.voice

import java.util.Locale
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

/** Wave 2 `voice.*` (bridge level 4): the decisions, apart from the engines that act on them. */
object VoiceRules {
    val LANGUAGES = setOf("en", "he")
    const val MAX_TEXT = 4000
    val MAX_MS = 1000L..15000L

    // Error codes on the wire (AGENTS.md).
    const val UNAVAILABLE = "unavailable"
    const val PERMISSION_DENIED = "permission_denied"
    const val NO_MATCH = "no_match"
    const val TIMEOUT = "timeout"
    const val BUSY = "busy"
    const val STOPPED = "stopped"
    const val FAILED = "failed"

    // SpeechRecognizer.ERROR_*, as literals: several are newer than minSdk.
    private const val ERROR_NETWORK_TIMEOUT = 1
    private const val ERROR_NETWORK = 2
    private const val ERROR_SERVER = 4
    private const val ERROR_SPEECH_TIMEOUT = 6
    private const val ERROR_NO_MATCH = 7
    private const val ERROR_RECOGNIZER_BUSY = 8
    private const val ERROR_INSUFFICIENT_PERMISSIONS = 9
    private const val ERROR_TOO_MANY_REQUESTS = 10
    private const val ERROR_SERVER_DISCONNECTED = 11
    private const val ERROR_LANGUAGE_NOT_SUPPORTED = 12
    private const val ERROR_LANGUAGE_UNAVAILABLE = 13

    /** The wire code for a `RecognitionListener.onError`. A network error means no usable on-device model. */
    fun recognizerError(code: Int): String = when (code) {
        ERROR_NO_MATCH -> NO_MATCH
        ERROR_SPEECH_TIMEOUT -> TIMEOUT
        ERROR_INSUFFICIENT_PERMISSIONS -> PERMISSION_DENIED
        ERROR_RECOGNIZER_BUSY, ERROR_TOO_MANY_REQUESTS -> BUSY
        ERROR_LANGUAGE_NOT_SUPPORTED, ERROR_LANGUAGE_UNAVAILABLE,
        ERROR_NETWORK, ERROR_NETWORK_TIMEOUT, ERROR_SERVER, ERROR_SERVER_DISCONNECTED -> UNAVAILABLE
        else -> FAILED
    }

    /** The BCP 47 tag asked of the recognizer when its installed list names none for [lang]. */
    fun defaultTag(lang: String): String = if (lang == "he") "he-IL" else "en-US"

    fun locale(lang: String): Locale = Locale.forLanguageTag(defaultTag(lang))

    /** Whether [tag] (`he-IL`, `iw_IL`, `en-GB`) is [lang]; Android still reports Hebrew as `iw`. */
    fun sameLanguage(tag: String, lang: String): Boolean {
        val first = tag.substringBefore('-').substringBefore('_').lowercase(Locale.ROOT)
        return (if (first == "iw") "he" else first) == lang
    }

    /** The installed tag for [lang] if the engine lists one, else [defaultTag]. */
    fun recognizerTag(lang: String, installed: List<String>): String =
        installed.firstOrNull { sameLanguage(it, lang) } ?: defaultTag(lang)

    /** How long `voice.status` waits for the TTS engine to bind: well under the page's 5 s. */
    const val STATUS_WAIT_MS = 3000L

    /** How much sooner than the page a speak gives up, so the page gets native's `failed`. */
    const val SPEAK_MARGIN_MS = 1000L

    /** A speak's native deadline: the page's `voiceSpeakTimeoutMs` (5 s + 120 ms a character, at most 3 min) less [SPEAK_MARGIN_MS]. */
    fun speakDeadlineMs(chars: Int): Long = minOf(180_000L, 5000L + 120L * chars) - SPEAK_MARGIN_MS

    private val RECIPE_PAGE = Regex("^/library/[^/]+(/cook)?/?$")

    /**
     * A recipe page or its cook mode: cook mode is a tap away, so the TTS engine binds ahead of
     * `voice.status`. [route] is the path below the server's mount (`ServerMount.routeOf`), with
     * any query left on it.
     */
    fun warmsSpeech(route: String): Boolean = RECIPE_PAGE.matches(route.substringBefore('?'))

    /** How long a TTS bind may stay without its init callback before the next call binds anew. */
    const val BIND_STUCK_MS = 8000L

    /** A bind started at [startedAt] that has not completed by [now] is hung (the service died before onInit). */
    fun bindStuck(startedAt: Long, now: Long): Boolean = now - startedAt >= BIND_STUCK_MS

    /** How long after onInit an engine may still be filling in its offline voices. */
    const val ENGINE_FRESH_MS = 2000L

    /** Whether an engine connected at [connectedAt] is still settling, so a missing offline voice is worth another look. */
    fun engineFresh(connectedAt: Long, now: Long): Boolean = connectedAt > 0 && now - connectedAt < ENGINE_FRESH_MS

    /** Pause before binding again after a bind that failed at once (a TTS service just killed). */
    const val BIND_RETRY_MS = 300L

    /** Whether a failed bind gets another try: only when one more pause still fits before [until]. */
    fun retryBind(now: Long, until: Long): Boolean = now + BIND_RETRY_MS < until

    /** A TTS voice as [pickVoice] sees it. */
    data class VoiceOption(val name: String, val tag: String, val offline: Boolean, val installed: Boolean, val quality: Int)

    /** The voice for [lang] that needs no network: the engine's default when it qualifies, else the best quality. */
    fun pickVoice(options: Collection<VoiceOption>, lang: String, defaultName: String?): String? {
        val usable = options.filter { it.offline && it.installed && sameLanguage(it.tag, lang) }
        usable.firstOrNull { it.name == defaultName }?.let { return it.name }
        return usable.sortedWith(compareByDescending<VoiceOption> { it.quality }.thenBy { it.name }).firstOrNull()?.name
    }

    /** `permission`: denied once the user chose "don't ask again" (no rationale after a denial) or denied twice. */
    fun micPermission(granted: Boolean, denials: Int, showRationale: Boolean): String = when {
        granted -> "granted"
        denials == 0 -> "default"
        denials >= 2 || !showRationale -> "denied"
        else -> "default"
    }

    /** What the recognition service reports for one language (API 33+), or null where it can't be asked. */
    data class Languages(val installed: List<String>, val pending: List<String>, val supported: List<String>)

    data class ListenStatus(val listen: Boolean, val reason: String, val modelDownload: Boolean)

    /** `listen`, `listenReason` and `modelDownload` of `voice.status`. */
    fun listenStatus(api: Int, onDevice: Boolean, languages: Languages?, lang: String, permission: String): ListenStatus {
        if (api < 31 || !onDevice) return ListenStatus(false, "unsupported", false)
        if (languages != null && languages.installed.none { sameLanguage(it, lang) }) {
            val pending = languages.pending.any { sameLanguage(it, lang) }
            val supported = languages.supported.any { sameLanguage(it, lang) }
            if (!pending && !supported) return ListenStatus(false, "unsupported", false)
            return ListenStatus(false, "no_model", api >= 33 && supported && !pending)
        }
        if (permission == "denied") return ListenStatus(false, "permission", false)
        return ListenStatus(true, "ok", false)
    }

    fun status(speak: Boolean, listen: ListenStatus, permission: String): JsonObject = buildJsonObject {
        put("ok", true)
        put("speak", speak)
        put("listen", listen.listen)
        put("permission", permission)
        put("listenReason", listen.reason)
        put("modelDownload", listen.modelDownload)
    }

    fun failure(code: String): JsonObject = buildJsonObject {
        put("ok", false)
        put("error", code)
    }

    fun spoken(interrupted: Boolean): JsonObject = buildJsonObject {
        put("ok", true)
        put("interrupted", interrupted)
    }

    /** The listen reply for the recognizer's results, best first; nothing heard is `no_match`. */
    fun heard(results: List<String>?): JsonObject {
        val texts = results.orEmpty().map { it.trim() }.filter { it.isNotEmpty() }.distinct()
        if (texts.isEmpty()) return failure(NO_MATCH)
        return buildJsonObject {
            put("ok", true)
            put("transcript", texts.first())
            putJsonArray("alternatives") { texts.drop(1).forEach { add(JsonPrimitive(it)) } }
        }
    }

    fun lang(data: JsonObject): String? = data.string("lang")?.takeIf { it in LANGUAGES }

    /** `voice.speak`'s `text`, at most [MAX_TEXT] characters, or null. */
    fun text(data: JsonObject): String? = data.string("text")?.takeIf { it.length <= MAX_TEXT }

    /** `voice.listen`'s `maxMs` in [MAX_MS], or null. */
    fun maxMs(data: JsonObject): Long? {
        val value = (data["maxMs"] as? JsonPrimitive)?.takeUnless { it.isString }?.doubleOrNull ?: return null
        return value.toLong().takeIf { value == Math.floor(value) && it in MAX_MS }
    }

    private fun JsonObject.string(key: String): String? = (this[key] as? JsonPrimitive)?.takeIf { it.isString }?.content
}
