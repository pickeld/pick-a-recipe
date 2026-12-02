package com.pickarecipe.spike.navigator

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PathConfigTest {
    // The shared fixture itself, not a copy: unit tests run from the app module directory.
    private val config = PathConfig.parse(File("../../shared/path-config.json").readText())

    @Test
    fun readsTabsAndOrigin() {
        assertEquals("http://10.0.2.2:5006", config.origin)
        assertEquals("extract", config.initialTab)
        assertEquals(listOf("extract" to "/", "library" to "/library", "planner" to "/planner", "shopping" to "/shopping"), config.tabs.map { it.id to it.root })
    }

    @Test
    fun tabRootsReplaceTheRoot() {
        assertEquals(Match(Presentation.REPLACE_ROOT, "extract"), config.match("/"))
        assertEquals(Match(Presentation.REPLACE_ROOT, "library"), config.match("/library"))
        assertEquals(Match(Presentation.REPLACE_ROOT, "planner"), config.match("/planner"))
        assertEquals(Match(Presentation.REPLACE_ROOT, "shopping"), config.match("/shopping"))
    }

    @Test
    fun recipePushesAndCookIsFullscreen() {
        assertEquals(Presentation.PUSH, config.match("/library/abc").presentation)
        assertEquals(Presentation.FULLSCREEN, config.match("/library/abc/cook").presentation)
        assertEquals(Presentation.AUTH_FALLBACK, config.match("/login").presentation)
    }

    @Test
    fun matchesWithoutQueryOrFragment() {
        assertEquals(Presentation.PUSH, config.match("/library/abc?tab=steps#top").presentation)
        assertEquals(Presentation.REPLACE_ROOT, config.match("/library?q=soup").presentation)
    }

    @Test
    fun anythingUnlistedIsAPush() {
        assertEquals(Match(Presentation.PUSH, null), config.match("/settings"))
        assertEquals(Match(Presentation.PUSH, null), config.match("/library/abc/cook/extra"))
        assertEquals(Match(Presentation.PUSH, null), config.match("/library/"))
    }

    @Test
    fun serverPrefixesNeverLoad() {
        for (path in listOf("/api", "/api/me", "/auth/local/login", "/logout", "/socket.io/", "/auth?x=1")) {
            assertTrue(path, config.neverInWebView(path))
        }
        for (path in listOf("/", "/apiary", "/authors", "/library", "/logout-help")) {
            assertFalse(path, config.neverInWebView(path))
        }
    }

    @Test
    fun localeParameterIsAddedAndRemoved() {
        assertEquals("http://h/library?par_locale=he", Urls.withLocale("http://h/library", "he"))
        assertEquals("http://h/library?q=1&par_locale=en#top", Urls.withLocale("http://h/library?q=1#top", "en"))
        assertEquals("http://h/library", Urls.withLocale("http://h/library", null))
        assertEquals("http://h/library", Urls.withoutLocale("http://h/library?par_locale=he"))
        assertEquals("http://h/library?q=1#top", Urls.withoutLocale("http://h/library?q=1&par_locale=en#top"))
        assertEquals("http://h/library?q=1", Urls.withoutLocale("http://h/library?q=1"))
        assertEquals("/library/abc", Urls.pathOf("/library/abc?x#y"))
    }
}
