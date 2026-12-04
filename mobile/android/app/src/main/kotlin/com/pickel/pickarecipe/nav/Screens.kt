package com.pickel.pickarecipe.nav

import android.app.Dialog
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.LinearLayout
import androidx.activity.ComponentDialog
import androidx.activity.addCallback
import androidx.core.view.isVisible
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentManager
import androidx.fragment.app.commit
import androidx.fragment.app.commitNow
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.bottomsheet.BottomSheetDialogFragment
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.nav.feel.Motion
import com.pickel.pickarecipe.nav.feel.PullRefreshLayout
import com.pickel.pickarecipe.nav.feel.RefreshHost
import com.pickel.pickarecipe.web.WebPage
import java.util.UUID

/** What screens ask of the navigator. */
interface ScreenHost {
    /** The screen's page, loading its URL again if it was trimmed or the screen was restored. */
    fun attachPage(screen: WebScreenFragment): WebPage
    fun detachPage(screen: WebScreenFragment)
    fun screenRemoved(screen: WebScreenFragment) = screenRemoved(screen.screenId)

    /** Releases the screen's page and retention entry; by id, so it works after the fragment is gone. */
    fun screenRemoved(screenId: String)
    fun visibilityChanged()
    fun rootFor(tab: String): Fragment
    fun titleFor(key: String?): CharSequence?
}

/**
 * One web screen. Its WebView stays alive while other screens cover it, so
 * back shows the live page; the arguments keep its URL and scroll for a
 * reload after a trim or a restore.
 */
class WebScreenFragment : Fragment() {
    private val args get() = requireArguments()
    val screenId: String get() = args.getString(ARG_ID)!!
    val isRoot: Boolean get() = args.getBoolean(ARG_ROOT)
    val fullscreen: Boolean get() = args.getBoolean(ARG_FULLSCREEN)
    var url: String
        get() = args.getString(ARG_URL)!!
        set(value) = args.putString(ARG_URL, value)
    var scroll: Int
        get() = args.getInt(ARG_SCROLL)
        set(value) = args.putInt(ARG_SCROLL, value)

    private val host get() = requireActivity() as ScreenHost
    private var toolbar: MaterialToolbar? = null
    private var content: FrameLayout? = null
    private var pullRefresh: PullRefreshLayout? = null // P1-4c

    /** The page on screen here, while the view exists. */
    var page: WebPage? = null
        private set
    /** P3-1: this view already showed its page once; a later show is a pop back to it. */
    private var shownOnce = false

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val context = inflater.context
        val toolbar = MaterialToolbar(context).apply {
            isVisible = !fullscreen
            if (!isRoot) {
                setNavigationIcon(R.drawable.ic_arrow_back)
                setNavigationContentDescription(R.string.nav_back)
                setNavigationOnClickListener {
                    // In a sheet, back belongs to the sheet, never to the tab stack beneath it.
                    val sheet = parentFragment as? WebSheetFragment
                    if (sheet != null) sheet.back() else requireActivity().onBackPressedDispatcher.onBackPressed()
                }
            }
        }
        // P1-4c: the page sits in the pull-to-refresh frame.
        val pull = PullRefreshLayout(context).apply { routeAllows = { path -> (activity as? RefreshHost)?.pullToRefresh(path) == true } }
        val content = pull.frame
        pullRefresh = pull
        this.toolbar = toolbar
        this.content = content
        return LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(toolbar, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(pull, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        }
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        if (!isHidden) showPage()
    }

    override fun onHiddenChanged(hidden: Boolean) {
        if (!hidden) showPage()
        host.visibilityChanged()
    }

