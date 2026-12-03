package com.pickel.pickarecipe.nav.feel

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Process
import android.os.SystemClock
import android.util.Log
import android.webkit.MimeTypeMap
import android.webkit.ValueCallback
import android.webkit.WebChromeClient.FileChooserParams
import androidx.activity.ComponentActivity
import androidx.activity.result.ActivityResult
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts.OpenDocument
import androidx.activity.result.contract.ActivityResultContracts.OpenMultipleDocuments
import androidx.activity.result.contract.ActivityResultContracts.PickMultipleVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.StartActivityForResult
import androidx.activity.result.contract.ActivityResultContracts.TakePicture
import androidx.core.content.FileProvider
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import java.io.File
import java.io.IOException
import java.util.UUID

/**
 * `onShowFileChooser` for every WebView of one activity. Construct it before the activity's
 * onCreate: it restores its outstanding launches from the saved state there.
 *
 * One picker is open at a time ([PickerSlot]): a second input while one is open gets null at once.
 * Each launch registers its own result key under a fresh id, saved with the instance, so a result
 * reaches only the request that launched it; a recreated owner registers the old ids again only to
 * drop their results. The open request's callback completes exactly once: by its result, which is
 * null if its document changed meanwhile, by a launch failure, or by the owner's teardown. Only
 * URIs a system picker returned that this app may read ([FileRules.acceptedPicks]), or the camera
 * file this request minted, reach the page.
 */
class FileChooser(private val activity: ComponentActivity) {
    private val slot = PickerSlot<String, Uri>()
    private val captures = KeptCaptures<File>({ SystemClock.elapsedRealtime() })
    private val launches = HashMap<String, Launch>()

    /** A launch whose result has not come back. [file] and [cameraUri]: the capture it minted. */
    private class Launch(val launcher: ActivityResultLauncher<Intent>, val isCurrent: () -> Boolean) {
        var file: File? = null
        var cameraUri: Uri? = null
    }

