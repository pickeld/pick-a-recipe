package com.pickel.pickarecipe.web

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerMountTest {
    private val mounted = ServerMount("https://host:8443/recipes")
    private val root = ServerMount("https://r.example")

    @Test
    fun takesTheOriginAndPrefixFromTheServer() {
        assertEquals("https://host:8443", mounted.origin)
        assertEquals("/recipes", mounted.prefix)
        assertEquals("", root.prefix)
        assertEquals("/recipes", ServerMount("https://host:8443/recipes/").prefix)
    }

    @Test
    fun stripsThePrefixOfABridgePathExactlyOnce() {
        assertEquals("/library/3?x=1#y", mounted.route("/recipes/library/3?x=1#y"))
        assertEquals("/", mounted.route("/recipes"))
        assertEquals("/", mounted.route("/recipes/"))
        assertEquals("/?q", mounted.route("/recipes?q"))
        assertEquals("/recipes/library", mounted.route("/recipes/recipes/library"))
        assertEquals("/recipes/1", root.route("/recipes/1"))
    }

    @Test
    fun aPathOutsideTheMountHasNoRoute() {
        assertNull(mounted.route("/help"))
        assertNull(mounted.route("/library"))
        assertNull(mounted.route("/recipesX/1"))
        assertNull(mounted.route("/recipes/../help"))
        assertNull(mounted.route("/recipes/%2E%2e/help"))
        assertNull(mounted.route("//evil.example/recipes"))
        assertNull(mounted.route("/recipes\\x"))
        assertNull(root.route("relative"))
    }

    @Test
    fun resolvesDotSegmentsInsideTheMount() {
        assertEquals("/library", mounted.route("/recipes/x/../library"))
        assertEquals("/library/", mounted.route("/recipes/library/."))
        assertEquals("/a//b", root.route("/a//b"))
        assertNull(root.route("/..//evil.example"))
    }

    @Test
    fun routesAnAbsoluteUrlOnlyOnTheOriginAndUnderTheMount() {
        assertEquals("/library/1?x=2", mounted.routeOf("https://host:8443/recipes/library/1?x=2#notes"))
        assertEquals("/", mounted.routeOf("https://host:8443/recipes"))
        assertNull(mounted.routeOf("https://host:8443/help"))
        assertNull(mounted.routeOf("https://host/recipes/library"))
        assertNull(mounted.routeOf("https://evil.example/recipes/library"))
        assertEquals("/", root.routeOf("https://r.example"))
    }

    @Test
    fun buildsBridgePathsAndUrlsFromRoutes() {
        assertEquals("/recipes/library", mounted.bridgePath("/library"))
        assertEquals("https://host:8443/recipes/library?x=1", mounted.url("/library?x=1"))
        assertEquals("https://r.example/library", root.url("/library"))
        assertEquals("/library", mounted.route(mounted.bridgePath("/library")))
    }

    @Test
    fun aVisitIsTheSameWhateverItsEncodingOrFragment() {
        assertTrue(ServerMount.sameVisit("/recipes/a b", "/recipes/a%20b"))
        assertTrue(ServerMount.sameVisit("/library?q=1#top", "/library?q=1"))
        assertFalse(ServerMount.sameVisit("/library?q=1", "/library?q=2"))
        assertFalse(ServerMount.sameVisit("/library", "/"))
    }
}
