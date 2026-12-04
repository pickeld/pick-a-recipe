package com.pickel.pickarecipe.nav

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NavPoliciesTest {
    @Test
    fun backGoesOverlayThenStackThenHomeThenSystem() {
        assertEquals(BackOwner.WEB_OVERLAY, backOwner(overlayOpen = true, depth = 2, tab = "library", homeTab = "extract"))
        assertEquals(BackOwner.WEB_OVERLAY, backOwner(overlayOpen = true, depth = 0, tab = "extract", homeTab = "extract"))
        assertEquals(BackOwner.TAB_STACK, backOwner(overlayOpen = false, depth = 1, tab = "extract", homeTab = "extract"))
        assertEquals(BackOwner.HOME_TAB, backOwner(overlayOpen = false, depth = 0, tab = "more", homeTab = "extract"))
        assertEquals(BackOwner.SYSTEM, backOwner(overlayOpen = false, depth = 0, tab = "extract", homeTab = "extract"))
    }

    @Test
    fun toastsShowOncePerKeyWithinTheWindow() {
        var now = 0L
        val toasts = ToastDeduper(windowMs = 1_000) { now }
        assertTrue(toasts.shouldShow("job-failed-1"))
        assertFalse(toasts.shouldShow("job-failed-1"))
        assertTrue(toasts.shouldShow("job-failed-2"))
        now = 999
        assertFalse(toasts.shouldShow("job-failed-1"))
        now = 1_000
        assertTrue(toasts.shouldShow("job-failed-1"))
    }

    @Test
    fun retentionTrimsTheLeastRecentlyShownDeepScreen() {
        val retention = Retention<String>(cap = 3)
        retention.loaded("root", root = true)
        retention.loaded("a", root = false)
        retention.loaded("b", root = false)
        retention.shown("a")
        assertEquals(emptyList<String>(), retention.trim(visible = setOf("a")))
        retention.loaded("c", root = false)
        assertEquals(listOf("b"), retention.trim(visible = setOf("c")))
        assertEquals(3, retention.loadedCount)
        retention.loaded("b", root = false)
        assertEquals(listOf("a"), retention.trim(visible = setOf("b")))
    }

    @Test
    fun retentionNeverTrimsRootsOrVisibleScreens() {
        val retention = Retention<String>(cap = 1)
        retention.loaded("extract", root = true)
        retention.loaded("library", root = true)
        retention.loaded("recipe", root = false)
        assertEquals(emptyList<String>(), retention.trim(visible = setOf("recipe")))
        retention.removed("recipe")
        assertEquals(2, retention.loadedCount)
        retention.loaded("job", root = false)
        retention.loaded("cook", root = false)
        assertEquals(listOf("job", "cook"), retention.trim(visible = emptySet(), all = true))
    }

    private data class Child(val name: String, val hidden: Boolean = false, val removing: Boolean = false)

    private fun covered(vararg children: Child) = coveredByPush(children.toList(), Child::hidden, Child::removing).map { it.name }

    @Test
    fun aPushHidesTheScreenOnTop() {
        assertEquals(listOf("root"), covered(Child("root")))
        assertEquals(listOf("job"), covered(Child("root", hidden = true), Child("job")))
    }

    @Test
    fun aPushHidesEveryScreenStillShowingSoTheTabShowsOneAgain() {
        // QA bug D: an earlier push that read the top too early left the root and its screen both showing.
        assertEquals(listOf("root", "job"), covered(Child("root"), Child("job"), Child("cook", hidden = true)))
    }

    @Test
    fun aScreenOnItsWayOutIsLeftToItsExit() {
        assertEquals(listOf("root"), covered(Child("root"), Child("job", removing = true)))
        assertEquals(emptyList<String>(), covered())
    }

    @Test
    fun aRootTabShowingOnePageHasNothingToReport() {
        assertEquals(emptyList<String>(), stackOddities(pagesShown = 1, webViewsShown = 1, standbyInWindow = false, coverLeft = false))
        assertEquals(emptyList<String>(), stackOddities(pagesShown = 0, webViewsShown = 0, standbyInWindow = false, coverLeft = false))
    }

    @Test
    fun whatCanStackARootTabIsNamed() {
        // QA bug D: a cold start on a root tab, nothing pushed.
        assertEquals(listOf("1 untracked WebViews shown"), stackOddities(1, 2, standbyInWindow = false, coverLeft = false))
        assertEquals(listOf("2 pages shown"), stackOddities(2, 2, standbyInWindow = false, coverLeft = false))
        assertEquals(
            listOf("standby in a window", "splash cover left after its release"),
            stackOddities(1, 1, standbyInWindow = true, coverLeft = true),
        )
    }
}
