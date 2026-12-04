package com.pickel.pickarecipe.voice

import android.content.Context
import android.view.View
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.lifecycleScope
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.cook.WakeLeases

/**
 * Wave 2: an activity's [VoiceSession]s, one per WebView container, kept on its decor view as
 * [com.pickel.pickarecipe.cook.WakeLock] is. All stop when the activity stops; a page's engines
 * shut down with its document.
 */
class VoiceBridge private constructor(private val activity: FragmentActivity) : DefaultLifecycleObserver {
    private val sessions = HashMap<View, VoiceSession>()

    /** One TextToSpeech for all pages: a new document or tab doesn't bind it again. */
    private val tts = TtsEngine(activity)

    fun session(page: View): VoiceSession = sessions.getOrPut(page) {
        VoiceSession(TtsSpeech(tts, activity.lifecycleScope), DeviceRecognition(activity))
    }

    override fun onStop(owner: LifecycleOwner) = sessions.values.forEach { it.stop() }

    override fun onDestroy(owner: LifecycleOwner) {
        sessions.values.forEach { it.shutdown() }
        sessions.clear()
        tts.shutdown()
    }

    companion object {
        fun of(activity: FragmentActivity): VoiceBridge {
            val decor = activity.window.decorView
            return decor.getTag(R.id.voice_bridge) as? VoiceBridge ?: VoiceBridge(activity).also {
                decor.setTag(R.id.voice_bridge, it)
                activity.lifecycle.addObserver(it)
            }
        }

        private fun existing(context: Context): VoiceBridge? =
            (context as? FragmentActivity)?.window?.decorView?.getTag(R.id.voice_bridge) as? VoiceBridge

        /** WebPage hook: [page]'s document went away (a new load, a renderer death, or destroy). */
        fun documentGone(context: Context, page: View) {
            existing(context)?.sessions?.remove(page)?.shutdown()
        }

        /**
         * WebPage hook: [page] committed [url], whose route below the server's mount is [route];
         * leaving the page that spoke or listened stops both. A recipe page binds the TTS engine:
         * a cold bind can outlast `voice.status`'s wait.
         */
        fun visited(context: Context, page: View, url: String, route: String) {
            val path = WakeLeases.pathOf(url)
            if (VoiceRules.warmsSpeech(route)) (context as? FragmentActivity)?.takeUnless { it.isDestroyed }?.let { of(it).tts.warm() }
            val session = existing(context)?.sessions?.get(page) ?: return
            if (session.path != null && session.path != path) session.stop()
        }
    }
}
