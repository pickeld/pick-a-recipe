package com.pickel.pickarecipe.widget

import androidx.glance.appwidget.action.actionRunCallback
import androidx.glance.appwidget.testing.unit.isChecked
import androidx.glance.appwidget.testing.unit.isNotChecked
import androidx.glance.appwidget.testing.unit.runGlanceAppWidgetUnitTest
import androidx.glance.testing.unit.hasText
import com.pickel.pickarecipe.R
import org.junit.Test

class ShoppingWidgetContentTest {
    private val text: WidgetText = { res, args ->
        when (res) {
            R.string.widget_signed_out -> "Sign in to see your list"
            R.string.widget_shopping_title -> "Shopping list"
            R.string.widget_shopping_to_buy -> "${args[0]} to buy"
            else -> "res:$res"
        }
    }
    private val tap = actionRunCallback<ToggleShoppingItem>()

    @Test
    fun signedOutShowsOnlyTheSignInPrompt() = runGlanceAppWidgetUnitTest {
        provideComposable { ShoppingContent(ShoppingWidgetState.SignedOut, tap, text) }
        onNode(hasText("Sign in to see your list")).assertExists()
        onNode(hasText("Shopping list")).assertExists()
        onAllNodes(hasText("0 to buy")).assertCountEquals(0)
    }

    @Test
    fun itemsShowTheirCheckedStateAndTheCount() = runGlanceAppWidgetUnitTest {
        val state = ShoppingWidgetState.Items(listOf(ShoppingRow(1, "2 kg tomatoes", false), ShoppingRow(2, "flour", true)), toBuy = 1)
        provideComposable { ShoppingContent(state, tap, text) }
        onNode(hasText("1 to buy")).assertExists()
        onNode(hasText("2 kg tomatoes")).assert(isNotChecked())
        onNode(hasText("flour")).assert(isChecked())
    }
}
