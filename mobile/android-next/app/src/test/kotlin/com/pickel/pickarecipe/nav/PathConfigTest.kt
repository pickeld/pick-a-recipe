package com.pickel.pickarecipe.nav

import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import java.io.File
import kotlinx.coroutines.runBlocking
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class PathConfigTest {
    private val bundled = File("src/main/assets/json/path-configuration.json").readText()
    private val config = PathConfig.parse(bundled)

    @get:Rule
    val temp = TemporaryFolder()
    private val server = MockWebServer()

    @After
    fun tearDown() = server.close()

    private fun route(location: String) = config.route(location).let { it.presentation to it.tab }

    @Test
    fun matchesEveryBundledRoute() {
        assertEquals(Presentation.REPLACE_ROOT to "extract", route("/"))
        assertEquals(Presentation.REPLACE_ROOT to "library", route("/library"))
        assertEquals(Presentation.REPLACE_ROOT to "planner", route("/planner"))
        assertEquals(Presentation.REPLACE_ROOT to "shopping", route("/shopping"))
        assertEquals(Presentation.PUSH to "library", route("/library/42"))
        assertEquals(Presentation.FULLSCREEN to "library", route("/library/42/cook"))
        assertEquals(Presentation.PUSH to "extract", route("/jobs/abc"))
        assertEquals(Presentation.PUSH to "more", route("/settings"))
        assertEquals(Presentation.PUSH to null, route("/s/token"))
        assertEquals(Presentation.NATIVE_AUTH to null, route("/login"))
        assertEquals(Presentation.EXTERNAL to null, route("/setup"))
    }

    @Test
    fun ignoresQueryFragmentCaseAndTrailingSlashes() {
        assertEquals(Presentation.FULLSCREEN to "library", route("/library/1/cook?servings=2"))
        assertEquals(Presentation.REPLACE_ROOT to "library", route("/LIBRARY/?q=soup#top"))
        assertEquals(Presentation.REPLACE_ROOT to "extract", route("/?par_locale=he"))
        assertEquals(Presentation.PUSH to "library", route("/library/1?tab=notes"))
    }

    @Test
    fun anUnlistedPathTakesTheDefaultRule() {
        val unknown = config.route("/nowhere/at/all")
        assertEquals(Presentation.PUSH, unknown.presentation)
        assertNull(unknown.tab)
        assertFalse(unknown.pullToRefresh)
    }

    @Test
    fun mergesEveryMatchingRuleLaterWins() {
        val cook = config.route("/library/1/cook")
        assertEquals("cook.title", cook.titleKey)
        assertFalse(cook.pullToRefresh)
        assertTrue(config.route("/library").pullToRefresh)
        assertTrue(config.route("/s/abc").readOnly)
        val custom = PathConfig.parse(
            """{"rules":[{"patterns":[".*"],"properties":{"par_presentation":"push","tab":"a"}},
               {"patterns":["^/x"],"properties":{"par_presentation":"modal"}}],
               "settings":{"tabs":[{"id":"library","root":"/"}]}}""",
        )
        assertEquals(Presentation.MODAL to "a", custom.route("/x").let { it.presentation to it.tab })
    }

    private val unknownTabs = bundled.replace(Regex(""""id":\s*"(\w+)""""), """"id": "future_$1"""")

    @Test
    fun aCopyWithNoTabThisBuildKnowsFallsBackToTheBundledOne() {
        assertTrue(runCatching { PathConfig.parse(unknownTabs) }.isFailure)
        server.start()
        val base = server.url("/").toString().trimEnd('/')
        val loader = PathConfigLoader(temp.root, "ua", { bundled })
        server.enqueue(MockResponse.Builder().code(200).body(unknownTabs.replace(config.version!!, "v2")).build())
        assertNull(runBlocking { loader.refresh(base) })
        assertEquals(config.tabs, loader.current(base).tabs)
    }

    @Test
    fun readsTabsInOrder() {
        assertEquals(listOf("extract", "library", "planner", "shopping", "more"), config.tabs.map { it.id })
        assertEquals("/library", config.root("library"))
        assertNull(config.root("more"))
    }

    @Test
    fun fetchesWithTheEtagAndFallsBack() {
        server.start()
        val base = server.url("/recipes").toString().trimEnd('/')
        val loader = PathConfigLoader(temp.root, "ua", { bundled })
        assertEquals(config.version, loader.current(base).version)

        val served = bundled.replace(config.version!!, "v2")
        server.enqueue(MockResponse.Builder().code(200).addHeader("ETag", "\"e1\"").body(served).build())
        assertEquals("v2", runBlocking { loader.refresh(base) }?.version)
        val first = server.takeRequest()
        assertEquals("/recipes/api/app/path-config", first.url.encodedPath)
        assertEquals("2", first.url.queryParameter("bridge"))
        assertNull(first.headers["If-None-Match"])
        assertEquals("v2", loader.current(base).version)
        assertEquals(config.version, loader.current("http://other.example").version)

        server.enqueue(MockResponse.Builder().code(304).build())
        assertNull(runBlocking { loader.refresh(base) })
        assertEquals("\"e1\"", server.takeRequest().headers["If-None-Match"])

        server.enqueue(MockResponse.Builder().code(200).body("<html>").build())
        assertNull(runBlocking { loader.refresh(base) })
        assertEquals("v2", loader.current(base).version)
    }

    private fun atBridge(level: String) = bundled.replace(Regex(""""bridge":\s*[0-9.]+"""), """"bridge": $level""")

    @Test
    fun theBundledCopyIsCompiledAtThePinnedLevel() {
        val pin = File("../.bridge-level").readText().trim().toInt()
        assertEquals(APP_BRIDGE_LEVEL, pin)
        assertEquals(pin.toDouble(), config.bridge)
    }

    @Test
    fun ignoresABundledCopyForANewerBridge() {
        assertEquals(2.0, PathConfig.parse(atBridge("2")).bridge)
        val loader = PathConfigLoader(temp.root, "ua", { atBridge("2") }, bridgeLevel = 1)
        val fallback = loader.current("https://h")
        assertNull(fallback.version)
        assertEquals(config.tabs, fallback.tabs)
        assertEquals(Presentation.PUSH, fallback.route("/login").presentation)
        assertEquals(Presentation.PUSH, fallback.route("/library").presentation)
        assertEquals(config.version, PathConfigLoader(temp.root, "ua", { atBridge("1.0") }, bridgeLevel = 1).current("https://h").version)
    }

    @Test
    fun neverCachesAServedCopyForANewerBridge() {
        server.start()
        val base = server.url("/").toString().trimEnd('/')
        val loader = PathConfigLoader(temp.root, "ua", { atBridge("1") }, bridgeLevel = 1)
        server.enqueue(MockResponse.Builder().code(200).body(atBridge("2").replace(config.version!!, "v2")).build())
        assertNull(runBlocking { loader.refresh(base) })
        assertEquals(config.version, loader.current(base).version)
    }
}
