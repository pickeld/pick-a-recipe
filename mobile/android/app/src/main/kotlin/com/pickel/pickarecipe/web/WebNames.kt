package com.pickel.pickarecipe.web

import android.content.Context
import android.os.Build
import android.os.Bundle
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
        text = info.text?.toString(),
        contentDescription = info.contentDescription?.toString(),
        hint = info.hintText?.toString(),
        tooltip = info.tooltipText?.toString(),
        supplemental = info.supplementalDescription?.toString(),
    ) ?: return
    when (fix.field) {
        WebNames.Field.Tooltip -> info.tooltipText = fix.value
        WebNames.Field.ContentDescription -> info.contentDescription = fix.value
    }
}

/** Where a web node's supplemental name goes so TalkBack speaks it. Pure, for tests. */
internal object WebNames {
    enum class Field { Tooltip, ContentDescription }

    data class Fix(val field: Field, val value: String)

    private const val EDIT_TEXT = "android.widget.EditText"
    private val spaces = Regex("\\s+")

    fun fix(
        className: String?,
        text: String?,
        contentDescription: String?,
        hint: String?,
        tooltip: String?,
        supplemental: String?,
    ): Fix? {
        val name = supplemental?.replace(spaces, " ")?.trim().orEmpty()
        if (name.isEmpty()) return null
        val key = normalize(name)
        // Already spoken: a TalkBack that reads the field itself, or a name that equals the value or placeholder.
        if (listOf(text, contentDescription, hint, tooltip).any { normalize(it).contains(key) }) return null
        return when {
            className == EDIT_TEXT -> if (tooltip.isNullOrBlank()) Fix(Field.Tooltip, name) else null
            contentDescription.isNullOrBlank() -> Fix(Field.ContentDescription, name)
            else -> null
        }
    }

    private fun normalize(value: String?): String =
        value.orEmpty().replace(spaces, " ").trim().lowercase(Locale.ROOT)
}
