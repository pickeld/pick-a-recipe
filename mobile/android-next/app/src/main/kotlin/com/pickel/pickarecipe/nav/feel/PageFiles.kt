package com.pickel.pickarecipe.nav.feel

import android.content.Context
import android.net.Uri
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebView
import androidx.fragment.app.FragmentActivity

/** The activity that owns the WebViews; it constructs [PageFiles] as a field, before onCreate. */
interface FilesOwner {
    val files: PageFiles
}

/** File inputs for every WebView of one activity. */
class PageFiles(activity: FragmentActivity) {
    private val chooser = FileChooser(activity)

    companion object {
        /**
         * WebPage's hook: a no-op for a WebView whose context is not a [FilesOwner]. [generation]
         * counts the WebView's documents, so a picker result never reaches a later one.
         */
        fun attach(webView: WebView, context: Context, generation: () -> Long) {
            val files = (context as? FilesOwner)?.files ?: return
            webView.webChromeClient = ChromeClient(files, generation)
        }
    }

    /** Other P1-4 slices that need a WebChromeClient extend this one. */
    open class ChromeClient(private val files: PageFiles, private val generation: () -> Long) : WebChromeClient() {
        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean =
            files.chooser.show(callback, params, generation)
    }
}
