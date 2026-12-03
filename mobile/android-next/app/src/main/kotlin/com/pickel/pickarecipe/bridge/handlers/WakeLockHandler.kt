package com.pickel.pickarecipe.bridge.handlers

import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.cook.WakeLock
import com.pickel.pickarecipe.cook.WakeLockRequest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** `wakeLock.set`'s payload, or null when `enabled` is not a boolean or `leaseId` is empty. */
fun wakeLockRequest(data: JsonObject): WakeLockRequest? {
    val enabled = data.flag("enabled") ?: return null
    val leaseId = data.text("leaseId")?.takeIf { it.isNotEmpty() } ?: return null
    return WakeLockRequest(enabled, leaseId)
}

/**
 * P2-6 `wakeLock.set`: `{ok: true}` once the lease is held or released. Only the page on screen
 * takes one; a release is always accepted. The lease belongs to the page's current path.
 */
val WakeLockHandler = BridgeHandler { request, context, reply ->
    val lease = wakeLockRequest(request.data) ?: return@BridgeHandler reply.send(outcome("invalidPayload"))
    val lock = WakeLock.of(context.activity)
    if (!lease.enabled) {
        lock.release(context.view, lease.leaseId)
        return@BridgeHandler reply.send(outcome())
    }
    if (!context.visible) return@BridgeHandler reply.send(outcome("notVisible"))
    val url = ((request.data["metadata"] as? JsonObject)?.get("url") as? JsonPrimitive)?.content.orEmpty()
    lock.take(context.view, lease.leaseId, url)
    reply.send(outcome())
}
