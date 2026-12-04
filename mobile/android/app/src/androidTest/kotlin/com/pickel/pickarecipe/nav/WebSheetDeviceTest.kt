package com.pickel.pickarecipe.nav

import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.webkit.WebViewFeature
import com.pickel.pickarecipe.appGraph
import com.pickel.pickarecipe.auth.TokenPair
import com.pickel.pickarecipe.main.MainActivity
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * PR #328: a `modal` route opens a [WebSheetFragment] whose child screen gets
 * the sheet's screen arguments. It used to read them inside the child's
 * `apply`, so requireArguments() hit the child and every sheet crashed.
 *
 * The sheet's page must also be shown (`visibilityState` visible): the sheet
 * asked for visibility before its child had a page, so sheets opened blank.
 */
@RunWith(AndroidJUnit4::class)
class WebSheetDeviceTest {
    @Test
    fun aModalRouteOpensASheetWithItsScreen() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assumeTrue(WebViewFeature.isFeatureSupported(WebViewFeature.MULTI_PROFILE))
        // As in MainActivitySmokeTest: nothing listens there, the shell runs on a synthetic session.
        val server = "http://127.0.0.1:9"
        val sessions = context.appGraph.sessionManager
        runBlocking {
            sessions.selectServer(server)
            sessions.install(sessions.beginSignIn(server), TokenPair("SYNTHETIC-access", "SYNTHETIC-refresh", "SYNTHETIC-account"))
        }
        try {
            ActivityScenario.launch<MainActivity>(MainActivity.intent(context, server)).use { scenario ->
                scenario.onActivity { activity ->
                    // `modal` in contracts/parity.yaml and the bundled path configuration.
                    activity.openPath("/library/1/plan")
                    activity.supportFragmentManager.executePendingTransactions()
                    val sheet = activity.supportFragmentManager.findFragmentByTag(WebSheetFragment.TAG) as? WebSheetFragment
                    assertNotNull("no sheet shown", sheet)
                    assertTrue(sheet!!.isAdded)
                    val screen = sheet.screen
                    assertNotNull("the sheet has no web screen", screen)
                    assertNotNull("the sheet's screen has no arguments", screen!!.arguments)
                    assertEquals("$server/library/1/plan", screen.url)
                    assertEquals(false, screen.isRoot)
                    val page = screen.page
                    assertNotNull("the sheet's screen has no page", page)
                    assertTrue("the sheet's page is hidden (visibilityState hidden, a blank sheet)", page!!.shown)
                    // Only the visible page is shown: the tab's page beneath the sheet reports hidden.
                    val beneath = activity.supportFragmentManager.fragments.filterIsInstance<TabFragment>()
                        .mapNotNull { (it.top as? WebScreenFragment)?.page }
                    beneath.forEach { assertFalse("a tab page beneath the sheet is shown", it.shown) }
                }
            }
        } finally {
            runBlocking { sessions.signOut(remote = false) }
        }
    }
}
