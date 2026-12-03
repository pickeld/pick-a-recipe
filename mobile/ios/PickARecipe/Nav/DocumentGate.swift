import Foundation

/// When one document may take unsolicited emits: after `didFinish` and that document's
/// first `visitRendered`. Not on `visitStarted`, which `native-navigation-host.tsx`
/// posts before it installs `navigate`, and not on visibility: Android's standby went
/// "ready" early and adopted the wrong screen (#155). Replies never wait for this.
struct DocumentGate<Event: Hashable> {
    private var finished = false
    private var rendered = false
    private var queued: [Event] = []

    var isReady: Bool { finished && rendered }

    /// `didFinish`; returns the queued events to send now, each once, in order.
    mutating func finish() -> [Event] { becomeReady { $0.finished = true } }

    /// `visitRendered`; returns the queued events to send now.
    mutating func render() -> [Event] { becomeReady { $0.rendered = true } }

    /// True when ready: send it now. Otherwise it is queued once; a repeat is dropped.
    mutating func enqueue(_ event: Event) -> Bool {
        if isReady { return true }
        if !queued.contains(event) { queued.append(event) }
        return false
    }

    /// A new document or a dead web process: nothing the old document missed applies.
    mutating func reset() {
        finished = false
        rendered = false
        queued = []
    }

    private mutating func becomeReady(_ change: (inout Self) -> Void) -> [Event] {
        let was = isReady
        change(&self)
        guard !was, isReady else { return [] }
        defer { queued = [] }
        return queued
    }
}
