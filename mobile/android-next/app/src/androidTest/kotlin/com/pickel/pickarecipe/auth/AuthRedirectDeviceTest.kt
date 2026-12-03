package com.pickel.pickarecipe.auth

import android.app.Instrumentation
import android.content.Intent
import android.net.Uri
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import com.pickel.pickarecipe.launch.LaunchActivity
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/** The fallback's manifest filter and forwarding, on a real package manager. */
@RunWith(AndroidJUnit4::class)
class AuthRedirectDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context = instrumentation.targetContext

    @Test
    fun onlyTheRedirectActivityHandlesTheCallback() {
        val view = Intent(Intent.ACTION_VIEW, Uri.parse("$AUTH_CALLBACK_URI?code=c&state=s"))
            .addCategory(Intent.CATEGORY_BROWSABLE)
            .setPackage(context.packageName)
        val handlers = context.packageManager.queryIntentActivities(view, 0).map { it.activityInfo.name }
        assertEquals(listOf(AuthRedirectActivity::class.java.name), handlers)

        val other = Intent(Intent.ACTION_VIEW, Uri.parse("par://auth/other")).setPackage(context.packageName)
        assertTrue(context.packageManager.queryIntentActivities(other, 0).isEmpty())
    }

    @Test
    fun forwardsTheCallbackToLaunchActivityAndFinishes() {
        val uri = "$AUTH_CALLBACK_URI?code=SYNTHETIC-code&state=SYNTHETIC-state"
        val forwarded = CountDownLatch(1)
        var seen: Intent? = null
        val monitor = object : Instrumentation.ActivityMonitor() {
            override fun onStartActivity(intent: Intent): Instrumentation.ActivityResult? {
                if (intent.component?.className != LaunchActivity::class.java.name) return null
                seen = intent
                forwarded.countDown()
                // Blocks the start: the test checks the intent, not the startup screen.
                return Instrumentation.ActivityResult(0, null)
            }
        }
        instrumentation.addMonitor(monitor)
        try {
            context.startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(uri))
                    .setClass(context, AuthRedirectActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
            assertTrue(forwarded.await(10, TimeUnit.SECONDS))
        } finally {
            instrumentation.removeMonitor(monitor)
        }
        val intent = seen!!
        assertEquals("SYNTHETIC-code", intent.getStringExtra(EXTRA_AUTH_CODE))
        assertEquals("SYNTHETIC-state", intent.getStringExtra(EXTRA_AUTH_STATE))
        assertEquals(setOf(EXTRA_AUTH_CODE, EXTRA_AUTH_STATE), intent.extras?.keySet())
        val flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        assertEquals(flags, intent.flags and flags)
        assertEquals(null, intent.data)
    }
}