    init {
        activity.savedStateRegistry.registerSavedStateProvider(STATE_KEY) { saveState() }
        activity.addOnContextAvailableListener { restore(activity.savedStateRegistry.consumeRestoredStateForKey(STATE_KEY)) }
        activity.lifecycle.addObserver(LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_DESTROY) tearDown() })
    }

    /** [generation] counts the WebView's documents; a result for an older document gives null. */
    fun show(callback: ValueCallback<Array<Uri>>, params: FileChooserParams, generation: () -> Long): Boolean {
        captures.expired().forEach { it.delete() }
        val asked = generation()
        val isCurrent = { generation() == asked }
        if (!slot.begin(isCurrent) { callback.onReceiveValue(it?.toTypedArray()) }) return true
        val route = FileRules.chooserRoute(
            params.acceptTypes,
            multiple = params.mode == FileChooserParams.MODE_OPEN_MULTIPLE,
            capture = params.isCaptureEnabled,
            mimeOf = { MimeTypeMap.getSingleton().getMimeTypeFromExtension(it) },
        )
        val id = UUID.randomUUID().toString()
        val launch = Launch(register(id), isCurrent)
        launches[id] = launch
        slot.launching(id)
        // No camera app: the Photo Picker still offers the gallery.
        if (!tryLaunch(launch, route) && !(route == ChooserRoute.Camera && tryLaunch(launch, ChooserRoute.Photos(false)))) {
            launches.remove(id)
            launch.launcher.unregister()
            slot.cancel()
        }
        return true
    }

    private fun register(id: String): ActivityResultLauncher<Intent> =
        activity.activityResultRegistry.register(KEY_PREFIX + id, StartActivityForResult()) { result(id, it) }

    private fun tryLaunch(launch: Launch, route: ChooserRoute): Boolean = try {
        val intent = intentFor(launch, route)
        // The camera writes only to the URI this request minted, so any camera app may take it.
        launch.launcher.launch(if (launch.cameraUri != null) intent else pinnedToSystem(intent))
        true
    } catch (e: ActivityNotFoundException) {
        launchFailed(launch, route, e)
    } catch (e: IllegalStateException) {
        launchFailed(launch, route, e)
    }

    private fun launchFailed(launch: Launch, route: ChooserRoute, e: RuntimeException): Boolean {
        Log.w(TAG, "could not launch $route", e)
        dropCapture(launch)
        return false
    }

    private fun intentFor(launch: Launch, route: ChooserRoute): Intent {
        val images = PickVisualMediaRequest(PickVisualMedia.ImageOnly)
        return when (route) {
            is ChooserRoute.Photos ->
                if (route.multiple) PickMultipleVisualMedia().createIntent(activity, images) else PickVisualMedia().createIntent(activity, images)
            is ChooserRoute.Documents -> route.mimeTypes.toTypedArray().let {
                if (route.multiple) OpenMultipleDocuments().createIntent(activity, it) else OpenDocument().createIntent(activity, it)
            }
            ChooserRoute.Camera -> {
                val file = try {
                    File.createTempFile("photo", ".jpg", File(activity.cacheDir, CAMERA_DIR).apply { mkdirs() })
                } catch (e: IOException) {
                    Log.w(TAG, "no camera file", e)
                    return intentFor(launch, ChooserRoute.Photos(false))
                }
                launch.file = file
                val uri = try {
                    FileProvider.getUriForFile(activity, "${activity.packageName}.files", file)
                } catch (e: IllegalArgumentException) {
                    Log.w(TAG, "no camera URI", e)
                    dropCapture(launch)
                    return intentFor(launch, ChooserRoute.Photos(false))
                }
                launch.cameraUri = uri
                TakePicture().createIntent(activity, uri)
            }
        }
    }

    /**
     * The Photo Picker, its Play services fallback or the system document picker, never an app the
     * user installed: whoever answers decides which URIs come back, and the read check cannot tell
     * a grant from a provider open to every app. With no system handler the launch fails.
     */
    private fun pinnedToSystem(intent: Intent): Intent {
        val flags = PackageManager.MATCH_DEFAULT_ONLY or PackageManager.MATCH_SYSTEM_ONLY
        val handlers = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            activity.packageManager.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(flags.toLong()))
        } else {
            @Suppress("DEPRECATION")
            activity.packageManager.queryIntentActivities(intent, flags)
        }
        val system = handlers.firstOrNull()?.activityInfo ?: throw ActivityNotFoundException("no system picker for ${intent.action}")
        return intent.setClassName(system.packageName, system.name)
    }

    private fun result(id: String, result: ActivityResult) {
        val launch = launches.remove(id) ?: return
        launch.launcher.unregister()
        val ok = result.resultCode == Activity.RESULT_OK
        val camera = launch.cameraUri
        val uris = if (camera != null) listOfNotNull(camera.takeIf { ok }) else picked(ok, result.data)
        val file = launch.file
        if (slot.finish(id, uris)) {
            file?.let { captures.keep(it, launch.isCurrent) }
        } else {
            file?.delete()
        }
    }

    /** The result Intent's own `data` and `clipData`, filtered by [FileRules.acceptedPicks]. */
    private fun picked(ok: Boolean, data: Intent?): List<Uri> {
        data ?: return emptyList()
        val clip = data.clipData
        val uris = (listOfNotNull(data.data) + (0 until (clip?.itemCount ?: 0)).mapNotNull { clip?.getItemAt(it)?.uri }).distinct()
        val byText = uris.associateBy { it.toString() }
        val readable = { picked: PickedUri ->
            byText[picked.uri]?.let {
                activity.checkUriPermission(it, Process.myPid(), Process.myUid(), Intent.FLAG_GRANT_READ_URI_PERMISSION) ==
                    PackageManager.PERMISSION_GRANTED
            } == true
        }
        val kept = FileRules.acceptedPicks(ok, uris.map { PickedUri(it.toString(), it.scheme, it.authority) }, activity.packageName, readable)
        if (ok && kept.size != uris.size) Log.w(TAG, "refused ${uris.size - kept.size} picked URI(s)")
        return kept.mapNotNull(byText::get)
    }

    private fun dropCapture(launch: Launch) {
        launch.file?.delete()
        launch.file = null
        launch.cameraUri = null
    }

    /** Each outstanding launch id, with its capture's path or "". */
    private fun saveState() = Bundle().apply {
        launches.forEach { (id, launch) -> putString(id, launch.file?.path.orEmpty()) }
    }

    /** Launches of a torn-down owner: their results answer nothing, and their captures go. */
    private fun restore(state: Bundle?) {
        state?.keySet()?.forEach { id ->
            val launch = Launch(register(id)) { false }
            launch.file = state.getString(id)?.takeIf { it.isNotEmpty() }?.let(::File)
            launches[id] = launch
        }
        // Left by a process that ended before it could delete them.
        val outstanding = launches.values.mapNotNull { it.file }.toSet()
        val cutoff = System.currentTimeMillis() - STALE_MS
        File(activity.cacheDir, CAMERA_DIR).listFiles()?.filter { it !in outstanding && it.lastModified() < cutoff }?.forEach { it.delete() }
    }

    /** Answers the open request with null; its documents are gone, so are their captures. */
    private fun tearDown() {
        slot.cancel()
        launches.values.forEach {
            it.launcher.unregister()
            it.file?.delete()
        }
        launches.clear()
        captures.clear().forEach { it.delete() }
    }

    private companion object {
        const val TAG = "FileChooser"
        const val STATE_KEY = "com.pickel.pickarecipe.files.launches"
        const val KEY_PREFIX = "com.pickel.pickarecipe.files.launch:"
        const val STALE_MS = 60 * 60_000L

        /** Matches `res/xml/file_paths.xml`. */
        const val CAMERA_DIR = "camera"
    }
}
