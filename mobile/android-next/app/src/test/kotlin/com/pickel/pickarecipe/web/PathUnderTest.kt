package com.pickel.pickarecipe.web

import org.junit.Assert.assertEquals
import org.junit.Test

class PathUnderTest {
    @Test
    fun keepsPathAndQueryUnderTheServer() {
        assertEquals("/library/1?x=2", pathUnder("https://r.example", "https://r.example/library/1?x=2#notes"))
        assertEquals("/", pathUnder("https://r.example", "https://r.example"))
        assertEquals("/?q", pathUnder("https://r.example", "https://r.example?q"))
        assertEquals("/library", pathUnder("https://r.example/recipes", "https://r.example/recipes/library"))
        assertEquals("/x", pathUnder("https://r.example", "https://r.example:8443/x"))
    }
}
