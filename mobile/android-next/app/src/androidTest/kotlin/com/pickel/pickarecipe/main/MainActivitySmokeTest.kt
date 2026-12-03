package com.pickel.pickarecipe.main

import androidx.core.view.isVisible
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.google.android.material.bottomnavigation.BottomNavigationView
import com.pickel.pickarecipe.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class MainActivitySmokeTest {
    @Test
    fun showsTheFiveTabsInContractOrder() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        // Nothing listens there: the shell must come up without a server.
        ActivityScenario.launch<MainActivity>(MainActivity.intent(context, "http://127.0.0.1:9")).use { scenario ->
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
    }
}
