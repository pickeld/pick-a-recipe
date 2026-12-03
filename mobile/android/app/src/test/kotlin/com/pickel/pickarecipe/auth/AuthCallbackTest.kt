package com.pickel.pickarecipe.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test

/**
 * contracts/fixtures/auth-callback.v1.json covers the former Flutter app's
 * cases: code and state, percent encoding, known and unknown errors, neither or
 * both fields, duplicate or empty fields, missing or duplicate state,
 * fragments, unrelated links and case-insensitive scheme and host. It adds bad
 * escapes and case-sensitive parameter names. DeviceRuntimeTest runs the same
 * vectors.
 */
class AuthCallbackTest {
    @Test
    fun matchesEveryFixtureVector() {
        assertEquals(emptyList<String>(), wrongCallbackVectors())
        assertEquals(27, callbackVectors().size)
    }

    @Test
    fun knownErrorsHaveTheirOwnCopy() {
        val expected = mapOf(
            "not_authorized" to CallbackProblem.NotAuthorized,
            "server_misconfigured" to CallbackProblem.Unavailable,
            "token_exchange_failed" to CallbackProblem.ProviderUnreachable,
            "temporarily_unavailable" to CallbackProblem.ProviderUnreachable,
            "invalid_request" to CallbackProblem.Incomplete,
            "invalid_grant" to CallbackProblem.Incomplete,
            "access_denied" to CallbackProblem.Cancelled,
        )
        assertEquals(expected, expected.keys.associateWith(::callbackProblem))
    }

    @Test
    fun unknownErrorsGetTheGenericCopy() {
        for (error in listOf("something_new", "invalid_identity", "server_error", "invalid_scope", "")) {
            assertEquals(error, CallbackProblem.Failed, callbackProblem(error))
        }
    }

    @Test
    fun theExportedConstantIsTheOneThatParses() {
        assertEquals(AuthCallback.Code("c", "s"), parseAuthCallback("$AUTH_CALLBACK_URI?code=c&state=s"))
    }

    @Test
    fun aCodeNeverPrints() {
        assertFalse("SYNTHETIC" in parseAuthCallback("$AUTH_CALLBACK_URI?code=SYNTHETIC-code&state=s").toString())
    }
}
