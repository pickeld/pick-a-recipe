package com.pickarecipe.spike.navigator

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class UserAgentTest {
    private val stock = "Mozilla/5.0 (Linux; Android 15; sdk_gphone64_x86_64 Build/AE3A.240806.036; wv) " +
        "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/133.0.6943.137 Mobile Safari/537.36"

    // NavigationInstrumentedTest.UA_PATTERN and ui/frontend/src/lib/native/app-mode.ts APP_UA_PATTERN.
    private val harnessPattern = Regex("^Mozilla/5\\.0 .*Chrome/[0-9.]+.* PickARecipeApp/[0-9]+(\\.[0-9]+)* \\(android; bridge [0-9]+\\)$")
    private val webPattern = Regex("\\bPickARecipeApp/(\\d+(?:\\.\\d+)*) \\((ios|android); bridge (\\d+)\\)")

    @Test
    fun appendsTheSuffixToTheStockAgent() {
        val ua = UserAgent.build(stock, "1")
        assertEquals("$stock PickARecipeApp/1 (android; bridge 1)", ua)
        assertTrue(harnessPattern.matches(ua))
        val match = webPattern.find(ua)!!
        assertEquals(listOf("1", "android", "1"), match.groupValues.drop(1))
    }

    @Test
    fun keepsExactlyOneSpaceBeforeTheSuffix() {
        assertEquals("$stock PickARecipeApp/12.3 (android; bridge 2)", UserAgent.build("$stock  ", "12.3", 2))
    }

    @Test
    fun rejectsANonNumericBuild() {
        assertThrows(IllegalArgumentException::class.java) { UserAgent.build(stock, "1.0-debug") }
    }
}
