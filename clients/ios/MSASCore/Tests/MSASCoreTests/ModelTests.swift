import XCTest
@testable import MSASCore

enum Fixture {
    static func data(_ name: String, _ ext: String = "json") throws -> Data {
        let url = try XCTUnwrap(Bundle.module.url(forResource: name, withExtension: ext, subdirectory: "Fixtures"))
        return try Data(contentsOf: url)
    }
}

final class ModelTests: XCTestCase {
    func testSnapshotDecodes() throws {
        let s = try MSASJSON.decoder.decode(Snapshot.self, from: Fixture.data("snapshot"))
        XCTAssertEqual(s.candles.count, 3)
        XCTAssertEqual(s.candles[0].openMs, 1750204800000)
        XCTAssertNil(s.candles[1].volume)               // null stays nil, never 0
        XCTAssertEqual(s.candles[2].revision, 2)
        XCTAssertEqual(s.meta.lineageId, "L1")
        XCTAssertEqual(s.live.subscriptionId, "binance:BTCUSDT:M15")
        XCTAssertEqual(s.live.lastEventId, 10)
        XCTAssertEqual(s.live.freshnessMs, 1200)
        XCTAssertEqual(s.live.partial?.index, 3)
        XCTAssertEqual(s.live.status, "live")
    }

    func testClosedEventDecodes() throws {
        let e = try MSASJSON.decoder.decode(LiveEvent.self, from: Fixture.data("event_closed"))
        XCTAssertEqual(e.kind, .closed)
        XCTAssertEqual(e.id, 11)
        XCTAssertEqual(e.boot, "B1")
        XCTAssertEqual(e.finality, "final_native")
        XCTAssertEqual(e.candle?.index, 3)
        XCTAssertEqual(e.transport, "ws")
        XCTAssertEqual(e.source?.priceBasis, "last")
        XCTAssertNil(e.cursor)
    }

    func testResyncFrameDecodes() throws {
        let e = try MSASJSON.decoder.decode(LiveEvent.self, from: Data(#"{"type":"resync","reason":"events not replayable"}"#.utf8))
        XCTAssertEqual(e.kind, .resync)
        XCTAssertNil(e.id)
        XCTAssertEqual(e.reason, "events not replayable")
    }

    func testFeedStatusDecodes() throws {
        let e = try MSASJSON.decoder.decode(LiveEvent.self, from: Data(#"{"id":12,"boot":"B1","type":"feed.status","status":"delayed","detail":"slow"}"#.utf8))
        XCTAssertEqual(e.status, "delayed")
    }

    func testRetractedRecordIsMarked() throws {
        func record(_ status: String) throws -> SignalRecord {
            try MSASJSON.decoder.decode(SignalRecord.self, from: Data(#"{"id":"n_1","kind":"mss_reversal","status":"\#(status)"}"#.utf8))
        }
        XCTAssertTrue(try record("retract").isRetracted)
        XCTAssertEqual(try record("retract").correctionBadgeKey, "retracted")
        XCTAssertFalse(try record("update").isRetracted)
        XCTAssertEqual(try record("update").correctionBadgeKey, "updated")
        XCTAssertNil(try record("new").correctionBadgeKey)
    }

    func testSignalsDecode() throws {
        let r = try MSASJSON.decoder.decode(SignalsResponse.self, from: Fixture.data("signals"))
        let rec = try XCTUnwrap(r.signals.first).record
        XCTAssertEqual(rec.kind, "mss_reversal")
        XCTAssertEqual(rec.signal?.label, "S+")
        XCTAssertEqual(rec.levels?.mh, 106.0)
        XCTAssertEqual(rec.levels?.ml, 99.0)
        XCTAssertNil(rec.levels?.internalHigh)
        XCTAssertEqual(rec.levels?.internalLow, 101.0)
        XCTAssertEqual(rec.trend?.main, "up")
        XCTAssertEqual(rec.candle?.index, 2)
        XCTAssertEqual(rec.text?.text(.en)?.short.hasPrefix("[BINANCE]"), true)
        XCTAssertEqual(rec.provisional?.levels, true)
    }

    func testUnknownFieldsIgnored() throws {
        let e = try MSASJSON.decoder.decode(LiveEvent.self, from: Data(#"{"type":"gap.detected","id":3,"future_field":{"a":1}}"#.utf8))
        XCTAssertEqual(e.kind, .gap)
    }
}
