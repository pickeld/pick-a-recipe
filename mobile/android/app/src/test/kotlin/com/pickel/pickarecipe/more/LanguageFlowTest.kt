package com.pickel.pickarecipe.more

import com.pickel.pickarecipe.locale.LanguageChoice
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LanguageFlowTest {
    private val applied = mutableListOf<LanguageChoice>()
    private var opened = 0
    private val flow = LanguageFlow(LanguageChoice.English, { applied += it }, { opened++ })

    @Test
    fun appliesOnlyAfterTheConfirm() {
        flow.picked(LanguageChoice.Hebrew)
        assertEquals(LanguageChange.Apply(LanguageChoice.Hebrew), flow.pending)
        assertEquals(emptyList<LanguageChoice>(), applied)
        flow.confirm()
        assertEquals(listOf(LanguageChoice.Hebrew), applied)
        assertNull(flow.pending)
        // A second confirm has nothing left to apply.
        flow.confirm()
        assertEquals(listOf(LanguageChoice.Hebrew), applied)
    }

    @Test
    fun cancelChangesNothing() {
        flow.picked(LanguageChoice.System)
        flow.cancel()
        assertNull(flow.pending)
        flow.confirm()
        assertEquals(emptyList<LanguageChoice>(), applied)
    }

    @Test
    fun theCurrentLanguageSkipsTheDialog() {
        flow.picked(LanguageChoice.English)
        assertNull(flow.pending)
        flow.confirm()
        assertEquals(emptyList<LanguageChoice>(), applied)
    }

    @Test
    fun theSystemPageOpensOnlyAfterTheConfirm() {
        flow.systemPage()
        assertEquals(LanguageChange.OpenSystemPage, flow.pending)
        assertEquals(0, opened)
        flow.cancel()
        flow.confirm()
        assertEquals(0, opened)
        flow.systemPage()
        flow.confirm()
        assertEquals(1, opened)
        assertEquals(emptyList<LanguageChoice>(), applied)
    }
}
