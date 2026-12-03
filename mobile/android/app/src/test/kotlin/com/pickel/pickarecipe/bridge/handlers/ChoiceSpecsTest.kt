package com.pickel.pickarecipe.bridge.handlers

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Payloads as `ui/frontend/e2e/native-chrome/app-mode.spec.ts` sends them. */
class ChoiceSpecsTest {
    private fun json(raw: String) = Json.parseToJsonElement(raw) as JsonObject

    @Test
    fun parsesTheDeleteConfirmation() {
        val spec = ConfirmSpec.parse(json("""{"title":"Delete this recipe?","message":"Gone for everyone.","confirmLabel":"Delete","cancelLabel":"Cancel","destructive":true,"metadata":{"url":"","v":2}}"""))
        assertEquals(ConfirmSpec("Delete this recipe?", "Gone for everyone.", "Delete", "Cancel", destructive = true), spec)
        assertEquals(json("""{"confirmed":true}"""), ConfirmSpec.reply(true))
        assertEquals(json("""{"confirmed":false}"""), ConfirmSpec.reply(false))
    }

    @Test
    fun aConfirmationNeedsItsLabelsAndTheDestructiveFlag() {
        assertNull(ConfirmSpec.parse(json("""{"title":"T","confirmLabel":"OK","cancelLabel":"No"}""")))
        assertNull(ConfirmSpec.parse(json("""{"title":"T","confirmLabel":"OK","destructive":false}""")))
        assertNull(ConfirmSpec.parse(json("""{"title":"T","confirmLabel":"OK","cancelLabel":"No","destructive":"yes"}""")))
        assertNull(ConfirmSpec.parse(json("""{"title":"T","confirmLabel":"OK","cancelLabel":"No","destructive":false}"""))?.message)
    }

    @Test
    fun parsesTheRecipeMenuWithSections() {
        val spec = ChoiceSpec.menu(json("""{"items":[
            {"id":"0","label":"Edit","section":0},
            {"id":"3","label":"Copy share link","section":1,"checked":false},
            {"id":"5","label":"More","section":1,"submenu":true,"disabled":true},
            {"id":"11","label":"Delete","section":3,"destructive":true}]}"""))!!
        assertNull(spec.title)
        assertEquals(listOf("0", "3", "5", "11"), spec.rows.map { it.key })
        assertEquals(ChoiceRow("5", "More", section = 1, disabled = true, submenu = true), spec.rows[2])
        assertEquals(false, spec.rows[1].checked)
        assertNull(spec.rows[0].checked)
        assertTrue(spec.rows[3].destructive)
        assertEquals(listOf(false, true, false, true), spec.rows.indices.map(spec::startsSection))
    }

    @Test
    fun aMenuRepliesTheChosenIdOrNull() {
        val spec = ChoiceSpec.menu(json("""{"title":"Sort","items":[{"id":"0","label":"A","section":0},{"id":"1","label":"B","section":0,"disabled":true}]}"""))!!
        assertEquals("Sort", spec.title)
        assertEquals(JsonPrimitive("0"), spec.reply("0")["id"])
        assertEquals(JsonNull, spec.reply(null)["id"])
        assertEquals(JsonNull, spec.reply("1")["id"])
        assertEquals(JsonNull, spec.reply("7")["id"])
    }

    @Test
    fun aMalformedMenuIsRefused() {
        assertNull(ChoiceSpec.menu(json("""{"items":[]}""")))
        assertNull(ChoiceSpec.menu(json("""{"items":[{"id":"0","label":"A"}]}""")))
        assertNull(ChoiceSpec.menu(json("""{"items":[{"id":"0","label":"A","section":"0"}]}""")))
        assertNull(ChoiceSpec.menu(json("""{"items":[{"id":"0","label":"A","section":1.5}]}""")))
        assertNull(ChoiceSpec.menu(json("""{"items":["separator"]}""")))
    }

    @Test
    fun parsesTheLibrarySortWithTheCurrentValueChecked() {
        val spec = ChoiceSpec.select(json("""{"title":"Sort","value":"newest","options":[
            {"value":"newest","label":"Newest"},{"value":"name","label":"Name"},{"value":"old","label":"Old","disabled":true}]}"""))!!
        assertEquals("Sort", spec.title)
        assertEquals(listOf(true, false, false), spec.rows.map { it.checked })
        assertFalse(spec.startsSection(1))
        assertEquals(json("""{"value":"name"}"""), spec.reply("name"))
        assertEquals(JsonNull, spec.reply("old")["value"])
        assertEquals(JsonNull, spec.reply(null)["value"])
    }

    @Test
    fun aSelectWithoutAValueChecksNothing() {
        val spec = ChoiceSpec.select(json("""{"options":[{"value":"a","label":"A"}]}"""))!!
        assertEquals(listOf(false), spec.rows.map { it.checked })
        assertNull(ChoiceSpec.select(json("""{"options":[{"label":"A"}]}""")))
    }
}
