package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.shopping.ShoppingList
import com.pickel.pickarecipe.shopping.StoredShopping
import com.pickel.pickarecipe.shopping.amountText

/** What the shopping widget shows; built by [shoppingWidgetState] alone, so it is tested without a widget. */
sealed interface ShoppingWidgetState {
    /** Nobody is signed in on the selected server: no list data at all. */
    data object SignedOut : ShoppingWidgetState

    /** Signed in, but no offline copy of the list is on this device yet. */
    data object NotLoaded : ShoppingWidgetState

    data object Empty : ShoppingWidgetState

    /** Open items first, in the list's aisle order, then the checked ones. [toBuy] counts the open items. */
    data class Items(val rows: List<ShoppingRow>, val toBuy: Int) : ShoppingWidgetState
}

data class ShoppingRow(val id: Long, val label: String, val checked: Boolean)

/** At most this many rows: the widget is a glance, the app has the rest. */
internal const val MAX_SHOPPING_ROWS = 60

/**
 * [list] as the widget shows it, for a session that is [signedIn]. Items the user already has
 * (excluded) are left out: there is nothing to check off. The label reads as the offline
 * screen's: amount, then food.
 */
fun shoppingWidgetState(signedIn: Boolean, list: ShoppingList?): ShoppingWidgetState {
    if (!signedIn) return ShoppingWidgetState.SignedOut
    list ?: return ShoppingWidgetState.NotLoaded
    val open = list.groups.flatMap { it.items }.filter { !it.checked && !it.excluded }
    val done = list.checked.filter { !it.excluded }
    if (open.isEmpty() && done.isEmpty()) return ShoppingWidgetState.Empty
    val rows = (open + done).take(MAX_SHOPPING_ROWS).map { item ->
        ShoppingRow(item.id, listOfNotNull(amountText(item.quantity, item.unit), item.food).joinToString(" "), item.checked)
    }
    return ShoppingWidgetState.Items(rows, open.size)
}

/**
 * The copy [stored] as the widget may show it to [account]: none when both ids are known and
 * differ. A sign-in over a held session keeps the old copy verified until the next sync drops
 * it, so the server check alone would show one account's list to another.
 */
fun shownFor(stored: StoredShopping?, account: String?): ShoppingList? {
    stored ?: return null
    if (account != null && stored.accountId != null && account != stored.accountId) return null
    return stored.shown
}
