// P1-0 navigator spike only; never merged. Scenario: app_relaunch.
package com.pickarecipe.spike.hotwire

import android.annotation.SuppressLint
import android.content.Context
import org.json.JSONArray

/** The selected tab and each tab's stack of URLs, kept across process death. */
@SuppressLint("ApplySharedPref")
class NavState(context: Context) {
    private val prefs = context.getSharedPreferences("par_nav_state", Context.MODE_PRIVATE)

    // commit(), not apply(): the harness force-stops the app two seconds after the last change.
    fun saveSelected(tab: SpikeTab) {
        prefs.edit().putString(KEY_SELECTED, tab.id).commit()
    }

    fun saveStack(tab: SpikeTab, urls: List<String>) {
        prefs.edit().putString(KEY_STACK + tab.id, JSONArray(urls).toString()).commit()
    }

    fun clear() {
        prefs.edit().clear().commit()
    }

    fun selected(): SpikeTab? = SpikeTab.byId(prefs.getString(KEY_SELECTED, null))

    fun stack(tab: SpikeTab): List<String> {
        val raw = prefs.getString(KEY_STACK + tab.id, null) ?: return emptyList()
        val array = runCatching { JSONArray(raw) }.getOrNull() ?: return emptyList()
        return (0 until array.length()).mapNotNull { array.optString(it).takeIf(String::isNotEmpty) }
    }

    private companion object {
        const val KEY_SELECTED = "selected"
        const val KEY_STACK = "stack."
    }
}
