package com.pickel.pickarecipe.server

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject

/** The bridge level this build speaks; contracts/bridge-contract.json `api_level`. */
const val APP_BRIDGE_LEVEL = 4

/**
 * The lowest level this build still speaks. A server whose `bridge_api.max`
 * is below it is too old (AGENTS.md "Compatibility"); one at or above it but
 * below [APP_BRIDGE_LEVEL] serves pages that never use the newer components.
 */
const val APP_MIN_BRIDGE_LEVEL = 1

/** The only handshake schema this build reads. */
const val HANDSHAKE_SCHEMA = 1

/** AGENTS.md product token. Identifies the app; it is not authentication. */
fun appUserAgent(versionCode: Int) = "PickARecipeApp/$versionCode (android; bridge $APP_BRIDGE_LEVEL)"

/** GET /api/app/handshake, schema 1 (contracts/fixtures/handshake.v1.json). */
@Serializable
data class Handshake(
    val schema: Int,
    @SerialName("web_build") val webBuild: String,
    @SerialName("bridge_api") val bridgeApi: BridgeRange,
    @SerialName("min_app_build") val minAppBuild: MinAppBuild,
    @SerialName("path_config_version") val pathConfigVersion: String,
    val features: JsonObject,
)

/** The handshake's sign-in flags; each is on only for a JSON `true`. */
data class AuthOptions(val mobileAuth: Boolean, val localAuth: Boolean, val oidc: Boolean)

fun Handshake.authOptions() = AuthOptions(flag("mobile_auth"), flag("local_auth"), flag("oidc"))

private fun Handshake.flag(name: String) =
    (features[name] as? JsonPrimitive)?.takeUnless { it.isString }?.booleanOrNull == true

@Serializable
data class BridgeRange(val min: Int, val max: Int)

@Serializable
data class MinAppBuild(val ios: Int, val android: Int)

sealed interface ParsedHandshake {
    data class Valid(val handshake: Handshake) : ParsedHandshake

    /** A well-formed reply in a schema newer than this build reads. */
    data object NewerSchema : ParsedHandshake

    data object Malformed : ParsedHandshake
}

private val json = Json { ignoreUnknownKeys = true }
// An unquoted primitive the parser took that JSON allows: true, false or a number.
private val JSON_NUMBER = Regex("-?(0|[1-9][0-9]*)(\\.[0-9]+)?([eE][+-]?[0-9]+)?")
private val INTEGER_FIELDS = mapOf("bridge_api" to listOf("min", "max"), "min_app_build" to listOf("ios", "android"))

fun parseHandshake(body: String): ParsedHandshake {
    val root = try {
        json.parseToJsonElement(body).jsonObject
    } catch (e: IllegalArgumentException) {
        return ParsedHandshake.Malformed
    }
    // The parser accepts unquoted words such as <html> as primitives; JSON doesn't.
    if (!isStrictJson(root)) return ParsedHandshake.Malformed
    val schemaValue = root["schema"] as? JsonPrimitive
    val schema = schemaValue?.takeUnless { it.isString }?.intOrNull ?: return ParsedHandshake.Malformed
    if (schema > HANDSHAKE_SCHEMA) return ParsedHandshake.NewerSchema
    if (schema < HANDSHAKE_SCHEMA) return ParsedHandshake.Malformed

    // The decoder would take "1" for an Int; the schema says integer.
    val quotedNumber = INTEGER_FIELDS.any { (parent, keys) ->
        val fields = root[parent] as? JsonObject
        fields != null && keys.any { (fields[it] as? JsonPrimitive)?.isString == true }
    }
    if (quotedNumber) return ParsedHandshake.Malformed

    // SerializationException is an IllegalArgumentException.
    val handshake = try {
        json.decodeFromJsonElement(Handshake.serializer(), root)
    } catch (e: IllegalArgumentException) {
        return ParsedHandshake.Malformed
    }
    val bridge = handshake.bridgeApi
    val builds = handshake.minAppBuild
    val valid = bridge.min in 0..bridge.max && builds.android >= 0 && builds.ios >= 0
    return if (valid) ParsedHandshake.Valid(handshake) else ParsedHandshake.Malformed
}

private fun isStrictJson(element: JsonElement): Boolean = when (element) {
    is JsonObject -> element.values.all(::isStrictJson)
    is JsonArray -> element.all(::isStrictJson)
    JsonNull -> true
    is JsonPrimitive -> element.isString || element.content == "true" || element.content == "false" ||
        JSON_NUMBER.matches(element.content)
}