    /** Puts the page in this screen, reloading it if it was trimmed. */
    fun showPage() {
        val content = content ?: return
        val page = host.attachPage(this)
        this.page = page
        if (page.view.parent !== content) {
            (page.view.parent as? ViewGroup)?.removeView(page.view)
            content.addView(page.view)
        }
        pullRefresh?.page = page // P1-4c
        showTitle(page.title)
        // P3-1: focus moves straight from the screen below to this page, before the one below
        // goes GONE at the end of its exit animation and hands focus to the first focusable
        // view here, Back. The page's frame holds it silently until the route rendered, then
        // the WebView takes it and TalkBack follows the web's h1 (WebPage.focusContent).
        // A sheet's page does the same, so its Back is not where input focus rests either.
        // Shown again on a pop, only an error view takes focus: the WebView could bring back a
        // focused field, and with it the keyboard.
        val arriving = !shownOnce
        shownOnce = true
        // Round 4: until then TalkBack's own pick for the changed screen must not be Back; it reads the title.
        // Round 5: hidden from here, not only from the post, so that pick can't land on it in between.
        if (!isRoot) {
            if (arriving) hideBack(true)
            content.post {
                if (this.page === page && !isHidden) page.focusContent(web = arriving, waiting = ::hideBack)
                if (arriving && this.page?.waitingForFocus != true) hideBack(false)
            }
        }
        // A sheet's child gets its view only after the sheet's onViewCreated has
        // asked for visibility, when this page was not registered yet; ask again
        // now, or the page stays hidden (blank) until the app comes back to the
        // foreground. Tabs re-derive visibility from their back-stack changes.
        if (parentFragment is WebSheetFragment) host.visibilityChanged()
    }

    /** P3-1 round 4: Back out of TalkBack's reach while the page's frame holds input focus; a tap still works. */
    private fun hideBack(hidden: Boolean) {
        val toolbar = toolbar ?: return
        val back = (0 until toolbar.childCount).map(toolbar::getChildAt)
            .firstOrNull { it is ImageButton && it.contentDescription == toolbar.navigationContentDescription } ?: return
        back.importantForAccessibility = if (hidden) View.IMPORTANT_FOR_ACCESSIBILITY_NO else View.IMPORTANT_FOR_ACCESSIBILITY_AUTO
    }

    fun showTitle(title: String?) {
        toolbar?.title = title ?: host.titleFor(args.getString(ARG_TITLE_KEY))
    }

    /** P1-4c: the page answered `refresh`. */
    fun refreshDone() = pullRefresh?.done()

    override fun onDestroyView() {
        pullRefresh?.release() // P1-4c
        pullRefresh = null
        host.detachPage(this)
        toolbar = null
        content = null
        page = null
        shownOnce = false
        super.onDestroyView()
    }

    override fun onDestroy() {
        if (isRemoving) host.screenRemoved(this)
        super.onDestroy()
    }

    companion object {
        private const val ARG_ID = "id"
        private const val ARG_URL = "url"
        private const val ARG_SCROLL = "scroll"
        private const val ARG_TITLE_KEY = "title_key"
        private const val ARG_ROOT = "root"
        private const val ARG_FULLSCREEN = "fullscreen"

        fun idIn(arguments: Bundle): String? = arguments.getString(ARG_ID)

        fun create(url: String, titleKey: String?, root: Boolean = false, fullscreen: Boolean = false) =
            WebScreenFragment().apply {
                arguments = Bundle().apply {
                    putString(ARG_ID, UUID.randomUUID().toString())
                    putString(ARG_URL, url)
                    putString(ARG_TITLE_KEY, titleKey)
                    putBoolean(ARG_ROOT, root)
                    putBoolean(ARG_FULLSCREEN, fullscreen)
                }
            }
    }
}

/** One tab: its child FragmentManager's back stack is the tab's stack of screens. */
class TabFragment : Fragment() {
    val tabId: String get() = requireArguments().getString(ARG_TAB)!!
    private val host get() = requireActivity() as ScreenHost
    private val stackListener = object : FragmentManager.OnBackStackChangedListener {
        override fun onBackStackChanged() = stackChanged()

        override fun onBackStackChangeCommitted(fragment: Fragment, pop: Boolean) = stackChanged()
    }

    /**
     * The shell re-derives who owns back from [depth]. With predictive back a pop
     * can report before the count settles, which left back with the system at a
     * tab root (the next back closed the app), so check again on the next frame.
     */
    private fun stackChanged() {
        host.visibilityChanged()
        view?.post { if (isAdded) host.visibilityChanged() }
    }

    val depth: Int get() = childFragmentManager.backStackEntryCount

