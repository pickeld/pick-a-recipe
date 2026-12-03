package com.pickel.pickarecipe.shopping

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.Json

/** Unknown keys are ignored: the server may add keys (contracts/fixtures/shopping.v1.json). */
internal val shoppingJson = Json {
    ignoreUnknownKeys = true
    explicitNulls = false
}

@Serializable
data class ShoppingSource(val name: String = "")

/** One row of `GET /api/kitchen/shopping`; only the fields the offline screen shows or edits. */
@Serializable
data class ShoppingItem(
    val id: Long,
    val food: String,
    val quantity: Double? = null,
    val unit: String = "",
    val aisle: String = "other",
    val checked: Boolean = false,
    val excluded: Boolean = false,
    val note: String = "",
    val sources: List<ShoppingSource> = emptyList(),
)

@Serializable
data class ShoppingGroup(val aisle: String, val items: List<ShoppingItem>)

/**
 * The reply as the web shows it: open items by aisle, in [aisles] order, then
 * the checked ones, then those the user already has.
 */
@Serializable
data class ShoppingList(
    @SerialName("list_id") val listId: Long,
    val groups: List<ShoppingGroup>,
    val checked: List<ShoppingItem>,
    val excluded: List<ShoppingItem>,
    val aisles: List<String> = emptyList(),
)

/** Null for anything that isn't a shopping reply. */
fun parseShoppingList(text: String): ShoppingList? = try {
    shoppingJson.decodeFromString(ShoppingList.serializer(), text)
} catch (e: SerializationException) {
    null
} catch (e: IllegalArgumentException) {
    null
}

/**
 * [toggles] applied, then regrouped as the web's `regroup` does: open items by
 * aisle in [ShoppingList.aisles] order (unknown aisles last), then checked,
 * then excluded, each keeping the reply's order.
 */
fun ShoppingList.withToggles(toggles: List<QueuedToggle>): ShoppingList {
    if (toggles.isEmpty()) return this
    val wanted = toggles.associate { it.id to it.checked }
    val items = (groups.flatMap { it.items } + checked + excluded).map { item ->
        wanted[item.id]?.let { item.copy(checked = it) } ?: item
    }
    val order = aisles.withIndex().associate { it.value to it.index }
    val open = items.filter { !it.checked && !it.excluded }.groupBy { it.aisle }
    return copy(
        groups = open.entries.sortedBy { order[it.key] ?: order.size }.map { ShoppingGroup(it.key, it.value) },
        checked = items.filter { it.checked && !it.excluded },
        excluded = items.filter { it.excluded },
    )
}
