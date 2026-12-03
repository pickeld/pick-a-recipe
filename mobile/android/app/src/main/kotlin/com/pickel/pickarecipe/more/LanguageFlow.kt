package com.pickel.pickarecipe.more

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import com.pickel.pickarecipe.locale.LanguageChoice

/** A language change waiting for the user's OK. */
sealed interface LanguageChange {
    /** The in-app picker's choice (API 29–32). */
    data class Apply(val choice: LanguageChoice) : LanguageChange

    /** The system's per-app language page (API 33+), which recreates the app on its own. */
    data object OpenSystemPage : LanguageChange
}

/**
 * P1-9: a language change recreates the activities and reloads every WebView, so edits that live
 * only in a page's state are lost. Every change waits for a confirm first; picking the language
 * already in use asks nothing and changes nothing.
 */
class LanguageFlow(
    val current: LanguageChoice,
    private val apply: (LanguageChoice) -> Unit,
    private val openSystemPage: () -> Unit,
) {
    /** The change the confirm dialog is showing, or null when none is. */
    var pending: LanguageChange? by mutableStateOf(null)
        private set

    fun picked(choice: LanguageChoice) {
        pending = if (choice == current) null else LanguageChange.Apply(choice)
    }

    fun systemPage() {
        pending = LanguageChange.OpenSystemPage
    }

    fun confirm() {
        val change = pending ?: return
        pending = null
        when (change) {
            is LanguageChange.Apply -> apply(change.choice)
            LanguageChange.OpenSystemPage -> openSystemPage()
        }
    }

    fun cancel() {
        pending = null
    }
}
