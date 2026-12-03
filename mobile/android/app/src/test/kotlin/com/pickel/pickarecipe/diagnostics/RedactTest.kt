package com.pickel.pickarecipe.diagnostics

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

class RedactTest {
    private fun assertGone(secret: String, text: String) {
        val out = Redact.text(text)
        assertFalse("'$secret' survived in: $out", out.contains(secret))
    }

    @Test
    fun removesBearerTokens() {
        assertEquals("Authorization: [redacted]", Redact.text("Authorization: Bearer abc.def-ghi"))
        assertEquals("sent Bearer [redacted]", Redact.text("sent Bearer abc.def-ghi"))
        assertGone("s3cr3t", "header bearer s3cr3t sent")
    }

    @Test
    fun removesCookies() {
        assertEquals("Cookie: [redacted]", Redact.text("Cookie: session=abc; csrf=def"))
        assertEquals("set-cookie: [redacted]", Redact.text("set-cookie=sid=1; HttpOnly"))
    }

    @Test
    fun removesTheHandoffCodeAndEveryQuery() {
        val url = "https://r.example:8443/auth/app-session?code=Zx9_abc&next=/recipes"
        assertEquals("load https://r.example:8443/auth/app-session?[redacted] failed", Redact.text("load $url failed"))
        assertGone("Zx9_abc", "GET /auth/app-session?code=Zx9_abc")
        assertGone("q=soup", "/api/search?q=soup")
        assertGone("frag", "https://r.example/a#frag")
    }

    @Test
    fun removesNamedSecrets() {
        assertGone("tok1", "refresh_token=tok1")
        assertGone("tok2", "{\"access_token\": \"tok2\"}")
        assertGone("hunter2", "password: hunter2")
        assertGone("c0de", "\"code\":\"c0de\"")
        assertGone("v3r", "code_verifier=v3r")
    }

    @Test
    fun removesEmailsAndUserInfo() {
        assertEquals("signed in as [email]", Redact.text("signed in as cook.one+x@example.co.il"))
        assertGone("user:pw", "https://user:pw@r.example/")
    }

    @Test
    fun removesJwtsAndLongOpaqueTokens() {
        assertGone("eyJhbGciOiJIUzI1NiJ9", "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig")
        val urlsafe = "Qm9vT2s1X2RlYWRiZWVmXzEyMzQ1Njc4OTBhYmNkZWZn" // token_urlsafe(32) length
        assertGone(urlsafe, "rotated $urlsafe")
    }

    @Test
    fun keepsOrdinaryText() {
        val line = "2026-12-03T10:00:00Z W/WebPage: renderer gone, crashed=true (IOException: timeout)"
        assertEquals(line, Redact.text(line))
        assertEquals("why? no answer", Redact.text("why? no answer"))
        val handshake = "schema 1, bridge 1..2, web_build 3f9a1c0e7b2d4a68"
        assertEquals(handshake, Redact.text(handshake))
    }

    @Test
    fun originKeepsOnlySchemeHostAndPort() {
        assertEquals("https://recipes.example:443", Redact.origin("https://recipes.example/home?x=1#y"))
        assertEquals("http://10.0.2.2:5000", Redact.origin("http://10.0.2.2:5000/sub/path"))
        assertEquals("https://r.example:443", Redact.origin("HTTPS://user:pw@R.Example"))
        assertNull(Redact.origin("not a url"))
        assertNull(Redact.origin("ftp://r.example/"))
    }
}
