package com.pickel.pickarecipe.server

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerUrlTest {
    @Test
    fun normalisesTheSharedVectors() {
        val wrong = URL_VECTORS.mapNotNull { (input, expected) ->
            normaliseServerUrl(input).takeIf { it != expected }?.let { "$input -> $it, want $expected" }
        }
        assertEquals(emptyList<String>(), wrong)
    }

    @Test
    fun flagsHttpAndNotHttps() {
        assertTrue(isInsecureServerUrl("http://192.168.1.10:5006"))
        assertFalse(isInsecureServerUrl("https://recipes.example.com"))
    }

    @Test
    fun flagsAServerUnderASubPath() {
        assertTrue(hasServerSubPath("https://example.com/recipes"))
        assertTrue(hasServerSubPath("http://[::1]:5006/a/b"))
        assertFalse(hasServerSubPath("https://recipes.example.com"))
        assertFalse(hasServerSubPath("http://192.168.1.10:5006"))
    }
}
