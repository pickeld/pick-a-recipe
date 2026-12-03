package com.pickel.pickarecipe.bridge.handlers

import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.bridge.BridgeHandlers

/** P2-2: every handler registered with [BridgeHandlers]; each lives in its own file. */
object ChromeHandlers {
    val ALL: Map<String, BridgeHandler> = mapOf(
        BridgeHandlers.key("alert", "confirm") to DialogHandlers.confirm,
        BridgeHandlers.key("menu", "show") to DialogHandlers.menu,
        BridgeHandlers.key("select", "show") to DialogHandlers.select,
    )

    fun registry() = BridgeHandlers(ALL)
}
