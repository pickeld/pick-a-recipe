package com.pickel.pickarecipe.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PkceTest {
    @Test
    fun verifierIsFreshUnpaddedBase64Url() {
        val verifier = generateVerifier()
        assertTrue(verifier, Regex("^[A-Za-z0-9_-]{43}$").matches(verifier))
        assertNotEquals(verifier, generateVerifier())
    }

    @Test
    fun challengeMatchesRfc7636AppendixB() {
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM", s256Challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"))
    }
}
