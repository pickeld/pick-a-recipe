package com.pickel.pickarecipe.bridge.handlers

import com.pickel.pickarecipe.bridge.BridgeCodec
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.bridge.BridgeHandlers

/**
 * P2-2: every handler registered with [BridgeHandlers]; each lives in its own file.
 * `download.save` is not here: `WebPage` answers it through `PageFiles` (P1-4e), with the
 * sending frame's own reply proxy, before a message reaches the registry. Root `app` events
 * reach it too; the shell answers the ones without a handler itself.
 */
object ChromeHandlers {
    val ALL: Map<String, BridgeHandler> = mapOf(
        BridgeHandlers.key("alert", "confirm") to DialogHandlers.confirm,
        BridgeHandlers.key("menu", "show") to DialogHandlers.menu,
        BridgeHandlers.key("select", "show") to DialogHandlers.select,
        BridgeHandlers.key("share", "open") to ShareHandler,
        BridgeHandlers.key("browser", "open") to BrowserHandler, // level 1; YouTube links go to the app
        BridgeHandlers.key("clipboard", "write") to ClipboardHandler,
        BridgeHandlers.key("haptic", "play") to HapticHandler,
        BridgeHandlers.key("theme", "set") to ThemeHandler,
        BridgeHandlers.key("wakeLock", "set") to WakeLockHandler,
        BridgeHandlers.key("timers", "start") to TimerHandlers.start,
        BridgeHandlers.key("timers", "toggle") to TimerHandlers.toggle,
        BridgeHandlers.key("timers", "add") to TimerHandlers.add,
        BridgeHandlers.key("timers", "remove") to TimerHandlers.remove,
        BridgeHandlers.key("timers", "list") to TimerHandlers.list,
        BridgeHandlers.key("push", "status") to PushHandlers.status, // P2-9, level 3
        BridgeHandlers.key("push", "enable") to PushHandlers.enable,
        BridgeHandlers.key("push", "disable") to PushHandlers.disable,
        BridgeHandlers.key("push", "language") to PushHandlers.language,
        BridgeHandlers.key("voice", "status") to VoiceHandlers.status, // wave 2, level 4
        BridgeHandlers.key("voice", "speak") to VoiceHandlers.speak,
        BridgeHandlers.key("voice", "listen") to VoiceHandlers.listen,
        BridgeHandlers.key("voice", "stop") to VoiceHandlers.stop,
        BridgeHandlers.key("voice", "downloadModel") to VoiceHandlers.downloadModel,
        BridgeHandlers.key("voice", "openSettings") to VoiceHandlers.openSettings,
        BridgeHandlers.key(BridgeCodec.APP, "localeChanged") to LocaleHandler(), // P1-9
    )

    fun registry() = BridgeHandlers(ALL)
}
