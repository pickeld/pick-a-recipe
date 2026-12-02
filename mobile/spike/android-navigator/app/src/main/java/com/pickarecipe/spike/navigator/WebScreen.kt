// P1-0 navigator spike only; never merged.
package com.pickarecipe.spike.navigator

import android.animation.Animator
import android.animation.AnimatorInflater
import android.animation.AnimatorListenerAdapter
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.FrameLayout
import androidx.core.os.bundleOf
import androidx.fragment.app.Fragment

/**
 * One pushed or root screen with its own WebView. Hidden, not destroyed, while
 * another screen covers it, so back shows the live page.
 */
class WebScreen : Fragment() {
    /** Set before the transaction; screens are never restored by the FragmentManager. */
    var page: WebPage? = null
    val fullscreen: Boolean get() = requireArguments().getBoolean(ARG_FULLSCREEN)
    val errorShown: Boolean get() = errorView != null

    private var frame: FrameLayout? = null
    private var errorView: View? = null
    private val nav: NavigatorActivity get() = requireActivity() as NavigatorActivity

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val frame = FrameLayout(inflater.context).also { frame = it }
        page?.let { page ->
            page.screen = this
            attach(page.webView)
            if (page.errorUrl != null) showError()
        }
        return frame
    }

    override fun onDestroyView() {
        frame = null
        errorView = null
        super.onDestroyView()
    }

    override fun onDestroy() {
        page?.destroy()
        page = null
        super.onDestroy()
    }

    fun attach(webView: WebView) {
        (webView.parent as? ViewGroup)?.removeView(webView)
        frame?.addView(webView, 0)
    }

    /** Present only while shown, so the harness finds par_error exactly then. */
    fun showError() {
        val frame = frame ?: return
        if (errorView != null) return
        errorView = layoutInflater.inflate(R.layout.par_error, frame, false).also { view ->
            view.findViewById<View>(R.id.par_error_retry).setOnClickListener { page?.retry() }
            frame.addView(view)
        }
        nav.changed()
    }

    fun hideError() {
        val view = errorView ?: return
        frame?.removeView(view)
        errorView = null
        nav.changed()
    }

    override fun onCreateAnimator(transit: Int, enter: Boolean, nextAnim: Int): Animator? {
        if (nextAnim == 0) {
            if (enter) view?.post { if (isAdded) nav.transitionEnded(this) }
            return null
        }
        val animator = AnimatorInflater.loadAnimator(requireContext(), nextAnim)
        if (enter) {
            animator.addListener(object : AnimatorListenerAdapter() {
                override fun onAnimationEnd(animation: Animator) {
                    if (isAdded) nav.transitionEnded(this@WebScreen)
                }
            })
        }
        return animator
    }

    companion object {
        private const val ARG_FULLSCREEN = "fullscreen"

        fun create(page: WebPage, fullscreen: Boolean): WebScreen =
            WebScreen().apply {
                arguments = bundleOf(ARG_FULLSCREEN to fullscreen)
                this.page = page
            }
    }
}
