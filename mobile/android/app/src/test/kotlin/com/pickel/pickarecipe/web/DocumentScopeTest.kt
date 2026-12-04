package com.pickel.pickarecipe.web

import org.junit.Assert.assertEquals
import org.junit.Test

class DocumentScopeTest {
    @Test
    fun aGoneDocumentClosesEachDialogItOpenedOnce() {
        val scope = DocumentScope()
        val closed = mutableListOf<String>()
        scope.onGone { closed += "menu" }
        scope.onGone { closed += "confirm" }
        scope.reset()
        scope.reset()
        assertEquals(listOf("menu", "confirm"), closed)
    }

    @Test
    fun aDialogThatClosedByItselfIsForgotten() {
        val scope = DocumentScope()
        val closed = mutableListOf<String>()
        val forget = scope.onGone { closed += "sheet" }
        forget()
        forget()
        scope.reset()
        assertEquals(emptyList<String>(), closed)
    }

    @Test
    fun oneFailingCloseLeavesTheOthersToClose() {
        val scope = DocumentScope()
        val closed = mutableListOf<String>()
        scope.onGone { error("window gone") }
        scope.onGone { closed += "second" }
        scope.reset()
        assertEquals(listOf("second"), closed)
    }

    @Test
    fun aReplyOwedToAGoneDocumentNeverReachesTheNextOne() {
        val scope = DocumentScope()
        val sent = mutableListOf<String>()
        val early = scope.guard<String> { sent += it }
        early("now")
        scope.reset()
        early("after the crash")
        scope.guard<String> { sent += it }("new document")
        assertEquals(listOf("now", "new document"), sent)
    }

    @Test
    fun theGenerationCountsDocuments() {
        val scope = DocumentScope()
        assertEquals(0L, scope.generation)
        scope.reset()
        assertEquals(1L, scope.generation)
    }

    @Test
    fun aDialogOpenedByTheNextDocumentStaysWhenTheOldOnesClose() {
        val scope = DocumentScope()
        val closed = mutableListOf<String>()
        scope.onGone { closed += "old" }
        scope.reset()
        scope.onGone { closed += "new" }
        assertEquals(listOf("old"), closed)
    }
}
