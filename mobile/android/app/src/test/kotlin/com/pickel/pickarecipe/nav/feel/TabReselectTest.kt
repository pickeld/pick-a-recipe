package com.pickel.pickarecipe.nav.feel

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class TabReselectTest {
    @Test
    fun aDeepTabPopsToItsRootEvenUnderAnOverlay() {
        assertEquals(ReselectStep.POP_TO_ROOT, reselectStep(depth = 1, overlayOpen = false))
        assertEquals(ReselectStep.POP_TO_ROOT, reselectStep(depth = 3, overlayOpen = true))
    }

    @Test
    fun theRootScrollsToTheTopUnlessAnOverlayIsOpen() {
        assertEquals(ReselectStep.SCROLL_TOP, reselectStep(depth = 0, overlayOpen = false))
        assertEquals(ReselectStep.NONE, reselectStep(depth = 0, overlayOpen = true))
    }

    @Test
    fun theScriptTargetsTheDocumentAndAnInnerScrollRoot() {
        val script = scrollTopScript(animate = true)
        assertTrue(script.contains("document.scrollingElement"))
        assertTrue(script.contains("'[data-scroll-root], main'"))
        assertTrue(script.contains("prefers-reduced-motion: reduce"))
        assertTrue(script.trimEnd().endsWith("})(true);"))
        assertTrue(scrollTopScript(animate = false).trimEnd().endsWith("})(false);"))
    }
}
