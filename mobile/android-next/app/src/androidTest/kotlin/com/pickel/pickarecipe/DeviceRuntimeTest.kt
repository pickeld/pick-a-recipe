package com.pickel.pickarecipe

import androidx.test.ext.junit.runners.AndroidJUnit4
import com.pickel.pickarecipe.server.URL_VECTORS
import com.pickel.pickarecipe.server.normaliseServerUrl
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith

/**
 * The JVM tests again, on Android's runtime: its ICU regex rejected `(?U)` and
 * matches Unicode digits with `\d`, neither of which the JVM shows.
 */
@RunWith(AndroidJUnit4::class)
class DeviceRuntimeTest {
    @Test
    fun normalisesTheSharedVectors() {
        val wrong = URL_VECTORS.mapNotNull { (input, expected) ->
            normaliseServerUrl(input).takeIf { it != expected }?.let { "$input -> $it, want $expected" }
        }
        assertEquals(emptyList<String>(), wrong)
    }
}
