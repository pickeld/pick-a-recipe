package com.pickel.pickarecipe.nav

/** What `visitProposed` with action `pop` does to the navigator (P2-2). */
enum class PopStep {
    /** The page asking is in the open sheet: the sheet goes. */
    DISMISS_SHEET,

    /** The tab's top screen goes, uncovering the one below. */
    POP,

    /** Nothing below the only screen: the proposed path replaces it, as action `replace` would. */
    REPLACE,
}

fun popStep(sheetOpen: Boolean, depth: Int): PopStep = when {
    sheetOpen -> PopStep.DISMISS_SHEET
    depth > 0 -> PopStep.POP
    else -> PopStep.REPLACE
}
