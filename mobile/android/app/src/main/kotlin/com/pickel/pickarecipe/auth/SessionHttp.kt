package com.pickel.pickarecipe.auth

import java.io.IOException
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import okhttp3.Authenticator
import okhttp3.Call
import okhttp3.EventListener
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.Route

/**
 * The generation a request's bearer was attached under. [replayed] marks the
 * authenticator's own replay; OkHttp's retries of a 408 or 503 keep the tag
 * of the request they repeat. [call] is the call it was attached in, whose
 * cancellation or timeout ends a wait for another caller's refresh.
 */
class SessionTag(val generation: Long, val replayed: Boolean = false, internal val call: Call? = null)

/** The sign-in a request was made under ended or was replaced. Not a 401: nothing may be cleared for it. */
class SessionChangedException : IOException("the session this request was made under has ended")

/** The refresh got no usable answer. The pair is kept, and the same refresh token may be tried again. */
class RefreshFailedException(cause: Throwable? = null) : IOException("the session could not be refreshed", cause)

private val CREDENTIAL_PATHS = setOf(LOGIN_PATH, LOGIN_URL_PATH, TOKEN_PATH, REFRESH_PATH, LOGOUT_PATH)

/**
 * The longest a caller waits for a refresh another caller started, for a call
 * without a timeout of its own; a call's own timeout or cancellation ends it sooner.
 */
private const val JOIN_TIMEOUT_SECONDS = 30L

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

private fun Request.withBearer(session: Session, generation: Long, call: Call?, replayed: Boolean = false) = newBuilder()
    .header("Authorization", "Bearer ${session.pair.accessToken}")
    .tag(SessionTag::class.java, SessionTag(generation, replayed, call))
    .build()

/** Attaches the bearer and its [SessionTag]; anything else goes out untouched. */
class BearerInterceptor(private val snapshot: () -> SessionSnapshot) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val current = snapshot()
        val session = current.bearerFor(request.url) ?: return chain.proceed(request)
        return chain.proceed(request.withBearer(session, current.generation, chain.call()))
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
 * one refresh between concurrent callers. A refused replay keeps the pair and
 * fails with [RefreshFailedException]. The flight lock is never held across
 * HTTP or disk I/O, so a sign-out can fence a refresh that is still waiting
 * for its answer; [SessionManager] rechecks the snapshot when it writes.
 * One instance per manager: clients derived with `newBuilder()` share it.
 */
