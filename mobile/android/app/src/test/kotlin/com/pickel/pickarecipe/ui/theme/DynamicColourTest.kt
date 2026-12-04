package com.pickel.pickarecipe.ui.theme

import android.content.SharedPreferences
import org.junit.Assert.assertEquals
import org.junit.Test

class DynamicColourTest {
    @Test
    fun usesWallpaperColoursOnlyFromApi31WithTheOptionOn() {
        assertEquals(listOf(false, false, true, true), listOf(29, 30, 31, 36).map { usesDynamicColour(it, enabled = true, available = true) })
        assertEquals(listOf(false, false, false, false), listOf(29, 30, 31, 36).map { usesDynamicColour(it, enabled = false, available = true) })
    }

    @Test
    fun followsMaterialsAvailabilitySoTheXmlViewsAndComposeAgree() {
        // An API 31-32 maker outside Material's allowlist: the XML overlay is skipped, so Compose skips it too.
        assertEquals(listOf(false, false), listOf(31, 32).map { usesDynamicColour(it, enabled = true, available = false) })
    }

    @Test
    fun theOptionDefaultsToOnAndKeepsTheChoice() {
        val prefs = MapPrefs()
        val store = DynamicColourStore(prefs)
        assertEquals(true, store.enabled)
        store.enabled = false
        assertEquals(false, DynamicColourStore(prefs).enabled)
        store.enabled = true
        assertEquals(true, DynamicColourStore(prefs).enabled)
    }

    /** Only what the store uses: booleans. */
    private class MapPrefs : SharedPreferences {
        val values = mutableMapOf<String, Any?>()

        override fun getBoolean(key: String, defValue: Boolean) = values[key] as? Boolean ?: defValue
        override fun contains(key: String) = key in values
        override fun getAll(): MutableMap<String, *> = values
        override fun getString(key: String, defValue: String?) = values[key] as? String ?: defValue
        override fun getStringSet(key: String, defValues: MutableSet<String>?) = defValues
        override fun getInt(key: String, defValue: Int) = defValue
        override fun getLong(key: String, defValue: Long) = defValue
        override fun getFloat(key: String, defValue: Float) = defValue
        override fun registerOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) = Unit
        override fun unregisterOnSharedPreferenceChangeListener(listener: SharedPreferences.OnSharedPreferenceChangeListener) = Unit
        override fun edit(): SharedPreferences.Editor = Editor()

        inner class Editor : SharedPreferences.Editor {
            private val pending = mutableMapOf<String, Any?>()

            override fun putBoolean(key: String, value: Boolean) = apply { pending[key] = value }
            override fun putString(key: String, value: String?) = apply { pending[key] = value }
            override fun putStringSet(key: String, values: MutableSet<String>?) = apply { pending[key] = values }
            override fun putInt(key: String, value: Int) = apply { pending[key] = value }
            override fun putLong(key: String, value: Long) = apply { pending[key] = value }
            override fun putFloat(key: String, value: Float) = apply { pending[key] = value }
            override fun remove(key: String) = apply { pending[key] = null }
            override fun clear() = apply { values.clear() }
            override fun commit(): Boolean {
                apply()
                return true
            }
            override fun apply() {
                values.putAll(pending)
            }
        }
    }
}