    val top: Fragment? get() = childFragmentManager.fragments.lastOrNull { !it.isRemoving }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View =
        FrameLayout(inflater.context).apply { id = R.id.tab_stack }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        childFragmentManager.addOnBackStackChangedListener(stackListener)
        if (childFragmentManager.fragments.isEmpty()) {
            childFragmentManager.commitNow { add(R.id.tab_stack, host.rootFor(tabId)) }
        }
    }

    override fun onDestroyView() {
        childFragmentManager.removeOnBackStackChangedListener(stackListener)
        super.onDestroyView()
    }

    /**
     * QA bug D: a commit runs later, so an earlier push or a pop still queued
     * (replaceRoot's popToRoot) runs first; then every screen still showing
     * goes under the new one ([coveredByPush]), not only the one read as the
     * top. Reading the top first left two screens showing in one tab.
     */
    fun push(screen: Fragment) {
        val fm = childFragmentManager
        try {
            fm.executePendingTransactions()
        } catch (e: IllegalStateException) {
            // Inside a running transaction: what is queued runs after it, and the hide below still covers the stack.
        }
        val below = coveredByPush(fm.fragments, Fragment::isHidden, Fragment::isRemoving)
        fm.commit {
            setReorderingAllowed(true)
            // P3-1: with animations off, the screen shows in place; the pop keeps what the push recorded.
            Motion.screenAnimations(Motion.reduced(requireContext()))?.let { (enter, exit, popEnter, popExit) ->
                setCustomAnimations(enter, exit, popEnter, popExit)
            }
            below.forEach { hide(it) }
            add(R.id.tab_stack, screen)
            addToBackStack(null)
        }
    }

    fun popToRoot() {
        val fm = childFragmentManager
        if (fm.backStackEntryCount > 0) fm.popBackStack(fm.getBackStackEntryAt(0).id, FragmentManager.POP_BACK_STACK_INCLUSIVE)
    }

    companion object {
        private const val ARG_TAB = "tab"

        fun create(tab: String) = TabFragment().apply { arguments = Bundle().apply { putString(ARG_TAB, tab) } }
    }
}

enum class SheetBack { CLOSE_OVERLAY, DISMISS }

fun sheetBack(overlayOpen: Boolean): SheetBack = if (overlayOpen) SheetBack.CLOSE_OVERLAY else SheetBack.DISMISS

/** The `modal` presentation: one web screen in a bottom sheet over the current screen. */
class WebSheetFragment : BottomSheetDialogFragment() {
    private val host get() = requireActivity() as ScreenHost

    val screen: WebScreenFragment? get() = childFragmentManager.findFragmentById(R.id.sheet_stack) as? WebScreenFragment

    /** The child's id, from this sheet's own arguments: still there after the child is destroyed. */
    private val screenId: String? get() = requireArguments().getBundle(ARG_SCREEN)?.let(WebScreenFragment::idIn)

    override fun onCreateDialog(savedInstanceState: Bundle?): Dialog = super.onCreateDialog(savedInstanceState).also { dialog ->
        (dialog as ComponentDialog).onBackPressedDispatcher.addCallback(this) { back() }
    }

    /** Back in the sheet: closes the page's open overlay first, else dismisses the sheet; the tab stack never moves. */
    fun back() {
        val page = screen?.page
        if (sheetBack(page?.overlayOpen == true) == SheetBack.CLOSE_OVERLAY && page?.emit("back") == true) return
        dismiss()
    }

    /**
     * Material's own predictive back on the sheet window outranks the dialog's
     * dispatcher and always dismisses, so it is off while an overlay is open.
     */
    fun overlayChanged() {
        isCancelable = screen?.page?.overlayOpen != true
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View =
        FrameLayout(inflater.context).apply {
            id = R.id.sheet_stack
            minimumHeight = resources.displayMetrics.heightPixels / 2
        }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        if (screen == null) {
            // Read the sheet's own arguments first: inside apply, requireArguments() would be the new child's (none yet).
            val screenArgs = requireArguments().getBundle(ARG_SCREEN)
            val child = WebScreenFragment().apply { arguments = screenArgs }
            childFragmentManager.commitNow { add(R.id.sheet_stack, child) }
        }
        // The child's view and page come after this (WebScreenFragment.showPage asks again); this hides the page beneath now.
        host.visibilityChanged()
    }

    override fun onDestroyView() {
        super.onDestroyView()
        host.visibilityChanged()
    }

    override fun onDestroy() {
        // A child is not itself removing when its parent is, and it is destroyed first, so the sheet releases its page by id.
        if (isRemoving) screenId?.let { host.screenRemoved(it) }
        super.onDestroy()
    }

    companion object {
        const val TAG = "sheet"
        private const val ARG_SCREEN = "screen"

        fun create(screen: WebScreenFragment) = WebSheetFragment().apply {
            arguments = Bundle().apply { putBundle(ARG_SCREEN, screen.requireArguments()) }
        }
    }
}
