package com.pickel.pickarecipe.server

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put

/** The P0-6 fixture, with top-level keys replaced or (for null) removed. */
fun fixture(vararg changes: Pair<String, JsonElement?>): String {
    val text = BridgeRange::class.java.classLoader!!.getResource("handshake.v1.json")!!.readText()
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
