package com.pickel.pickarecipe.launch

import com.pickel.pickarecipe.server.APP_BRIDGE_LEVEL
import com.pickel.pickarecipe.server.APP_MIN_BRIDGE_LEVEL
import com.pickel.pickarecipe.server.Handshake
import com.pickel.pickarecipe.server.HandshakeResponse
import com.pickel.pickarecipe.server.ParsedHandshake
import com.pickel.pickarecipe.server.parseHandshake

enum class BlockReason(val canChangeServer: Boolean = true) {
    StorageRead,
    StorageWrite,
    Unreachable,
    Tls,
    ServerTooOld,
    NotRecognized,
    UpdateApp,
    UpdateServer,
    WebView(canChangeServer = false),
    MobileAuthUnavailable,
    NoAuthMethods,
    AuthStorage,
}

sealed interface GateVerdict {
    /** [skippedMinBuild] is set when a debug build ignored `min_app_build.android`. */
    data class Compatible(val handshake: Handshake, val skippedMinBuild: Boolean) : GateVerdict

    data class Blocked(val reason: BlockReason) : GateVerdict
}

/** Protocol compatibility only; storage and the WebView check come after it. */
object StartupGate {
    fun evaluate(response: HandshakeResponse, versionCode: Int, debug: Boolean): GateVerdict {
        val body = when (response) {
            is HandshakeResponse.Failed -> return blocked(if (response.tls) BlockReason.Tls else BlockReason.Unreachable)
            HandshakeResponse.NotFound -> return blocked(BlockReason.ServerTooOld)
            HandshakeResponse.TooLarge -> return blocked(BlockReason.NotRecognized)
            is HandshakeResponse.Body -> response.text
        }
        val handshake = when (val parsed = parseHandshake(body)) {
            ParsedHandshake.NewerSchema -> return blocked(BlockReason.UpdateApp)
            ParsedHandshake.Malformed -> return blocked(BlockReason.NotRecognized)
            is ParsedHandshake.Valid -> parsed.handshake
        }
        return compatibility(handshake, versionCode, debug)
    }

    /** The gates a readable handshake still has to pass; the P3-2 resume check applies them too. */
    fun compatibility(handshake: Handshake, versionCode: Int, debug: Boolean): GateVerdict {
        val belowMinBuild = handshake.minAppBuild.android > versionCode
        return when {
            belowMinBuild && !debug -> blocked(BlockReason.UpdateApp)
            handshake.bridgeApi.max < APP_MIN_BRIDGE_LEVEL -> blocked(BlockReason.UpdateServer)
            handshake.bridgeApi.min > APP_BRIDGE_LEVEL -> blocked(BlockReason.UpdateApp)
            else -> GateVerdict.Compatible(handshake, skippedMinBuild = belowMinBuild)
        }
    }

    private fun blocked(reason: BlockReason) = GateVerdict.Blocked(reason)
}
