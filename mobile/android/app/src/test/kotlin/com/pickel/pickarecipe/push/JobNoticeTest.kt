package com.pickel.pickarecipe.push

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** The payload ui/push.py sends: `{title, body, url, tag}`. */
class JobNoticeTest {
    private fun parse(text: String) = JobNotice.parse(text.encodeToByteArray())

    @Test
    fun readsTheServersPayload() {
        val notice = parse("""{"title":"המתכון נשמר","body":"Soup was added to Library.","url":"/jobs/abc","tag":"job-abc"}""")
        assertEquals(JobNotice("המתכון נשמר", "Soup was added to Library.", "/jobs/abc", "job-abc"), notice)
    }

    @Test
    fun anUnsafeLinkOpensTheStartPage() {
        listOf("//evil.test/x", "https://evil.test/", "/auth/app-session?code=x", "/logout", "jobs/1", "/a\\b")
            .forEach { assertEquals("accepted $it", "/", parse("""{"url":${kotlinx.serialization.json.JsonPrimitive(it)}}""")?.path) }
        assertEquals("/", parse("""{"title":"t"}""")?.path)
    }

    @Test
    fun boundsTextAndFallsBackToTheDefaultTag() {
        val notice = parse("""{"title":"${"t".repeat(500)}","body":"${"b".repeat(900)}","tag":"${"x".repeat(129)}"}""")!!
        assertEquals(120, notice.title.length)
        assertEquals(300, notice.body.length)
        assertEquals("pick-a-recipe", notice.tag)
        assertEquals("pick-a-recipe", parse("""{"tag":""}""")?.tag)
        assertEquals("", parse("""{"title":7}""")?.title)
    }

    @Test
    fun anythingButAnObjectIsDropped() {
        listOf("", "[]", "\"x\"", "{", "null").forEach { assertNull("accepted $it", parse(it)) }
    }
}
