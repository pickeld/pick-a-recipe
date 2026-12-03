import XCTest
@testable import PickARecipe

final class NavPoliciesTests: XCTestCase {
    private let start = ContinuousClock.now

    // MARK: DocumentGate

    /// #155: `visitStarted` alone, or being visible, never opens the gate.
    func testOpensOnlyOnDidFinishAndTheFirstRender() {
        var gate = DocumentGate<String>()
        XCTAssertFalse(gate.enqueue("appResumed"))
        XCTAssertEqual(gate.finish(), [])
        XCTAssertFalse(gate.isReady)
        XCTAssertEqual(gate.render(), ["appResumed"])
        XCTAssertTrue(gate.isReady)
        XCTAssertTrue(gate.enqueue("refresh"))
        XCTAssertEqual(gate.render(), [])

        var reversed = DocumentGate<String>()
        _ = reversed.enqueue("x")
        XCTAssertEqual(reversed.render(), [])
        XCTAssertEqual(reversed.finish(), ["x"])
    }

    func testFlushesEachEventOnceInOrder() {
        var gate = DocumentGate<String>()
        for event in ["appResumed", "refresh", "appResumed", "back", "refresh"] { _ = gate.enqueue(event) }
        _ = gate.finish()
        XCTAssertEqual(gate.render(), ["appResumed", "refresh", "back"])
    }

    func testANewDocumentDropsWhatTheOldOneMissed() {
        var gate = DocumentGate<String>()
        _ = gate.finish()
        _ = gate.render()
        gate.reset()
        XCTAssertFalse(gate.isReady)
        XCTAssertFalse(gate.enqueue("old"))
        gate.reset()
        _ = gate.finish()
        XCTAssertEqual(gate.render(), [])
    }

    // MARK: BackPolicy

    func testBackGoesToTheOverlayThenTheStackThenTheSheet() {
        let table: [(overlay: Bool, depth: Int, sheet: Bool, owner: BackOwner)] = [
            (true, 3, false, .webOverlay), (true, 1, false, .webOverlay), (true, 1, true, .webOverlay),
            (false, 2, false, .stack), (false, 2, true, .stack),
            (false, 1, true, .sheet), (false, 1, false, .none), (false, 0, false, .none),
        ]
        for row in table {
            XCTAssertEqual(BackPolicy.owner(overlayOpen: row.overlay, depth: row.depth, isSheet: row.sheet), row.owner,
                           "\(row)")
        }
    }

    // MARK: ToastQueue

    private func toast(_ key: String, _ kind: Toast.Kind = .info) -> Toast { Toast(message: "m-\(key)", kind: kind, key: key) }

    func testAKeyShowsOnceAcrossWebViewsWithinTenSeconds() {
        var queue = ToastQueue()
        XCTAssertEqual(queue.offer(toast("job-1"), now: start), toast("job-1"))
        XCTAssertNil(queue.offer(toast("job-1"), now: start + .seconds(1)))
        XCTAssertEqual(queue.offer(toast("job-2"), now: start + .seconds(2)), toast("job-2"))
        XCTAssertNil(queue.offer(toast("job-1"), now: start + .milliseconds(9_999)))
        XCTAssertEqual(queue.offer(toast("job-1"), now: start + .seconds(10)), toast("job-1"))
    }

    /// #157: a later toast erased an unread error.
    func testAnErrorStaysUntilDismissedAndLaterToastsQueue() {
        var queue = ToastQueue()
        XCTAssertEqual(queue.offer(toast("e", .error), now: start), toast("e", .error))
        XCTAssertNil(queue.offer(toast("a"), now: start))
        XCTAssertNil(queue.offer(toast("b", .success), now: start))
        // Still held after the window, so the same error is not queued behind itself.
        XCTAssertNil(queue.offer(toast("e", .error), now: start + .seconds(30)))
        XCTAssertEqual(queue.current, toast("e", .error))
        XCTAssertEqual(queue.dismiss(), toast("a"))
        XCTAssertEqual(queue.dismiss(), toast("b", .success))
        XCTAssertNil(queue.dismiss())
        XCTAssertNil(queue.current)
    }

