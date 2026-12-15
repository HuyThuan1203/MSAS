import XCTest
@testable import MSASCore

final class SSEParserTests: XCTestCase {
    private func data(_ s: String) -> Data { Data(s.utf8) }

    func testSingleEventWithIdEventData() {
        var p = SSEParser()
        let out = p.feed(data("id: 5\nevent: candle.closed\ndata: {\"a\":1}\n\n"))
        XCTAssertEqual(out, [SSEEvent(id: "5", event: "candle.closed", data: "{\"a\":1}", retry: nil)])
        XCTAssertEqual(p.lastEventID, "5")
    }

    func testEveryChunkBoundaryGivesSameResult() {
        let text = "retry: 3000\n\n: keep-alive\n\nid: 7\nevent: candle.partial\ndata: {\"x\":\"é€\"}\n\n"
        let bytes = Array(text.utf8)
        var whole = SSEParser()
        let expected = whole.feed(Data(bytes))
        XCTAssertEqual(expected.count, 1)
        for cut in 0...bytes.count {
            var p = SSEParser()
            let got = p.feed(Data(bytes[..<cut])) + p.feed(Data(bytes[cut...]))
            XCTAssertEqual(got, expected, "cut at \(cut)")
        }
        // byte-by-byte
        var p = SSEParser()
        var all: [SSEEvent] = []
        for b in bytes { all += p.feed(Data([b])) }
        XCTAssertEqual(all, expected)
    }

    func testMultiLineData() {
        var p = SSEParser()
        let out = p.feed(data("data: line1\ndata: line2\ndata:\ndata: line4\n\n"))
        XCTAssertEqual(out.first?.data, "line1\nline2\n\nline4")
        XCTAssertEqual(out.first?.event, "message")
    }

    func testKeepAliveCommentsEmitNothing() {
        var p = SSEParser()
        XCTAssertTrue(p.feed(data(": keep-alive\n\n: keep-alive\n\n")).isEmpty)
    }

    func testRetryOnlyBlockSetsRetryWithoutEvent() {
        var p = SSEParser()
        XCTAssertTrue(p.feed(data("retry: 3000\n\n")).isEmpty)
        XCTAssertEqual(p.retryMs, 3000)
    }

    func testCRLFAndLoneCR() {
        var p = SSEParser()
        let out = p.feed(data("id: 1\r\ndata: a\r\n\r\nid: 2\rdata: b\r\r\n"))
        XCTAssertEqual(out.map(\.data), ["a", "b"])
    }

    func testCRLFSplitBetweenChunks() {
        var p = SSEParser()
        var out = p.feed(data("data: a\r"))
        XCTAssertTrue(out.isEmpty)
        out += p.feed(data("\n\r\n"))
        XCTAssertEqual(out.map(\.data), ["a"])
    }

    func testBOMAndFieldWithoutValue() {
        var p = SSEParser()
        let out = p.feed(Data([0xEF, 0xBB, 0xBF]) + data("data\n\ndata: x\n\n"))
        XCTAssertEqual(out.map(\.data), ["", "x"])
    }

    func testIncompleteEventIsHeldBack() {
        var p = SSEParser()
        XCTAssertTrue(p.feed(data("id: 1\ndata: partial")).isEmpty)
        XCTAssertEqual(p.feed(data("\n\n")).first?.data, "partial")
    }

    func testResyncFixtureStream() throws {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "resync", withExtension: "sse", subdirectory: "Fixtures"))
        var p = SSEParser()
        let out = p.feed(try Data(contentsOf: url))
        XCTAssertEqual(out.map(\.event), ["resync"])
        XCTAssertEqual(p.retryMs, 3000)
    }
}
