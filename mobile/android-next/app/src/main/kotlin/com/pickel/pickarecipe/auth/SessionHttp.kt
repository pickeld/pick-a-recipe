package com.pickel.pickarecipe.auth

import java.io.IOException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import okhttp3.Authenticator
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.Route

/** The generation a request's bearer was attached under. */
class SessionTag(val generation: Long)

/** The sign-in a request was made under ended or was replaced. Not a 401: nothing may be cleared for it. */
class SessionChangedException : IOException("the session this request was made under has ended")

/** The refresh got no usable answer. The pair is kept, and the same refresh token may be tried again. */
class RefreshFailedException(cause: Throwable? = null) : IOException("the session could not be refreshed", cause)

private val CREDENTIAL_PATHS = setOf(LOGIN_PATH, LOGIN_URL_PATH, TOKEN_PATH, REFRESH_PATH, LOGOUT_PATH)

/**
 * The session whose bearer [url] may carry: it belongs to the selected server,
 * and [url] has that server's scheme, host, port and base path and isn't a
 * credential endpoint.
 */
internal fun SessionSnapshot.bearerFor(url: HttpUrl): Session? {
    val session = session?.takeIf { it.server == server } ?: return null
    val base = "${session.server}/".toHttpUrlOrNull() ?: return null
    val path = url.encodedPath
    val covered = url.scheme == base.scheme && url.host == base.host && url.port == base.port &&
        path.startsWith(base.encodedPath)
    return session.takeIf { covered && path.removePrefix(base.encodedPath.dropLast(1)) !in CREDENTIAL_PATHS }
}

private fun Request.withBearer(session: Session, generation: Long) = newBuilder()
    .header("Authorization", "Bearer ${session.pair.accessToken}")
    .tag(SessionTag::class.java, SessionTag(generation))
    .build()

/** Attaches the bearer and its [SessionTag]; anything else goes out untouched. */
class BearerInterceptor(private val snapshot: () -> SessionSnapshot) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val current = snapshot()
        val session = current.bearerFor(request.url) ?: return chain.proceed(request)
        return chain.proceed(request.withBearer(session, current.generation))
    }
}

/**
 * Rechecks a tagged request just before it reaches the network. OkHttp doesn't
 * rerun application interceptors for an authenticator's replay, and a sign-out
 * or server switch can happen in between.
 */
class SessionReplayGuard(private val snapshot: () -> SessionSnapshot) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val tag = request.tag(SessionTag::class.java)
        if (tag != null) {
            val current = snapshot()
            if (current.generation != tag.generation || current.bearerFor(request.url) == null) throw SessionChangedException()
        }
        return chain.proceed(request)
    }
}

/**
 * On a 401 to a tagged request: replay once with the current bearer, sharing
 * one refresh between concurrent callers. The flight lock is never held across
 * HTTP or disk I/O, so a sign-out can fence a refresh that is still waiting
 * for its answer; [SessionManager] rechecks the snapshot when it writes.
 */
class RefreshAuthenticator(private val manager: SessionManager, private val transport: AuthTransport) : Authenticator {
    private sealed interface Outcome {
        class Renewed(val snapshot: SessionSnapshot) : Outcome

        data object Expired : Outcome

        data object Failed : Outcome

        data object Superseded : Outcome
    }

    private class Flight(val expected: SessionSnapshot) {
        val done = CountDownLatch(1)

        @Volatile
        var outcome: Outcome = Outcome.Failed

        @Volatile
        var failure: IOException? = null
    }

    private val lock = ReentrantLock()
    private var flight: Flight? = null

    override fun authenticate(route: Route?, response: Response): Request? {
        val request = response.request
        val tag = request.tag(SessionTag::class.java) ?: return null
        val current = manager.state.value
        val session = current.bearerFor(request.url)?.takeIf { current.generation == tag.generation }
            ?: throw SessionChangedException()
        val sentCurrent = request.header("Authorization") == "Bearer ${session.pair.accessToken}"
        if (response.priorResponse != null) {
            // The replay was refused as well: a refresh could not rescue this session.
            if (sentCurrent) persist { manager.clearIf(current) }
            return null
        }
        if (!sentCurrent) return request.withBearer(session, tag.generation)
        return when (val outcome = refresh(current)) {
            is Outcome.Renewed -> request.withBearer(outcome.snapshot.session!!, tag.generation)
            Outcome.Expired -> null
            Outcome.Failed -> throw RefreshFailedException()
            Outcome.Superseded -> throw SessionChangedException()
        }
    }

    /** Joins the flight for [expected], or starts it. */
    private fun refresh(expected: SessionSnapshot): Outcome {
        val (current, owner) = lock.withLock {
            flight?.takeIf { it.expected == expected }?.let { it to false } ?: (Flight(expected).also { flight = it } to true)
        }
        if (owner) {
            try {
                current.outcome = perform(expected)
            } catch (e: IOException) {
                current.failure = e
            } finally {
                lock.withLock { if (flight === current) flight = null }
                current.done.countDown()
            }
        } else {
            current.done.await()
        }
        current.failure?.let { throw it }
        return current.outcome
    }

    private fun perform(expected: SessionSnapshot): Outcome {
        val session = expected.session!!
        return when (val result = transport.refresh(session.server, session.pair.refreshToken)) {
            is AuthResult.Ok -> {
                // Persisted before any caller replays: a crash after the replay must not leave the spent token stored.
                val renewed = try {
                    persist { manager.replace(expected, result.value) }
                } catch (e: IOException) {
                    throw RefreshFailedException(e)
                }
                if (renewed != null) {
                    Outcome.Renewed(renewed)
                } else {
                    // Signed out or replaced meanwhile: end the late pair on its server, unless the app has moved on.
                    if (manager.state.value.server == session.server) persist { transport.logout(session.server, result.value.refreshToken) }
                    Outcome.Superseded
                }
            }
            is AuthResult.Rejected -> when {
                result.status != 400 && result.status != 401 -> Outcome.Failed
                persist { manager.clearIf(expected) } -> Outcome.Expired
                else -> Outcome.Superseded
            }
            else -> Outcome.Failed
        }
    }

    /** Store writes are suspending; OkHttp's thread waits for them, never the UI thread. */
    private fun <T> persist(block: suspend () -> T): T = runBlocking(Dispatchers.IO) { block() }
}

/** [base] with the bearer, the replay guard and the refresh authenticator; redirects are never followed. */
fun authorizedClient(base: OkHttpClient, manager: SessionManager, transport: AuthTransport): OkHttpClient =
    base.newBuilder()
        .followRedirects(false)
        .followSslRedirects(false)
        .addInterceptor(BearerInterceptor { manager.state.value })
        .addNetworkInterceptor(SessionReplayGuard { manager.state.value })
        .authenticator(RefreshAuthenticator(manager, transport))
        .build()
