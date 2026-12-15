import XCTest
@testable import MSASCore

final class BadgeTests: XCTestCase {
    private func b(_ s: String?, _ c: ConnectionState = .streaming, age: Double? = 1, cached: Bool = false) -> Badge {
        BadgeMachine.badge(serverStatus: s, connection: c, ageSeconds: age, cached: cached)
    }

    func testLiveOnlyWhenStatusLiveAndFresh() {
        XCTAssertEqual(b("live", age: 0).kind, .live)
        XCTAssertEqual(b("live", age: 5).kind, .live)
        XCTAssertEqual(b("live", age: 5.01).kind, .delayed)
        XCTAssertEqual(b("live", age: nil).kind, .delayed)   // unknown age is never LIVE
    }

    func testServerStatusMapping() {
        XCTAssertEqual(b("delayed").kind, .delayed)
        XCTAssertEqual(b("stale").kind, .delayed)
        XCTAssertEqual(b("gap").kind, .gap)
        XCTAssertEqual(b("market_closed").kind, .marketClosed)
        XCTAssertEqual(b("reconnecting").kind, .reconnecting)
        XCTAssertEqual(b("error").kind, .offline)
        XCTAssertEqual(b("backfilling").kind, .connecting)
        XCTAssertEqual(b("something_new").kind, .delayed)     // unknown is never LIVE
        XCTAssertEqual(b(nil).kind, .delayed)
    }

    func testMarketClosedNeverShownAsStaleEvenWhenOld() {
        XCTAssertEqual(b("market_closed", age: 99999).kind, .marketClosed)
    }

    func testClientConnectionOverridesServerStatus() {
        XCTAssertEqual(b("live", .reconnecting(attempt: 1)).kind, .reconnecting)
        XCTAssertEqual(b("live", .reconnecting(attempt: 6)).kind, .offline)
        XCTAssertEqual(b("live", .loading).kind, .connecting)
        XCTAssertEqual(b("live", .offline).kind, .offline)
    }

    func testCachedSnapshotIsLabelledNotLive() {
        let badge = b("live", .streaming, age: 0, cached: true)
        XCTAssertEqual(badge, Badge(kind: .offline, cached: true))
        XCTAssertTrue(Strings.label(badge, .en).contains("cached"))
        XCTAssertFalse(Strings.label(badge, .en).contains("LIVE"))
    }

    func testLabelsBothLanguages() {
        XCTAssertEqual(Strings.label(Badge(kind: .live, cached: false), .en), "LIVE")
        XCTAssertEqual(Strings.label(Badge(kind: .marketClosed, cached: false), .vi), "THỊ TRƯỜNG ĐÓNG")
    }

    func testAgeAccumulatesFromReceipt() {
        var s = LiveState(subscriptionId: "x")
        let t0 = Date(timeIntervalSince1970: 1000)
        s.infoAt = t0; s.baseAgeMs = 1500
        XCTAssertEqual(s.ageSeconds(now: t0.addingTimeInterval(2))!, 3.5, accuracy: 0.001)
    }
}
