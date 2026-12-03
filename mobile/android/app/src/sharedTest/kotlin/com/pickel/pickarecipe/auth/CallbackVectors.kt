package com.pickel.pickarecipe.auth

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

private object Fixtures

/** A file from contracts/fixtures, which both test source sets carry as resources. */
fun fixtureText(name: String): String = Fixtures::class.java.classLoader!!.getResource(name)!!.readText()

/** contracts/fixtures/auth-callback.v1.json as (uri, expected parse) pairs. */
fun callbackVectors(): List<Pair<String, AuthCallback?>> =
    Json.parseToJsonElement(fixtureText("auth-callback.v1.json")).jsonArray.map { it.jsonObject }.map { row ->
        row.getValue("uri").jsonPrimitive.content to (row["expect"] as? JsonObject)?.let(::expected)
    }

/** The vectors [parseAuthCallback] gets wrong, as "uri -> actual, want expected". */
fun wrongCallbackVectors(): List<String> = callbackVectors().mapNotNull { (uri, expected) ->
    val actual = parseAuthCallback(uri)
    if (actual == expected) null else "$uri -> $actual, want $expected"
}

private fun expected(row: JsonObject): AuthCallback {
    val state = row["state"]?.takeUnless { it == JsonNull }?.jsonPrimitive?.contentOrNull
    return when (row.getValue("kind").jsonPrimitive.content) {
        "code" -> AuthCallback.Code(row.getValue("code").jsonPrimitive.content, state!!)
        else -> AuthCallback.Error(row.getValue("error").jsonPrimitive.content, state)
    }
}
