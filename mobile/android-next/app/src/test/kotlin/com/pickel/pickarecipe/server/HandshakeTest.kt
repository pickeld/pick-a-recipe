package com.pickel.pickarecipe.server

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** The P0-6 fixture, with top-level keys replaced or (for null) removed. */
fun fixture(vararg changes: Pair<String, JsonElement?>): String {
    val text = HandshakeTest::class.java.getResource("/handshake.v1.json")!!.readText()
    val map = Json.parseToJsonElement(text).jsonObject.toMutableMap()
    changes.forEach { (key, value) -> if (value == null) map.remove(key) else map[key] = value }
    return JsonObject(map).toString()
}

fun range(min: Int, max: Int) = buildJsonObject {
    put("min", min)
    put("max", max)
}

fun minBuild(android: Int) = buildJsonObject {
    put("ios", 0)
    put("android", android)
}

class HandshakeTest {
    @Test
    fun readsTheFixture() {
        val parsed = parseHandshake(fixture()) as ParsedHandshake.Valid
        assertEquals(BridgeRange(1, 1), parsed.handshake.bridgeApi)
        assertEquals(MinAppBuild(ios = 0, android = 0), parsed.handshake.minAppBuild)
        assertEquals(JsonPrimitive(true), parsed.handshake.features["local_auth"])
    }

    @Test
    fun ignoresAdditiveKeys() {
        val body = fixture("server_version" to JsonPrimitive("x"), "features" to buildJsonObject { put("new", "x") })
        assertTrue(parseHandshake(body) is ParsedHandshake.Valid)
        val literals = fixture().replace("\"local_auth\":true", "\"local_auth\":[1,-2.5e3,0.25,null,false,\"s\"]")
        assertTrue(parseHandshake(literals) is ParsedHandshake.Valid)
    }

    @Test
    fun classifiesBadReplies() {
        val cases = mapOf(
            fixture("schema" to JsonPrimitive(2)) to ParsedHandshake.NewerSchema,
            fixture("schema" to JsonPrimitive(0)) to ParsedHandshake.Malformed,
            fixture("schema" to JsonPrimitive("1")) to ParsedHandshake.Malformed,
            fixture("schema" to JsonPrimitive(1.5)) to ParsedHandshake.Malformed,
            fixture("schema" to null) to ParsedHandshake.Malformed,
            fixture("features" to null) to ParsedHandshake.Malformed,
            fixture("web_build" to null) to ParsedHandshake.Malformed,
            fixture("web_build" to JsonPrimitive(123)) to ParsedHandshake.Malformed,
            fixture("features" to JsonPrimitive(true)) to ParsedHandshake.Malformed,
            fixture("bridge_api" to range(2, 1)) to ParsedHandshake.Malformed,
            fixture("bridge_api" to range(-1, 1)) to ParsedHandshake.Malformed,
            fixture("bridge_api" to buildJsonObject { put("min", "1"); put("max", 1) }) to ParsedHandshake.Malformed,
            fixture("min_app_build" to minBuild(-1)) to ParsedHandshake.Malformed,
            fixture("min_app_build" to buildJsonObject { put("android", 0) }) to ParsedHandshake.Malformed,
            "<html>Pick-a-Recipe</html>" to ParsedHandshake.Malformed,
            // Unquoted words the parser would take as primitives
            fixture().replace("\"local_auth\":true", "\"local_auth\":<html>") to ParsedHandshake.Malformed,
            fixture().replace("\"local_auth\":true", "\"local_auth\":yes") to ParsedHandshake.Malformed,
            fixture().replace("\"web_build\":\"", "\"web_build\":abc,\"x\":\"") to ParsedHandshake.Malformed,
            fixture().replace("\"local_auth\":true", "\"local_auth\":[1,-2.5e3,null,{\"a\":01}]") to
                ParsedHandshake.Malformed,
            "[1]" to ParsedHandshake.Malformed,
            "" to ParsedHandshake.Malformed,
        )
        cases.forEach { (body, expected) -> assertEquals(body, expected, parseHandshake(body)) }
    }

    @Test
    fun userAgentMatchesTheWebAppPattern() {
        // APP_UA_PATTERN in ui/frontend/src/lib/native/app-mode.ts and ui/app.py.
        val pattern = Regex("""\bPickARecipeApp/(\d+(?:\.\d+)*) \((ios|android); bridge (\d+)\)""")
        val match = pattern.find(appUserAgent(26120302))!!
        assertEquals(listOf("26120302", "android", "1"), match.groupValues.drop(1))
    }
}
