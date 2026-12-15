import XCTest
@testable import MSASCore

final class ViewportTests: XCTestCase {
    func testFollowKeepsNewestCandleInView() {
        var v = ChartViewport()
        v.totalChanged(100)
        XCTAssertEqual(v.range(total: 100)?.upperBound, 99)
        v.totalChanged(101)
        XCTAssertEqual(v.range(total: 101)?.upperBound, 100)
    }

    func testPannedViewDoesNotJumpOnNewCandle() {
        var v = ChartViewport()
        v.totalChanged(100)
        v.pan(candles: 20, total: 100)
        XCTAssertFalse(v.follow)
        let edge = v.rightEdge
        v.totalChanged(101); v.totalChanged(102)
        XCTAssertEqual(v.rightEdge, edge)
    }

    func testPanBackToEdgeReenablesFollow() {
        var v = ChartViewport()
        v.totalChanged(100)
        v.pan(candles: 20, total: 100)
        v.pan(candles: -20, total: 100)
        XCTAssertTrue(v.follow)
        XCTAssertEqual(v.rightEdge, ChartViewport.liveEdge(total: 100))
    }

    func testPanClampsAtOldestCandle() {
        var v = ChartViewport(visibleCount: 50)
        v.totalChanged(100)
        v.pan(candles: 10_000, total: 100)
        XCTAssertEqual(v.range(total: 100)?.lowerBound, 0)
    }

    func testZoomBoundsAndAnchor() {
        var v = ChartViewport(visibleCount: 80)
        v.totalChanged(500)
        v.zoom(scale: 100, anchor: 0.5, total: 500)
        XCTAssertEqual(v.visibleCount, ChartViewport.minVisible)
        v.zoom(scale: 0.0001, anchor: 0.5, total: 500)
        XCTAssertEqual(v.visibleCount, ChartViewport.maxVisible)
    }

    func testToggleFollowJumpsToLive() {
        var v = ChartViewport()
        v.totalChanged(100)
        v.pan(candles: 30, total: 100)
        v.setFollow(true, total: 100)
        XCTAssertEqual(v.rightEdge, ChartViewport.liveEdge(total: 100))
    }

    func testEmptyHasNoRange() { XCTAssertNil(ChartViewport().range(total: 0)) }
}
