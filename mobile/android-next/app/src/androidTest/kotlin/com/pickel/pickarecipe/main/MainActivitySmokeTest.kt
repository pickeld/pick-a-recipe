package com.pickel.pickarecipe.main

import androidx.core.view.isVisible
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.google.android.material.bottomnavigation.BottomNavigationView
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.auth.TokenPair
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MainActivitySmokeTest {
    @Test
    fun showsTheFiveTabsInContractOrder() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assumeTrue(WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE))
        // Nothing listens there: the shell must come up without a server, but with a session and its profile.
        val server = "http://127.0.0.1:9"
        val sessions = context.appGraph.sessionManager
        runBlocking {
            sessions.selectServer(server)
            sessions.install(sessions.beginSignIn(server), TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        }
        ActivityScenario.launch<MainActivity>(MainActivity.intent(context, server)).use { scenario ->
            scenario.onActivity { activity ->
                val bar = activity.findViewById<BottomNavigationView>(R.id.tab_bar)
                assertTrue(bar.isVisible)
                val items = (0 until bar.menu.size()).map { bar.menu.getItem(it).itemId }
                assertEquals(listOf(R.id.tab_extract, R.id.tab_library, R.id.tab_planner, R.id.tab_shopping, R.id.tab_more), items)
                assertEquals(R.id.tab_extract, bar.selectedItemId)
                bar.selectedItemId = R.id.tab_more
                assertEquals(R.id.tab_more, bar.selectedItemId)
            }
        }
        runBlocking { sessions.signOut(remote = false) }
    }
}
