package com.pickel.pickarecipe.auth

import okhttp3.OkHttpClient

/**
 * An access/refresh pair from the server. Opaque: never decoded, never printed.
 * [accountId] is the server's opaque, stable id for the account (#204); an
 * older server sends none.
 */
data class TokenPair(val accessToken: String, val refreshToken: String, val accountId: String? = null) {
    override fun toString() = "TokenPair(***)"
}

/**
 * A pair and the canonical base URL, subpath included, of the server that
 * issued it. [profile] is the WebView profile its pages use, fixed at install
 * (the account's current one, see `ProfileJanitor.profileFor`); null only in
 * a record stored before profiles, which [SessionManager.load] fills in.
 */
data class Session(val server: String, val pair: TokenPair, val profile: String? = null)

/**
 * A durable record of sign-outs, by the WebView profile each one retires.
 * While it names the stored session's profile, a [SessionManager.load] in a
 * process that holds no session clears that session before restoring
 * anything. A name stays until the session is cleared and its retirement is
 * durably queued. Implementations do their disk I/O off the main thread and
 * throw IOException when a change can't be stored.
 */
interface SignOutNote {
    suspend fun read(): Set<String>

    suspend fun add(profile: String)

    suspend fun remove(profiles: Set<String>)

    /**
     * True while a browser attempt that a sign-out or abandon fenced may still
     * be on disk because its clear failed: a [SessionManager.load] in a new
     * process then clears it before reading it, so no callback can claim it.
     */
    suspend fun pendingFenced(): Boolean

    suspend fun setPendingFenced(fenced: Boolean)

    object None : SignOutNote {
        override suspend fun read() = emptySet<String>()

        override suspend fun add(profile: String) = Unit

        override suspend fun remove(profiles: Set<String>) = Unit

        override suspend fun pendingFenced() = false

        override suspend fun setPendingFenced(fenced: Boolean) = Unit
    }
}

/**
 * The WebView profiles of sessions: `ProfileJanitor` in the app. [None], for
 * tests and code that never shows a WebView, hands out none: the shell never
 * runs a session without a profile.
 */
interface SessionProfiles {
    /** The profile for a new session; stored before it returns, or IOException. */
    suspend fun profileFor(server: String, accountId: String?): String?

    /** At once, in memory: no later [profileFor] hands [profile] out again. */
    fun retire(profile: String)

    /** True once every retirement so far is stored. */
    suspend fun stored(): Boolean

    object None : SessionProfiles {
        override suspend fun profileFor(server: String, accountId: String?): String? = null

        override fun retire(profile: String) = Unit

        override suspend fun stored() = true
    }
}

/** A browser sign-in that was started and has not come back yet. */
data class PendingSignIn(val server: String, val state: String, val verifier: String, val createdAtMillis: Long) {
    override fun toString() = "PendingSignIn(server=$server, createdAtMillis=$createdAtMillis)"
}

/** GET /api/mobile/me. */
data class MobileIdentity(val username: String, val isAdmin: Boolean)

/** A login-url reply whose server acknowledged the S256 challenge. */
data class LoginUrl(val authUrl: String, val state: String)

sealed interface AuthResult<out T> {
    data class Ok<T>(val value: T) : AuthResult<T>

    /**
     * The server answered [status]. Only a password 429 carries [serverText],
     * bounded, for the UI to show as it is, and [retryAfterSeconds]; only a
     * password 409 sets [setupRequired].
     */
    data class Rejected(
        val status: Int,
        val serverText: String? = null,
        val retryAfterSeconds: Long? = null,
        val setupRequired: Boolean = false,
    ) : AuthResult<Nothing>

    /** No answer: DNS, TLS, timeout, reset, or a cancelled refresh. */
    data object Transport : AuthResult<Nothing>

    /** A 200 that isn't what the contract says, or a body over the size limit. */
    data object Malformed : AuthResult<Nothing>

    /** login-url without `code_challenge_method: "S256"`: an older server. Open nothing. */
    data object PkceUnsupported : AuthResult<Nothing>
}

/** What a credential store found. */
sealed interface StoreRead<out T> {
    data class Found<T>(val value: T) : StoreRead<T>

    data object Empty : StoreRead<Nothing>

    /**
     * The record could not be opened (lost key, tampering, bad payload) and was
     * reset. Only the first read after the reset says so; later reads are Empty.
     */
    data object Recovered : StoreRead<Nothing>
}

/** `files/datastore/session.pb`. Every call throws IOException on an ordinary disk failure. */
interface SessionPersistence {
    suspend fun read(): StoreRead<Session>

    suspend fun write(session: Session)

    suspend fun clear()
}

/** `files/datastore/pending-sign-in.pb`. Every call throws IOException on an ordinary disk failure. */
interface PendingPersistence {
    suspend fun read(): StoreRead<PendingSignIn>

    suspend fun save(pending: PendingSignIn)

    suspend fun clear()

    /**
     * Removes and returns the record if it belongs to [server] and [state] and
     * is live at [nowMillis]. A matching expired record is removed and null is
     * returned; any other record is left alone.
     */
    suspend fun takeIfMatch(server: String, state: String, nowMillis: Long): PendingSignIn?

    /** Removes the record only if it is the attempt with [state]. */
    suspend fun clearIf(state: String): Boolean
}

/** The mobile auth endpoints. Each call names the server it goes to. */
interface AuthTransport {
    suspend fun login(server: String, username: String, password: String): AuthResult<TokenPair>

    suspend fun loginUrl(server: String, challenge: String): AuthResult<LoginUrl>

    suspend fun exchange(server: String, code: String, verifier: String): AuthResult<TokenPair>

    /** Blocking, for OkHttp's authenticator thread. */
    fun refresh(server: String, refreshToken: String): AuthResult<TokenPair>

    suspend fun logout(server: String, refreshToken: String): AuthResult<Unit>

    /** `sso_provider_name` from GET /api/auth/status, for display only; null if unusable. */
    suspend fun providerName(server: String): String?

    /** GET /api/mobile/me through [client], which attaches the bearer. */
    suspend fun me(server: String, client: OkHttpClient): AuthResult<MobileIdentity>
}
