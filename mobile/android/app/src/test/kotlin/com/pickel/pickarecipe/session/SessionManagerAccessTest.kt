package com.pickel.pickarecipe.session

import com.pickel.pickarecipe.auth.AuthResult
import com.pickel.pickarecipe.auth.AuthTransport
import com.pickel.pickarecipe.auth.MemoryPending
import com.pickel.pickarecipe.auth.MemorySessions
import com.pickel.pickarecipe.auth.SessionManager
import com.pickel.pickarecipe.auth.TokenPair
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

private const val A = "https://a.example.test/recipes"
private const val B = "https://b.example.test"

@OptIn(ExperimentalCoroutinesApi::class)
class SessionManagerAccessTest {
    private val logouts = mutableListOf<String>()
    private val transport = object : AuthTransport {
        override suspend fun logout(server: String, refreshToken: String): AuthResult<Unit> {
            logouts += refreshToken
            return AuthResult.Ok(Unit)
        }

        override suspend fun login(server: String, username: String, password: String) = error("unused")
        override suspend fun loginUrl(server: String, challenge: String) = error("unused")
        override suspend fun exchange(server: String, code: String, verifier: String) = error("unused")
        override fun refresh(server: String, refreshToken: String) = error("unused")
        override suspend fun providerName(server: String) = error("unused")
        override suspend fun me(server: String, client: OkHttpClient) = error("unused")
    }
    private val sessions = MemorySessions()
    private val manager = SessionManager(sessions, MemoryPending(), transport)
    private val client = OkHttpClient()
    private val access = SessionManagerAccess(manager, { client })

    private suspend fun signIn(server: String, refresh: String) {
        manager.selectServer(server)
        manager.install(manager.beginSignIn(server), TokenPair("SYNTHETIC-a", refresh))
    }

    @Test
    fun theServerIsTheSignedInOneWhileItIsSelected() = runTest {
        assertNull(access.server)
        signIn(A, "SYNTHETIC-r1")
        assertEquals(A, access.server)
        manager.selectServer(B)
        assertNull(access.server)
        assertSame(client, access.authorizedClient())
    }

    @Test
    fun emitsWhenTheSessionEndsOrIsReplacedButNotOnARotation() = runTest {
        var ends = 0
        backgroundScope.launch { access.signedOut.collect { ends++ } }
        runCurrent()
        signIn(A, "SYNTHETIC-r1")
        runCurrent()
        manager.replace(manager.state.value, TokenPair("SYNTHETIC-a2", "SYNTHETIC-r2"))
        runCurrent()
        assertEquals(0, ends)
        signIn(A, "SYNTHETIC-r3")
        runCurrent()
        assertEquals(1, ends)
        access.signOut()
        runCurrent()
        assertEquals(2, ends)
        access.signOut()
        runCurrent()
        assertEquals(2, ends)
    }

    @Test
    fun signOutEndsTheSessionRemotelyAndSurvivesADiskFailure() = runTest {
        signIn(A, "SYNTHETIC-r1")
        sessions.failClears = true
        access.signOut()
        assertEquals(listOf("SYNTHETIC-r1"), logouts)
        assertNull(access.server)
    }
}
