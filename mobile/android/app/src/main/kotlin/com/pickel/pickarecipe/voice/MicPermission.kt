package com.pickel.pickarecipe.voice

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.core.content.edit
import androidx.fragment.app.FragmentActivity
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.pickel.pickarecipe.R
import kotlinx.coroutines.CompletableDeferred

/** Asks for RECORD_AUDIO, after the native rationale; MainActivity owns the launcher. */
fun interface MicPermission {
    suspend fun requestMic(): Boolean
}

/** `voice.status`'s `permission`, and the denials it counts. */
object MicGrant {
    private const val PREFS = "voice"
    private const val KEY_DENIALS = "micDenials"

    fun granted(context: Context) =
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    fun state(activity: FragmentActivity): String = VoiceRules.micPermission(
        granted(activity),
        activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getInt(KEY_DENIALS, 0),
        ActivityCompat.shouldShowRequestPermissionRationale(activity, Manifest.permission.RECORD_AUDIO),
    )

    fun record(context: Context, granted: Boolean) {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        prefs.edit { putInt(KEY_DENIALS, if (granted) 0 else prefs.getInt(KEY_DENIALS, 0) + 1) }
    }
}

/** The rationale dialog, then the system prompt; one ask at a time. Construct it before the activity starts. */
class MicAsk(private val activity: FragmentActivity) : MicPermission {
    private var ask: CompletableDeferred<Boolean>? = null
    private val launcher = activity.registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        MicGrant.record(activity, granted)
        finish(granted)
    }

    private fun finish(granted: Boolean) {
        ask?.complete(granted)
        ask = null
    }

    override suspend fun requestMic(): Boolean {
        ask?.let { return it.await() }
        if (activity.isFinishing || activity.supportFragmentManager.isStateSaved) return false
        val wait = CompletableDeferred<Boolean>().also { ask = it }
        MaterialAlertDialogBuilder(activity)
            .setTitle(R.string.voice_mic_title)
            .setMessage(R.string.voice_mic_message)
            .setPositiveButton(R.string.voice_mic_continue) { _, _ -> launcher.launch(Manifest.permission.RECORD_AUDIO) }
            .setNegativeButton(R.string.voice_mic_not_now) { _, _ -> finish(false) }
            .setOnCancelListener { finish(false) }
            .show()
        return wait.await()
    }
}
