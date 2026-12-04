package com.pickel.pickarecipe.web

import android.content.Context
import android.os.Build
import android.os.Bundle
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityNodeProvider
import android.webkit.WebView
import androidx.annotation.RequiresApi
import java.util.Locale

/**
 * Since M151 Chromium moves a web field's accessible name (`<label>`, `aria-labelledby`, and `aria-label` on
 * textboxes, progress bars and some buttons) into [AccessibilityNodeInfo.getSupplementalDescription] (API 36).
 * TalkBack 16 does not speak that field, so a filled text field reads only its value. On API 36+ this copies the
 * name back into a field TalkBack does speak; below API 36 the WebView is untouched.
 */
internal class NamedWebView(context: Context) : WebView(context) {
    private var wrapped: Pair<AccessibilityNodeProvider, AccessibilityNodeProvider>? = null

    /**
     * P3-1 round 4: the WebView's own focus event, sent as it takes input focus, has TalkBack read it as
     * "Webview" (before or instead of the focused h1, or after a tap). Chromium reports the focused web
     * element itself, through the parent, never through this method, so only the host's event is dropped.
     */
    override fun sendAccessibilityEvent(eventType: Int) {
        if (eventType != AccessibilityEvent.TYPE_VIEW_FOCUSED) super.sendAccessibilityEvent(eventType)
    }

    override fun getAccessibilityNodeProvider(): AccessibilityNodeProvider? {
        val original = super.getAccessibilityNodeProvider()
        if (original == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.BAKLAVA) return original
        wrapped?.let { (from, to) -> if (from === original) return to }
        return NamedNodeProvider(original).also { wrapped = original to it }
    }
}

@RequiresApi(Build.VERSION_CODES.BAKLAVA)
private class NamedNodeProvider(private val original: AccessibilityNodeProvider) : AccessibilityNodeProvider() {
    override fun createAccessibilityNodeInfo(virtualViewId: Int): AccessibilityNodeInfo? =
        original.createAccessibilityNodeInfo(virtualViewId)?.also(::restoreName)

    override fun findAccessibilityNodeInfosByText(text: String, virtualViewId: Int): MutableList<AccessibilityNodeInfo>? =
        original.findAccessibilityNodeInfosByText(text, virtualViewId)?.onEach(::restoreName)

    override fun findFocus(focus: Int): AccessibilityNodeInfo? = original.findFocus(focus)?.also(::restoreName)

    override fun performAction(virtualViewId: Int, action: Int, arguments: Bundle?): Boolean =
        original.performAction(virtualViewId, action, arguments)

    override fun addExtraDataToAccessibilityNodeInfo(
        virtualViewId: Int,
        info: AccessibilityNodeInfo,
        extraDataKey: String,
        arguments: Bundle?,
    ) = original.addExtraDataToAccessibilityNodeInfo(virtualViewId, info, extraDataKey, arguments)
}

@RequiresApi(Build.VERSION_CODES.BAKLAVA)
private fun restoreName(info: AccessibilityNodeInfo) {
    val fix = WebNames.fix(
        className = info.className?.toString(),
        editable = info.isEditable,
        text = info.text?.toString(),
        contentDescription = info.contentDescription?.toString(),
        hint = info.hintText?.toString(),
        tooltip = info.tooltipText?.toString(),
        supplemental = info.supplementalDescription?.toString(),
    ) ?: return
    when (fix.field) {
        WebNames.Field.Tooltip -> info.tooltipText = fix.value
        WebNames.Field.Hint -> info.hintText = fix.value
        WebNames.Field.ContentDescription -> info.contentDescription = fix.value
    }
}

/** Where a web node's supplemental name goes so TalkBack speaks it. Pure, for tests. */
internal object WebNames {
    enum class Field { Tooltip, Hint, ContentDescription }

    data class Fix(val field: Field, val value: String)

    private const val EDIT_TEXT = "android.widget.EditText"
    private val spaces = Regex("\\s+")

    fun fix(
        className: String?,
        editable: Boolean = false,
        text: String?,
        contentDescription: String?,
        hint: String?,
        tooltip: String?,
        supplemental: String?,
    ): Fix? {
        val name = supplemental?.replace(spaces, " ")?.trim().orEmpty()
        if (name.isEmpty()) return null
        val key = normalize(name)
        val textField = editable || className == EDIT_TEXT
        // Already spoken: a TalkBack that reads the field itself, or a name that equals the placeholder or value.
        // A text field's value is what the user typed, so only an exact match counts there ("search soup" in a
        // field named "Search" still needs its name).
        val typed = normalize(text)
        if (if (textField) typed == key else hasWords(typed, key)) return null
        if (listOf(contentDescription, hint, tooltip).any { hasWords(normalize(it), key) }) return null
        return when {
            // P3-1: TalkBack 16 reads an empty field with no hint as "Edit box" and skips its tooltip, so the
            // name is the hint there. A field filled later gets fresh node info, and the tooltip then.
            textField && typed.isEmpty() && hint.isNullOrBlank() -> Fix(Field.Hint, name)
            // Never a content description here: TalkBack would read it instead of what the user typed.
            textField -> Fix(Field.Tooltip, join(name, tooltip))
            // TalkBack reads a content description instead of the text, so keep the text (a picker's choice,
            // a progress bar's value text) after the name.
            contentDescription.isNullOrBlank() -> Fix(Field.ContentDescription, join(name, text))
            else -> null
        }
    }

    private fun join(name: String, rest: String?): String {
        val tail = rest?.replace(spaces, " ")?.trim().orEmpty()
        return if (tail.isEmpty()) name else "$name, $tail"
    }

    /** [key] appears in [value] as whole words: "name" is in "your name" but not in "rename". */
    private fun hasWords(value: String, key: String): Boolean {
        var from = value.indexOf(key)
        while (from >= 0) {
            val end = from + key.length
            if ((from == 0 || !value[from - 1].isLetterOrDigit()) && (end == value.length || !value[end].isLetterOrDigit())) {
                return true
            }
            from = value.indexOf(key, from + 1)
        }
        return false
    }

    private fun normalize(value: String?): String =
        value.orEmpty().replace(spaces, " ").trim().lowercase(Locale.ROOT)
}
