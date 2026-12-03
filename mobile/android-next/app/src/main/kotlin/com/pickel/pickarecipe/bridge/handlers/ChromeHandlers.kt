package com.pickel.pickarecipe.bridge.handlers

import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.bridge.BridgeHandlers

/**
 * P2-2: every handler registered with [BridgeHandlers]; each lives in its own file.
 * `download.save` is not here: `WebPage` answers it through `PageFiles` (P1-4e), with the
 * sending frame's own reply proxy, before a message reaches the registry.
 */
object ChromeHandlers {
    val ALL: Map<String, BridgeHandler> = mapOf(
        BridgeHandlers.key("alert", "confirm") to DialogHandlers.confirm,
        BridgeHandlers.key("menu", "show") to DialogHandlers.menu,
        BridgeHandlers.key("select", "show") to DialogHandlers.select,
        BridgeHandlers.key("share", "open") to ShareHandler,
        BridgeHandlers.key("clipboard", "write") to ClipboardHandler,
        BridgeHandlers.key("haptic", "play") to HapticHandler,
        BridgeHandlers.key("theme", "set") to ThemeHandler,
        BridgeHandlers.key("wakeLock", "set") to WakeLockHandler,
    )

    fun registry() = BridgeHandlers(ALL)
}
