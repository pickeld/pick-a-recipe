package com.pickel.pickarecipe.auth

import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64

private val base64Url = Base64.getUrlEncoder().withoutPadding()

/** RFC 7636: 32 random bytes, which encode to 43 characters, the shortest verifier allowed. */
fun generateVerifier(random: SecureRandom = SecureRandom()): String =
    base64Url.encodeToString(ByteArray(32).also(random::nextBytes))

/** The S256 challenge the server stores for [verifier]. */
fun s256Challenge(verifier: String): String =
    base64Url.encodeToString(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))
