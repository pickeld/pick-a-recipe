package com.pickel.pickarecipe.bridge.handlers

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.put

/** `alert.confirm`, as `contracts/bridge-contract.json` gives it. */
data class ConfirmSpec(
    val title: String,
    val message: String?,
    val confirmLabel: String,
    val cancelLabel: String,
    val destructive: Boolean,
) {
    companion object {
        fun parse(data: JsonObject): ConfirmSpec? = ConfirmSpec(
            title = data.text("title") ?: return null,
            message = data.text("message")?.takeIf { it.isNotEmpty() },
            confirmLabel = data.text("confirmLabel") ?: return null,
            cancelLabel = data.text("cancelLabel") ?: return null,
            destructive = data.flag("destructive") ?: return null,
        )

        /** True only for an explicit confirmation; a dismissal answers false. */
        fun reply(confirmed: Boolean): JsonObject = buildJsonObject { put("confirmed", confirmed) }
    }
}

/**
 * One row of a native menu or select. [checked] null shows no check state at
 * all; [submenu] rows open a further menu on the web side once chosen.
 */
data class ChoiceRow(
    val key: String,
    val label: String,
    val section: Int = 0,
    val destructive: Boolean = false,
    val disabled: Boolean = false,
    val checked: Boolean? = null,
    val submenu: Boolean = false,
)

/**
 * `menu.show` and `select.show` as one list: [replyKey] names the field the
 * chosen row's key goes back in (`id` or `value`), null when dismissed.
 */
data class ChoiceSpec(val title: String?, val rows: List<ChoiceRow>, val replyKey: String) {
    /** True before each row that starts a new section, so the sheet can draw a divider there. */
    fun startsSection(index: Int): Boolean = index > 0 && rows[index].section != rows[index - 1].section

    /** A disabled or unknown key is a dismissal. */
    fun reply(chosen: String?): JsonObject {
        val row = rows.firstOrNull { it.key == chosen && !it.disabled }
        return buildJsonObject { put(replyKey, row?.key?.let(::JsonPrimitive) ?: JsonNull) }
    }

    companion object {
        fun menu(data: JsonObject): ChoiceSpec? {
            val items = (data["items"] as? JsonArray)?.takeIf { it.isNotEmpty() } ?: return null
            val rows = items.map { element ->
                val item = element as? JsonObject ?: return null
                ChoiceRow(
                    key = item.text("id") ?: return null,
                    label = item.text("label") ?: return null,
                    section = item.whole("section") ?: return null,
                    destructive = item.flag("destructive") ?: false,
                    disabled = item.flag("disabled") ?: false,
                    checked = item.flag("checked"),
                    submenu = item.flag("submenu") ?: false,
                )
            }
            return ChoiceSpec(data.text("title")?.takeIf { it.isNotEmpty() }, rows, "id")
        }

        fun select(data: JsonObject): ChoiceSpec? {
            val options = (data["options"] as? JsonArray)?.takeIf { it.isNotEmpty() } ?: return null
            val selected = data.text("value")
            val rows = options.map { element ->
                val option = element as? JsonObject ?: return null
                val value = option.text("value") ?: return null
                ChoiceRow(
                    key = value,
                    label = option.text("label") ?: return null,
                    disabled = option.flag("disabled") ?: false,
                    checked = value == selected,
                )
            }
            return ChoiceSpec(data.text("title")?.takeIf { it.isNotEmpty() }, rows, "value")
        }
    }
}

private fun JsonObject.primitive(key: String): JsonPrimitive? = this[key] as? JsonPrimitive

internal fun JsonObject.text(key: String): String? = primitive(key)?.takeIf { it.isString }?.content

internal fun JsonObject.flag(key: String): Boolean? = primitive(key)?.takeUnless { it.isString }?.booleanOrNull

private fun JsonObject.whole(key: String): Int? =
    primitive(key)?.takeUnless { it.isString }?.doubleOrNull?.takeIf { it == Math.floor(it) && it in 0.0..Int.MAX_VALUE.toDouble() }?.toInt()
