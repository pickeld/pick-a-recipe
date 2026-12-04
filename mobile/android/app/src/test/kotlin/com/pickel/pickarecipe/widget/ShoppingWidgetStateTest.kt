package com.pickel.pickarecipe.widget

import com.pickel.pickarecipe.shopping.QueuedToggle
import com.pickel.pickarecipe.shopping.ShoppingGroup
import com.pickel.pickarecipe.shopping.ShoppingItem
import com.pickel.pickarecipe.shopping.ShoppingList
import com.pickel.pickarecipe.shopping.StoredShopping
import com.pickel.pickarecipe.shopping.withToggles
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ShoppingWidgetStateTest {
    private val list = ShoppingList(
        listId = 1,
        groups = listOf(
            ShoppingGroup("produce", listOf(ShoppingItem(1, "tomatoes", 2.5, "kg"), ShoppingItem(2, "basil"))),
            ShoppingGroup("dairy", listOf(ShoppingItem(3, "milk", 1.0, "l"))),
        ),
        checked = listOf(ShoppingItem(4, "flour", 500.0, "g", checked = true)),
        excluded = listOf(ShoppingItem(5, "salt", excluded = true)),
        aisles = listOf("produce", "dairy"),
    )

    @Test
    fun signedOutShowsNoListData() {
        assertEquals(ShoppingWidgetState.SignedOut, shoppingWidgetState(signedIn = false, list))
        assertEquals(ShoppingWidgetState.SignedOut, shoppingWidgetState(signedIn = false, null))
    }

    @Test
    fun signedInWithoutACopyIsNotLoaded() {
        assertEquals(ShoppingWidgetState.NotLoaded, shoppingWidgetState(signedIn = true, null))
    }

    @Test
    fun openItemsFirstThenCheckedAndNoExcluded() {
        val state = shoppingWidgetState(signedIn = true, list) as ShoppingWidgetState.Items
        assertEquals(
            listOf(
                ShoppingRow(1, "2.5 kg tomatoes", false),
                ShoppingRow(2, "basil", false),
                ShoppingRow(3, "1 l milk", false),
                ShoppingRow(4, "500 g flour", true),
            ),
            state.rows,
        )
        assertEquals(3, state.toBuy)
    }

    @Test
    fun queuedCheckOffsShowAsTheUserLeftThem() {
        val shown = list.withToggles(listOf(QueuedToggle(1, true, "2026-12-03T10:00:00Z"), QueuedToggle(4, false, "2026-12-03T10:00:01Z")))
        val state = shoppingWidgetState(signedIn = true, shown) as ShoppingWidgetState.Items
        // Unknown aisles ("other") come after the listed ones.
        assertEquals(listOf(2L, 3L, 4L, 1L), state.rows.map { it.id })
        assertEquals(listOf(false, false, false, true), state.rows.map { it.checked })
        assertEquals(3, state.toBuy)
    }

    @Test
    fun onlyExcludedItemsIsEmpty() {
        val nothing = list.copy(groups = emptyList(), checked = emptyList())
        assertEquals(ShoppingWidgetState.Empty, shoppingWidgetState(signedIn = true, nothing))
    }

    @Test
    fun rowsAreCappedButTheCountIsNot() {
        val many = ShoppingList(1, listOf(ShoppingGroup("other", (1L..100L).map { ShoppingItem(it, "item $it") })), emptyList(), emptyList())
        val state = shoppingWidgetState(signedIn = true, many) as ShoppingWidgetState.Items
        assertEquals(MAX_SHOPPING_ROWS, state.rows.size)
        assertEquals(100, state.toBuy)
    }

    @Test
    fun anotherAccountsCopyIsNotShown() {
        val stored = StoredShopping("https://a.example", accountId = "acct-a", fetchedAtMillis = 0, list = list)
        assertNull(shownFor(stored, "acct-b"))
        assertEquals(ShoppingWidgetState.NotLoaded, shoppingWidgetState(signedIn = true, shownFor(stored, "acct-b")))
        assertEquals(stored.shown, shownFor(stored, "acct-a"))
        // Without both ids (a server older than P2-12) the store's own verified check decides.
        assertEquals(stored.shown, shownFor(stored, null))
        assertEquals(stored.shown, shownFor(stored.copy(accountId = null), "acct-b"))
        assertNull(shownFor(null, "acct-a"))
    }
}
