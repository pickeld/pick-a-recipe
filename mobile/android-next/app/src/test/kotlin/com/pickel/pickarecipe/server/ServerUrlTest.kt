package com.pickel.pickarecipe.server

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerUrlTest {
    @Test
    fun normalisesTheSharedVectors() {
        val wrong = VECTORS.mapNotNull { (input, expected) ->
            normaliseServerUrl(input).takeIf { it != expected }?.let { "$input -> $it, want $expected" }
        }
        assertEquals(emptyList<String>(), wrong)
    }

    @Test
    fun flagsHttpAndNotHttps() {
        assertTrue(isInsecureServerUrl("http://192.168.1.10:5006"))
        assertFalse(isInsecureServerUrl("https://recipes.example.com"))
    }

    companion object {
        /** Kept in sync with "Shared URL vectors" in docs/plans/p1-1-android-skeleton.md. */
        val VECTORS = listOf(
            // mobile/test/server_store_test.dart
            "recipes.example.com" to "https://recipes.example.com",
            "http://192.168.1.10:5006" to "http://192.168.1.10:5006",
            "  https://recipes.example.com  " to "https://recipes.example.com",
            "https://recipes.example.com/" to "https://recipes.example.com",
            "https://example.com/recipes///" to "https://example.com/recipes",
            "example.com:8443/recipes" to "https://example.com:8443/recipes",
            "https://example.com/app?tab=1#top" to "https://example.com/app",
            "http://[::1]:5006" to "http://[::1]:5006",
            "https://bob:hunter2@example.com" to "https://example.com",
            "" to null,
            "   " to null,
            "ftp://example.com" to null,
            "javascript://example.com" to null,
            "https://" to null,
            "where are my recipes" to null,
            // Case and default ports
            "HTTPS://Recipes.Example.COM/Path" to "https://recipes.example.com/Path",
            "https://example.com:443" to "https://example.com",
            "http://example.com:80/" to "http://example.com",
            "https://example.com:80" to "https://example.com:80",
            "http://example.com:443" to "http://example.com:443",
            "example.com:0443" to "https://example.com",
            // Port range and shape
            "example.com:65535" to "https://example.com:65535",
            "example.com:65536" to null,
            "example.com:0" to null,
            "example.com:" to null,
            "example.com:/recipes" to null,
            "example.com:99999999999999999999" to null,
            "example.com:-1" to null,
            "example.com:80a" to null,
            // Whitespace: surrounding is trimmed, embedded is refused
            "\u00a0\u2003recipes.example.com\u3000\n" to "https://recipes.example.com",
            "recipes.\u00a0example.com" to null,
            "\uFEFFrecipes.example.com" to "https://recipes.example.com",
            "recipes.\uFEFFexample.com" to null,
            "recipes.example.com\t/x" to null,
            "recipes.example.com\u0085" to "https://recipes.example.com",
            "recipes.\u0085example.com" to null,
            // IPv6
            "[::1]:5006" to "https://[::1]:5006",
            "http://[FE80::1]" to "http://[fe80::1]",
            "http://[::1]:443" to "http://[::1]:443",
            "https://[::1]:443/" to "https://[::1]",
            "http://[::1" to null,
            "http://::1" to null,
            "http://[[::1]]" to null,
            "http://[127.0.0.1]" to null,
            "http://[fe80::1%25en0]" to null,
            "http://[:::::]" to null,
            "http://[1:2:3:4:5:6:7:8:9]" to null,
            "http://[::1.2]" to null,
            // Paths: escapes kept, raw trailing slashes stripped
            "https://example.com/a%2Fb/" to "https://example.com/a%2Fb",
            "https://example.com/a%2F" to "https://example.com/a%2F",
            "https://example.com/caf%C3%A9" to "https://example.com/caf%C3%A9",
            "https://example.com/café" to "https://example.com/caf%C3%A9",
            "https://example.com/%zz" to null,
            "https://user@example.com:8443/r/?x=1" to "https://example.com:8443/r",
            "https://example.com#frag" to "https://example.com",
            // Dot segments: refused, not resolved
            "https://example.com/recipes/.." to null,
            "https://example.com/./recipes" to null,
            "https://example.com/%2e%2e/x" to null,
            "https://example.com/r/%2E" to null,
            "https://example.com/r.d/..x" to "https://example.com/r.d/..x",
            // Hosts
            "https://exa_mple.com" to null,
            "https://-example.com" to null,
            "https://rëcipes.com" to null,
            "https://:443" to null,
            "https://a..b" to null,
        )
    }
}