    /// Once the first error is dismissed, later arrivals stay behind the queued second one.
    func testArrivalsKeepTheirOrderBehindTheBacklog() {
        var queue = ToastQueue()
        _ = queue.offer(toast("e1", .error), now: start)
        XCTAssertNil(queue.offer(toast("a"), now: start))
        XCTAssertNil(queue.offer(toast("e2", .error), now: start))
        XCTAssertEqual(queue.dismiss(), toast("a"))
        XCTAssertNil(queue.offer(toast("b"), now: start + .seconds(1)))
        XCTAssertNil(queue.offer(toast("c"), now: start + .seconds(2)))
        XCTAssertEqual(queue.dismiss(), toast("e2", .error))
        XCTAssertEqual(queue.dismiss(), toast("b"))
        XCTAssertEqual(queue.dismiss(), toast("c"))
        XCTAssertNil(queue.dismiss())
        XCTAssertEqual(queue.offer(toast("d"), now: start + .seconds(3)), toast("d"))
    }

    func testAnInfoToastIsReplacedByTheNext() {
        var queue = ToastQueue()
        _ = queue.offer(toast("a"), now: start)
        XCTAssertEqual(queue.offer(toast("e", .error), now: start), toast("e", .error))
        XCTAssertEqual(queue.current, toast("e", .error))
    }

    func testParsesToastShow() {
        XCTAssertEqual(Toast(data: ["message": "Saved", "kind": "success", "key": "k"]),
                       Toast(message: "Saved", kind: .success, key: "k"))
        XCTAssertNil(Toast(data: ["message": "Saved", "kind": "loud", "key": "k"]))
        XCTAssertNil(Toast(data: ["message": "", "kind": "info", "key": "k"]))
        XCTAssertNil(Toast(data: ["message": "Saved", "kind": "info"]))
    }

    // MARK: Retention

    func testTrimsTheLeastRecentlyShownDeepScreen() {
        var retention = Retention<String>(cap: 3)
        retention.touch("root", isRoot: true)
        retention.touch("a")
        retention.touch("b")
        retention.touch("a")
        XCTAssertEqual(retention.trimCandidates(protected: ["a"]), [])
        retention.touch("c")
        XCTAssertEqual(retention.trimCandidates(protected: ["c"]), ["b"])
        XCTAssertEqual(retention.loadedCount, 3)
        retention.touch("b")
        XCTAssertEqual(retention.trimCandidates(protected: ["b"]), ["a"])
    }

    func testNeverTrimsRootsOrTheVisibleScreen() {
        var retention = Retention<String>(cap: 1)
        retention.touch("extract", isRoot: true)
        retention.touch("library", isRoot: true)
        retention.touch("recipe")
        XCTAssertEqual(retention.trimCandidates(protected: ["recipe"]), [])
        retention.remove("recipe")
        XCTAssertEqual(retention.loadedCount, 2)
        retention.touch("job")
        retention.touch("cook")
        XCTAssertEqual(retention.trimAll(protected: []), ["job", "cook"])
        XCTAssertEqual(retention.loadedCount, 2)
        XCTAssertEqual(Retention<Int>().cap, 8)
    }

    // MARK: ScrollRestore

    func testRetriesUntilTheOffsetIsReachedOrTheCapPasses() {
        var restore = ScrollRestore(target: 800, now: start)
        XCTAssertEqual(restore.step(current: 0, now: start), 800)
        XCTAssertEqual(restore.step(current: 420, now: start + .seconds(1)), 800)
        XCTAssertNil(restore.step(current: 799.5, now: start + .seconds(2)))
        XCTAssertNil(restore.step(current: 0, now: start + .seconds(3)))

        var capped = ScrollRestore(target: 800, now: start)
        XCTAssertEqual(capped.step(current: 10, now: start + .milliseconds(14_900)), 800)
        XCTAssertNil(capped.step(current: 10, now: start + .seconds(15)))
    }

    func testATouchNewDocumentOrLaterVisitCancels() {
        var restore = ScrollRestore(target: 800, now: start)
        restore.cancel()
        XCTAssertNil(restore.step(current: 0, now: start))
    }
}
