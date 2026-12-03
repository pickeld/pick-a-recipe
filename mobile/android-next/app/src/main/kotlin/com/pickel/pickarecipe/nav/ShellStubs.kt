package com.pickel.pickarecipe.nav

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import androidx.fragment.app.Fragment
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.button.MaterialButton
import com.pickel.pickarecipe.R

/** Loads every screen directly with the WebView's own cookies; P1-2's SessionManager replaces it. */
object DirectWebSessionGate : WebSessionGate {
    override suspend fun prepareFirstLoad(server: String, next: String): FirstLoad? = null
    override fun classify(server: String, url: String): NavIntercept = NavIntercept.Proceed
    override suspend fun onAuthExpired(server: String, currentPath: String): FirstLoad? = null
}

/** What the navigator is built from, until P1-2 part 6's AppGraph owns it. */
object ShellGraph {
    var sessionGate: WebSessionGate = DirectWebSessionGate
    var moreScreens: MoreScreenFactory = MoreScreenFactory { PlaceholderMoreFragment() }
}

/**
 * The More tab's root until the native More screen lands. It finds its
 * [ShellHost] through the activity, so it survives being recreated.
 */
class PlaceholderMoreFragment : Fragment() {
    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val context = inflater.context
        val host = requireActivity() as ShellHost
        val list = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        list.addView(MaterialToolbar(context).apply { setTitle(R.string.nav_more) })
        val entries = listOf(
            R.string.nav_import to { host.openPath("/import") },
            R.string.nav_cook_log to { host.openPath("/cook-log") },
            R.string.nav_tasks to { host.openPath("/tasks") },
            R.string.nav_settings to { host.openPath("/settings") },
            R.string.startup_change_server to { host.changeServer() },
            R.string.nav_logout to { host.signOut() },
        )
        for ((label, action) in entries) {
            list.addView(
                MaterialButton(context, null, androidx.appcompat.R.attr.borderlessButtonStyle).apply {
                    setText(label)
                    textAlignment = View.TEXT_ALIGNMENT_VIEW_START
                    setOnClickListener { action() }
                },
            )
        }
        return list
    }
}
