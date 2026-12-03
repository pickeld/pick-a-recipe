package com.pickel.pickarecipe.nav.feel

import android.webkit.WebView.HitTestResult
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class WebFeelTest {
    @Test fun textZoomFollowsFontScale() {
        assertEquals(100, WebFeel.textZoomFor(1f))
        assertEquals(85, WebFeel.textZoomFor(0.85f))
        assertEquals(115, WebFeel.textZoomFor(1.15f))
        assertEquals(130, WebFeel.textZoomFor(1.3f))
        assertEquals(200, WebFeel.textZoomFor(2f))
    }

    @Test fun textZoomIsClamped() {
        assertEquals(WebFeel.MAX_TEXT_ZOOM, WebFeel.textZoomFor(3.5f))
        assertEquals(WebFeel.MIN_TEXT_ZOOM, WebFeel.textZoomFor(0.2f))
    }

    @Test fun badFontScaleIsDefault() {
        assertEquals(100, WebFeel.textZoomFor(0f))
        assertEquals(100, WebFeel.textZoomFor(-1f))
        assertEquals(100, WebFeel.textZoomFor(Float.NaN))
    }

    @Suppress("DEPRECATION")
    @Test fun longPressIsSwallowedOnLinksAndImages() {
        listOf(
            HitTestResult.ANCHOR_TYPE,
            HitTestResult.IMAGE_TYPE,
            HitTestResult.IMAGE_ANCHOR_TYPE,
            HitTestResult.SRC_ANCHOR_TYPE,
            HitTestResult.SRC_IMAGE_ANCHOR_TYPE,
        ).forEach { assertTrue("type $it", WebFeel.consumesLongPress(it)) }
    }

    @Test fun longPressStaysOnText() {
        listOf(
            HitTestResult.UNKNOWN_TYPE,
            HitTestResult.EDIT_TEXT_TYPE,
            HitTestResult.PHONE_TYPE,
            HitTestResult.EMAIL_TYPE,
            HitTestResult.GEO_TYPE,
        ).forEach { assertFalse("type $it", WebFeel.consumesLongPress(it)) }
    }
}
