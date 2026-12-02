// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.hotwire

import android.view.View
import android.view.animation.Animation
import android.view.animation.AnimationUtils
import dev.hotwire.core.turbo.errors.VisitError
import dev.hotwire.core.turbo.webview.HotwireWebView
import dev.hotwire.navigation.destinations.HotwireDestinationDeepLink
import dev.hotwire.navigation.fragments.HotwireWebFragment

/**
 * Every web screen. Hotwire owns the WebView's WebViewClient, so its fragment
 * callbacks are where the app learns about documents, errors and renderer death.
 */
@HotwireDestinationDeepLink(uri = "hotwire://fragment/web")
class ParWebFragment : HotwireWebFragment() {
    private val host get() = requireActivity() as HotwireHost
    private val parWebView get() = navigator.session.webView as? ParWebView

    override fun onStart() {
        super.onStart()
        view?.post { if (isAdded) host.onDestinationStarted(this) }
    }

    override fun createErrorView(error: VisitError): View =
        host.createErrorView(layoutInflater, error, ::retry)

    override fun onVisitErrorReceived(location: String, error: VisitError) {
        super.onVisitErrorReceived(location, error)
        host.onVisitError(location, error)
    }

    override fun onColdBootPageStarted(location: String) {
        super.onColdBootPageStarted(location)
        parWebView?.let(host::onDocumentStarted)
    }

    override fun onColdBootPageCompleted(location: String) {
        super.onColdBootPageCompleted(location)
        parWebView?.let(host::onDocumentFinished)
    }

    override fun onWebViewDetached(webView: HotwireWebView) {
        super.onWebViewDetached(webView)
        // Hotwire detaches the dead WebView before it replaces the session, and
        // has no other callback for the app.
        val session = navigator.session
        if (session.isRenderProcessGone && session.webView === webView && webView is ParWebView && !webView.goneReported) {
            webView.goneReported = true
            host.onRendererGone()
        }
    }

    override fun onCreateAnimation(transit: Int, enter: Boolean, nextAnim: Int): Animation? {
        if (!enter) return super.onCreateAnimation(transit, enter, nextAnim)
        if (nextAnim == 0) {
            host.onEnterTransitionEnded(this)
            return null
        }
        return AnimationUtils.loadAnimation(requireContext(), nextAnim).apply {
            setAnimationListener(object : Animation.AnimationListener {
                override fun onAnimationStart(animation: Animation) {}
                override fun onAnimationRepeat(animation: Animation) {}
                override fun onAnimationEnd(animation: Animation) {
                    host.onEnterTransitionEnded(this@ParWebFragment)
                }
            })
        }
    }

    /** Reloads the same URL as a fresh document. */
    private fun retry() {
        val webView = navigator.session.webView
        // Hotwire's refresh is a no-op before the WebView has any URL.
        if (webView.url == null) webView.loadUrl("about:blank")
        refresh(displayProgress = false)
    }
}
