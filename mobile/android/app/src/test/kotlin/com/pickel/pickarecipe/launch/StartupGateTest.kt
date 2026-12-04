package com.pickel.pickarecipe.launch

import com.pickel.pickarecipe.server.HandshakeResponse
import com.pickel.pickarecipe.server.HandshakeResponse.Body
import com.pickel.pickarecipe.server.fixture
import com.pickel.pickarecipe.server.minBuild
import com.pickel.pickarecipe.server.range
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Test

class StartupGateTest {
    private data class Row(val response: HandshakeResponse, val build: Int, val debug: Boolean, val expected: String)

    private fun verdict(row: Row) = when (val v = StartupGate.evaluate(row.response, row.build, row.debug)) {
        is GateVerdict.Blocked -> v.reason.name
        is GateVerdict.Compatible -> if (v.skippedMinBuild) "Compatible (min build skipped)" else "Compatible"
    }

    @Test
    fun appliesTheGatesInOrder() {
        val minSix = "min_app_build" to minBuild(6)
        val rows = listOf(
            Row(HandshakeResponse.Failed(tls = false), 5, false, "Unreachable"),
            Row(HandshakeResponse.Failed(tls = true), 5, false, "Tls"),
            Row(HandshakeResponse.NotFound, 5, false, "ServerTooOld"),
            Row(HandshakeResponse.TooLarge, 5, false, "NotRecognized"),
            Row(Body("{}"), 5, false, "NotRecognized"),
            Row(Body(fixture("schema" to JsonPrimitive(2))), 5, false, "UpdateApp"),
            Row(Body(fixture()), 5, false, "Compatible"),
            Row(Body(fixture("min_app_build" to minBuild(5))), 5, false, "Compatible"),
            Row(Body(fixture(minSix)), 5, false, "UpdateApp"),
            Row(Body(fixture(minSix)), 5, true, "Compatible (min build skipped)"),
            Row(Body(fixture("bridge_api" to range(0, 0))), 5, false, "UpdateServer"),
            Row(Body(fixture("bridge_api" to range(5, 6))), 5, true, "UpdateApp"),
            // A server still on level 1 serves pages that never use level 2; the app keeps speaking 1.
            Row(Body(fixture("bridge_api" to range(1, 1))), 5, false, "Compatible"),
            Row(Body(fixture("bridge_api" to range(2, 2))), 5, false, "Compatible"),
            Row(Body(fixture("bridge_api" to range(3, 3))), 5, false, "Compatible"),
            Row(Body(fixture("bridge_api" to range(4, 4))), 5, false, "Compatible"),
            Row(Body(fixture("bridge_api" to range(0, 1))), 5, false, "Compatible"),
            Row(Body(fixture("bridge_api" to range(1, 4))), 5, false, "Compatible"),
            Row(Body(fixture(minSix, "bridge_api" to range(0, 0))), 5, false, "UpdateApp"),
            Row(Body(fixture(minSix, "bridge_api" to range(0, 0))), 5, true, "UpdateServer"),
        )
        rows.forEach { assertEquals(it.toString(), it.expected, verdict(it)) }
    }
}