internal class RefreshAuthenticator(
    private val manager: SessionManager,
    private val transport: AuthTransport,
    private val revokes: CoroutineScope,
    private val lock: ReentrantLock = ReentrantLock(),
) : Authenticator {
    private sealed interface Outcome {
        class Renewed(val snapshot: SessionSnapshot) : Outcome

        data object Expired : Outcome

        data object Failed : Outcome

        data object Superseded : Outcome
    }

    /** Under [lock]: [done] is set once, then [landed] is signalled. */
    private class Flight(val expected: SessionSnapshot) {
        var done = false

        @Volatile
        var outcome: Outcome = Outcome.Failed

        @Volatile
        var failure: IOException? = null
    }

    private var flight: Flight? = null

    /** Signalled when a flight lands and when a joiner's call is cancelled or times out. */
    private val landed = lock.newCondition()

    override fun authenticate(route: Route?, response: Response): Request? {
        val request = response.request
        val tag = request.tag(SessionTag::class.java) ?: return null
        val current = manager.state.value
        val session = current.bearerFor(request.url)?.takeIf { current.generation == tag.generation }
            ?: throw SessionChangedException()
        // A refused replay doesn't prove the family is dead: during a rollout a replica without
        // mobile auth answers 401 to a live pair. Only a refused refresh ends the session.
        if (tag.replayed) throw RefreshFailedException()
        if (request.header("Authorization") != "Bearer ${session.pair.accessToken}") {
            return request.withBearer(session, tag.generation, tag.call, replayed = true)
        }
        return when (val outcome = refresh(current, tag.call)) {
            is Outcome.Renewed -> outcome.snapshot.bearerFor(request.url)
                ?.let { request.withBearer(it, tag.generation, tag.call, replayed = true) }
                ?: throw SessionChangedException()
            Outcome.Expired -> null
            Outcome.Failed -> throw RefreshFailedException()
            Outcome.Superseded -> throw SessionChangedException()
        }
    }

    /**
     * Joins the flight for [expected], or starts it, unless [expected] was rotated
     * or ended meanwhile. A joiner stops waiting when [call] is cancelled or times
     * out; the flight carries on for its owner.
     */
    private fun refresh(expected: SessionSnapshot, call: Call?): Outcome {
        val (current, owner) = lock.withLock {
            // A flight publishes its pair before it leaves: a caller that read the old snapshot replays with the new one.
            val now = manager.state.value
            if (now != expected) return moved(expected, now)
            flight?.takeIf { it.expected == expected }?.let { it to false } ?: (Flight(expected).also { flight = it } to true)
        }
        if (owner) {
            try {
                current.outcome = perform(expected)
            } catch (e: IOException) {
                current.failure = e
            } finally {
                lock.withLock {
                    if (flight === current) flight = null
                    current.done = true
                    landed.signalAll()
                }
            }
        } else {
            join(current, call)
        }
        current.failure?.let { throw it }
        return current.outcome
    }

    private fun join(current: Flight, call: Call?) {
        call?.addEventListener(
            object : EventListener() {
                override fun canceled(call: Call) = lock.withLock { landed.signalAll() }
            },
        )
        var remaining = TimeUnit.SECONDS.toNanos(JOIN_TIMEOUT_SECONDS)
        lock.withLock {
            while (!current.done) {
                if (call?.isCanceled() == true) throw IOException("Canceled")
                if (remaining <= 0) throw RefreshFailedException()
                remaining = landed.awaitNanos(remaining)
            }
        }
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
                renewed?.let { Outcome.Renewed(it) } ?: lateRotation(expected, result.value)
            }
            is AuthResult.Rejected -> when {
                result.status != 400 && result.status != 401 -> Outcome.Failed
                clearOrFail(expected) -> Outcome.Expired
                else -> moved(expected, manager.state.value)
            }
            else -> Outcome.Failed
        }
    }

    /**
     * [late] arrived after [expected] changed. Within the same generation another
     * refresh rotated it, and the server's grace window may have handed out this
     * same live pair, so it is never revoked. After a sign-out or replacement it is
     * ended on its server, in the background, unless the app has moved to another.
     */
    private fun lateRotation(expected: SessionSnapshot, late: TokenPair): Outcome {
        val now = manager.state.value
        val server = expected.session!!.server
        if (now.generation != expected.generation && now.server == server) {
            revokes.launch { transport.logout(server, late.refreshToken) }
        }
        return moved(expected, now)
    }

    /** A rotation of the same sign-in is replayed with; anything else ended the session this call was made under. */
    private fun moved(expected: SessionSnapshot, now: SessionSnapshot): Outcome =
        if (now.generation == expected.generation && now.session != null) Outcome.Renewed(now) else Outcome.Superseded

    private fun clearOrFail(expected: SessionSnapshot): Boolean = try {
        persist { manager.clearIf(expected) }
    } catch (e: IOException) {
        throw RefreshFailedException(e)
    }

    /** Store writes are suspending; OkHttp's thread waits for them, never the UI thread. */
    private fun <T> persist(block: suspend () -> T): T = runBlocking(Dispatchers.IO) { block() }
}

/**
 * [base] with the bearer, the replay guard and the refresh authenticator;
 * redirects are never followed. Build one per [manager] and derive other
 * clients from it with `newBuilder()`, so every caller shares one refresh.
 * [revokes] runs the logout of a rotated pair that arrived too late.
 */
internal fun authorizedClient(
    base: OkHttpClient,
    manager: SessionManager,
    transport: AuthTransport,
    revokes: CoroutineScope,
): OkHttpClient = base.newBuilder()
    .followRedirects(false)
    .followSslRedirects(false)
    .addInterceptor(BearerInterceptor { manager.state.value })
    .addNetworkInterceptor(SessionReplayGuard { manager.state.value })
    .authenticator(RefreshAuthenticator(manager, transport, revokes))
    .build()
