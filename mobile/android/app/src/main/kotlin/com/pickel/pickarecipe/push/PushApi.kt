package com.pickel.pickarecipe.push

/** A push change that did not happen; [code] is one the web translates (AGENTS.md, `push.enable`). */
class PushFailure(val code: String) : Exception(code) {
    companion object {
        const val PERMISSION_DENIED = "permission_denied"
        const val UNAVAILABLE = "push_unavailable"
        const val NETWORK = "network"
        const val FAILED = "failed"
        const val NOT_ALLOWED = "push_endpoint_not_allowed"
    }
}

/** What the handshake says this server's push policy accepts. */
data class ServerPush(val unifiedPush: Boolean, val relayOrigins: List<String>)

/** The server's push routes (`/api/push/...`), under the app's Bearer session, plus its handshake. */
interface PushServerApi {
    suspend fun options(server: String): ServerPush

    /** The VAPID public key; empty when the server cannot send notifications. */
    suspend fun vapidKey(server: String): String

    suspend fun subscribe(server: String, endpoint: String, keys: PushKeys, lang: String)

    suspend fun unsubscribe(server: String, endpoint: String)

    suspend fun language(server: String, endpoint: String, lang: String)
}

/** The push relay's `POST /register/challenge` and `POST /register` (push-relay/README.md); never sent the Bearer token. */
interface RelayApi {
    /** Asks the relay to send this FCM [token] a nonce; throws [PushFailure.NETWORK] without an answer. */
    suspend fun challenge(origin: String, token: String, vapidKey: String, appId: String): ChallengeAnswer

    /** The sealed `https://<relay>/push/<id>` endpoint for this FCM [token] and the server's [vapidKey]. */
    suspend fun register(origin: String, token: String, vapidKey: String, appId: String, proof: String?): String
}
