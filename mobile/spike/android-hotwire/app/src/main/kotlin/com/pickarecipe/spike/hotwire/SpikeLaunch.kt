// P1-0 navigator spike only; never merged. Contract: mobile/spike/README.md ("Launch").
package com.pickarecipe.spike.hotwire

import android.content.Intent
import dev.hotwire.core.security.Origin
import dev.hotwire.core.security.OriginTrustPolicy

/** The harness launch extras. Anything invalid falls back to the spike defaults. */
data class SpikeLaunch(
    /** The trusted origin as `addWebMessageListener` takes it, for example `http://10.0.2.2:5006`. */
    val server: String,
    val locale: String,
    val pool: String,
    val startPath: String?,
    val harness: Boolean,
    /** par.fresh: start at the tab roots and forget the saved stacks; only a relaunch check leaves it off. */
    val fresh: Boolean,
) {
    val rtl get() = locale == "he"

    fun url(path: String) = server + path

    companion object {
        const val EXTRA_SERVER = "par.server"
        const val EXTRA_LOCALE = "par.locale"
        const val EXTRA_POOL = "par.pool"
        const val EXTRA_START_PATH = "par.start_path"
        const val EXTRA_HARNESS = "par.harness"
        const val EXTRA_FRESH = "par.fresh"
        const val DEFAULT_SERVER = "http://10.0.2.2:5006"

        fun from(intent: Intent?): SpikeLaunch {
            val requested = intent?.getStringExtra(EXTRA_SERVER)
            val rule = requested?.let(ParProtocol::originRule) ?: ParProtocol.originRule(DEFAULT_SERVER)!!
            val startPath = intent?.getStringExtra(EXTRA_START_PATH)
                ?.takeIf { it.startsWith("/") && !it.startsWith("//") && !ParProtocol.isNeverInWebView(ParProtocol.pathOf(it)) }
            val harness = intent != null && (intent.getBooleanExtra(EXTRA_HARNESS, false) || intent.getStringExtra(EXTRA_HARNESS) == "true")
            return SpikeLaunch(
                server = rule,
                locale = intent?.getStringExtra(EXTRA_LOCALE).takeIf { it == "he" } ?: "en",
                // A has no standby WebView and ignores par.pool.
                pool = "n/a",
                startPath = startPath,
                harness = harness,
                fresh = intent != null && intent.getBooleanExtra(EXTRA_FRESH, false),
            )
        }
    }
}

enum class SpikeTab(val id: String, val root: String, val hostId: Int, val titleRes: Int, val iconRes: Int, val resName: String) {
    EXTRACT("extract", "/", R.id.par_nav_extract, R.string.par_tab_extract, R.drawable.ic_tab_extract, "par_tab_extract"),
    LIBRARY("library", "/library", R.id.par_nav_library, R.string.par_tab_library, R.drawable.ic_tab_library, "par_tab_library"),
    PLANNER("planner", "/planner", R.id.par_nav_planner, R.string.par_tab_planner, R.drawable.ic_tab_planner, "par_tab_planner"),
    SHOPPING("shopping", "/shopping", R.id.par_nav_shopping, R.string.par_tab_shopping, R.drawable.ic_tab_shopping, "par_tab_shopping");

    companion object {
        fun byId(id: String?) = entries.firstOrNull { it.id == id }
        fun byHostId(hostId: Int) = entries.firstOrNull { it.hostId == hostId }
    }
}

/** Trusts exactly the launch's server origin, for navigation and native access alike. */
object SpikeTrustPolicy : OriginTrustPolicy() {
    @Volatile
    var origin: Origin? = null

    override fun isTrustedForNavigation(origin: Origin) = origin == this.origin

    override fun isTrustedForNativeAccess(origin: Origin) = origin == this.origin
}
