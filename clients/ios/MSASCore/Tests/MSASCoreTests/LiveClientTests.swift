import XCTest
@testable import MSASCore

// MARK: helpers

private let baseMs: Int64 = 1_750_204_800_000
private let step: Int64 = 900_000

func candleJSON(_ i: Int, revision: Int = 1, lineage: String = "L1") -> String {
    let o = baseMs + Int64(i) * step
    return #"{"time":"t\#(i)","lineage_id":"\#(lineage)","open_ms":\#(o),"close_ms":\#(o + step),"revision":\#(revision),"open":100.0,"high":110.0,"low":95.0,"close":105.0,"volume":1.0,"index":\#(i)}"#
}

func snapshotJSON(count: Int, lastEvent: Int, boot: String = "B1", lineage: String = "L1", status: String = "live", freshness: Int = 500) -> Data {
    let candles = (0..<count).map { candleJSON($0, lineage: lineage) }.joined(separator: ",")
    return Data(#"""
    {"candles":[\#(candles)],"meta":{"timeframe":"M15","gaps":0,"provider":"binance","symbol":"BTCUSDT","lineage_id":"\#(lineage)","live":true},
     "warnings":[],"live":{"subscription_id":"S","boot":"\#(boot)","lineage_id":"\#(lineage)","status":"\#(status)","provider":"binance","symbol":"BTCUSDT","timeframe":"M15","gaps":0,"last_event_id":\#(lastEvent),"partial":null,"freshness_ms":\#(freshness)}}
    """#.utf8)
}

func eventJSON(id: Int, type: String, candle: String? = nil, boot: String = "B1", lineage: String = "L1", extra: String = "") -> String {
    let c = candle.map { #","candle":\#($0)"# } ?? ""
    return #"{"id":\#(id),"boot":"\#(boot)","type":"\#(type)","lineage_id":"\#(lineage)"\#(c)\#(extra)}"#
}

func sse(_ json: String, id: Int? = nil, name: String) -> String {
    (id.map { "id: \($0)\n" } ?? "") + "event: \(name)\ndata: \(json)\n\n"
}

func closedSSE(id: Int, index: Int) -> String { sse(eventJSON(id: id, type: "candle.closed", candle: candleJSON(index)), id: id, name: "candle.closed") }
let resyncSSE = "event: resync\ndata: {\"type\":\"resync\",\"reason\":\"events not replayable\"}\n\n"

enum Step { case chunk(String), fail, end, hang }

final class FakeTransport: LiveTransport, @unchecked Sendable {
    private let lock = NSLock()
    private var snapshots: [Data]
    private var scripts: [[Step]]
    private(set) var afters: [Int?] = []
    private(set) var snapshotCalls = 0
    var snapshotFailures: Error?
    var failuresLeft = 0

    init(snapshots: [Data], scripts: [[Step]]) { self.snapshots = snapshots; self.scripts = scripts }

    func fetchSnapshot(subscriptionId: String) async throws -> Data {
        lock.lock(); defer { lock.unlock() }
        snapshotCalls += 1
        if failuresLeft > 0 { failuresLeft -= 1; throw snapshotFailures ?? URLError(.notConnectedToInternet) }
        return snapshots.count > 1 ? snapshots.removeFirst() : snapshots[0]
    }
    func fetchSignals(subscriptionId: String, limit: Int) async throws -> Data { try Fixture.data("signals") }
    func fetchSeries() async throws -> Data { Data(#"{"series":[]}"#.utf8) }

    func openEvents(subscriptionId: String, after: Int?) async throws -> AsyncThrowingStream<Data, Error> {
        lock.lock()
        afters.append(after)
        let script = scripts.isEmpty ? [Step.hang] : scripts.removeFirst()
        lock.unlock()
        return AsyncThrowingStream { cont in
            let t = Task {
                for s in script {
                    switch s {
                    case .chunk(let text): cont.yield(Data(text.utf8)); await Task.yield()
                    case .fail: cont.finish(throwing: URLError(.networkConnectionLost)); return
                    case .end: cont.finish(); return
                    case .hang: try? await Task.sleep(nanoseconds: 60_000_000_000); cont.finish(); return
                    }
                }
                cont.finish()
            }
            cont.onTermination = { _ in t.cancel() }
        }
    }
}

final class DelayLog: @unchecked Sendable {
    private let lock = NSLock(); private var v: [TimeInterval] = []
    func add(_ d: TimeInterval) { lock.lock(); v.append(d); lock.unlock() }
    var values: [TimeInterval] { lock.lock(); defer { lock.unlock() }; return v }
}

func waitFor(_ client: LiveClient, timeout: Double = 5, _ pred: @escaping @Sendable (LiveState) -> Bool) async -> LiveState? {
    await withTaskGroup(of: LiveState?.self) { g in
        g.addTask { for await s in client.updates where pred(s) { return s }; return nil }
        g.addTask { try? await Task.sleep(nanoseconds: UInt64(timeout * 1e9)); return nil }
        let r = await g.next() ?? nil
        g.cancelAll()
        return r
    }
}

func makeClient(_ t: FakeTransport, cache: SnapshotCache = InMemorySnapshotCache(), log: DelayLog = DelayLog(),
                idle: TimeInterval = 45, nap: UInt64 = 1_000_000) -> LiveClient {
    LiveClient(subscriptionId: "S", transport: t, cache: cache, backoff: BackoffPolicy(base: 1, cap: 30, jitter: 0.25),
               idleTimeout: idle, random: { 0.5 },
               sleep: { d in log.add(d); try await Task.sleep(nanoseconds: nap) })
}

// MARK: direct sequencing tests (no run loop)

final class LiveClientSequencingTests: XCTestCase {
    private func loaded(count: Int = 3, last: Int = 10) async throws -> LiveClient {
        let c = makeClient(FakeTransport(snapshots: [snapshotJSON(count: count, lastEvent: last)], scripts: []))
        try await c.loadSnapshot()
        return c
    }
    private func event(_ json: String) throws -> LiveEvent { try MSASJSON.decoder.decode(LiveEvent.self, from: Data(json.utf8)) }
    private func assertResync(_ ev: LiveEvent, _ c: LiveClient, file: StaticString = #filePath, line: UInt = #line) async {
        do { try await c.apply(ev); XCTFail("expected resync", file: file, line: line) }
        catch let e as LiveClient.Outcome { XCTAssertEqual(e, .resync, file: file, line: line) }
        catch { XCTFail("wrong error \(error)", file: file, line: line) }
    }

    func testSnapshotSetsWatermarkAndIdentity() async throws {
        let c = try await loaded()
        let s = await c.state
        XCTAssertEqual(s.closed.count, 3)
        XCTAssertEqual(s.lastEventId, 10)
        XCTAssertEqual(s.boot, "B1")
        XCTAssertEqual(s.lineageId, "L1")
        XCTAssertEqual(s.serverStatus, "live")
        XCTAssertFalse(s.isCached)
    }

    func testNextClosedIndexAppends() async throws {
        let c = try await loaded()
        try await c.apply(event(eventJSON(id: 11, type: "candle.closed", candle: candleJSON(3))))
        let s = await c.state
        XCTAssertEqual(s.closed.count, 4)
        XCTAssertEqual(s.lastEventId, 11)
    }

    func testDuplicateClosedIgnored() async throws {
        let c = try await loaded()
        try await c.apply(event(eventJSON(id: 11, type: "candle.closed", candle: candleJSON(3))))
        try await c.apply(event(eventJSON(id: 12, type: "candle.closed", candle: candleJSON(3))))   // same index, new event id
        try await c.apply(event(eventJSON(id: 11, type: "candle.closed", candle: candleJSON(3))))   // replayed id
        try await c.apply(event(eventJSON(id: 13, type: "candle.closed", candle: candleJSON(1))))   // older index
        let s = await c.state
        XCTAssertEqual(s.closed.count, 4)
    }

    func testMissedIndexForcesResync() async throws {
        let c = try await loaded()
        await assertResync(try event(eventJSON(id: 11, type: "candle.closed", candle: candleJSON(4))), c)
        let s = await c.state
        XCTAssertEqual(s.closed.count, 3)    // nothing appended past the hole
    }

    func testPartialStaysSeparate() async throws {
        let c = try await loaded()
        try await c.apply(event(eventJSON(id: 11, type: "candle.partial", candle: candleJSON(3))))
        var s = await c.state
        XCTAssertEqual(s.closed.count, 3)
        XCTAssertEqual(s.partial?.index, 3)
        try await c.apply(event(eventJSON(id: 12, type: "candle.closed", candle: candleJSON(3))))
        s = await c.state
        XCTAssertEqual(s.closed.count, 4)
        XCTAssertNil(s.partial)             // forming candle superseded by its close
    }

    func testStalePartialIgnored() async throws {
        let c = try await loaded()
        try await c.apply(event(eventJSON(id: 11, type: "candle.partial", candle: candleJSON(1))))
        let s = await c.state
        XCTAssertNil(s.partial)
    }

    func testResyncTriggers() async throws {
        let c = try await loaded()
        await assertResync(try event(eventJSON(id: 11, type: "history.reset")), c)
        await assertResync(try event(eventJSON(id: 12, type: "source.changed")), c)
        await assertResync(try event(#"{"type":"resync","reason":"x"}"#), c)
    }

    func testBootAndLineageChangeForceResync() async throws {
        let c = try await loaded()
        await assertResync(try event(eventJSON(id: 11, type: "candle.closed", candle: candleJSON(3), boot: "B2")), c)
        await assertResync(try event(eventJSON(id: 11, type: "candle.closed", candle: candleJSON(3, lineage: "L2"), lineage: "L2")), c)
    }

    func testCorrectionReplacesOnlyHigherRevision() async throws {
        let c = try await loaded()
        try await c.apply(event(eventJSON(id: 11, type: "candle.corrected", candle: candleJSON(2, revision: 3))))
        var s = await c.state
        XCTAssertEqual(s.closed[2].revision, 3)
        try await c.apply(event(eventJSON(id: 12, type: "candle.corrected", candle: candleJSON(2, revision: 3))))
        s = await c.state
        XCTAssertEqual(s.closed.count, 3)
        await assertResync(try event(eventJSON(id: 13, type: "candle.corrected", candle: candleJSON(7, revision: 2))), c)
    }

    func testFeedStatusUpdatesServerStatus() async throws {
        let c = try await loaded()
        try await c.apply(event(eventJSON(id: 11, type: "feed.status", extra: #","status":"market_closed","detail":"weekend""#)))
        let s = await c.state
        XCTAssertEqual(s.serverStatus, "market_closed")
    }
}

// MARK: run-loop tests with the scripted transport

final class LiveClientRunLoopTests: XCTestCase {
    func testSnapshotThenResumeAfterWatermark() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)], scripts: [[.chunk("retry: 3000\n\n"), .chunk(closedSSE(id: 11, index: 3)), .hang]])
        let c = makeClient(t)
        await c.start()
        let s = await waitFor(c) { $0.closed.count == 4 }
        await c.stop()
        XCTAssertNotNil(s)
        XCTAssertEqual(t.afters, [10])
        XCTAssertEqual(t.snapshotCalls, 1)
        XCTAssertEqual(s?.lastEventId, 11)
        XCTAssertEqual(s?.connection, .streaming)
    }

    func testResyncReloadsSnapshotAndResumesFromNewWatermark() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10), snapshotJSON(count: 5, lastEvent: 20)],
                              scripts: [[.chunk(resyncSSE), .hang], [.hang]])
        let c = makeClient(t)
        await c.start()
        let s = await waitFor(c) { $0.closed.count == 5 && $0.resyncCount == 1 && $0.connection == .streaming }
        await c.stop()
        XCTAssertNotNil(s)
        XCTAssertEqual(t.snapshotCalls, 2)
        XCTAssertEqual(t.afters, [10, 20])
    }

    func testMissedIndexOverTheWireReloadsSnapshot() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10), snapshotJSON(count: 6, lastEvent: 14)],
                              scripts: [[.chunk(closedSSE(id: 11, index: 5)), .hang], [.hang]])
        let c = makeClient(t)
        await c.start()
        let s = await waitFor(c) { $0.closed.count == 6 }
        await c.stop()
        XCTAssertNotNil(s)
        XCTAssertEqual(t.afters, [10, 14])
    }

    func testReconnectResumesFromLastEventWithoutSnapshotAndBacksOff() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)],
                              scripts: [[.chunk(closedSSE(id: 11, index: 3)), .fail], [.chunk(closedSSE(id: 12, index: 4)), .hang]])
        let log = DelayLog()
        let c = makeClient(t, log: log)
        await c.start()
        let s = await waitFor(c) { $0.closed.count == 5 }
        await c.stop()
        XCTAssertNotNil(s)
        XCTAssertEqual(t.afters, [10, 11])
        XCTAssertEqual(t.snapshotCalls, 1)
        XCTAssertEqual(log.values.first ?? -1, 1.0, accuracy: 1e-9)   // attempt 1, random 0.5 -> exactly base
    }

    func testBackoffGrowsOnRepeatedConnectFailures() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)], scripts: [[.fail], [.fail], [.fail], [.hang]])
        let log = DelayLog()
        let c = makeClient(t, log: log)
        await c.start()
        _ = await waitFor(c) { $0.connection == .streaming && t.afters.count >= 4 }
        await c.stop()
        XCTAssertEqual(Array(log.values.prefix(3)), [1.0, 2.0, 4.0])
    }

    func testServerClosingStreamReconnects() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)], scripts: [[.end], [.hang]])
        let c = makeClient(t)
        await c.start()
        _ = await waitFor(c) { $0.connection == .streaming && t.afters.count >= 2 }
        await c.stop()
        XCTAssertEqual(t.afters, [10, 10])
    }

    func testIdleStreamIsDroppedAndReconnected() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)], scripts: [[.hang], [.hang]])
        let c = makeClient(t, idle: 0.2)
        await c.start()
        let s = await waitFor(c, timeout: 8) { _ in t.afters.count >= 2 }
        await c.stop()
        XCTAssertNotNil(s)
    }

    func testOfflineStartShowsLabelledCacheThenRecovers() async throws {
        let cache = InMemorySnapshotCache()
        cache.save(snapshotJSON(count: 2, lastEvent: 4), for: "S")
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)], scripts: [[.hang]])
        t.failuresLeft = 1
        let c = makeClient(t, cache: cache, nap: 300_000_000)
        await c.start()
        let cached = await waitFor(c) { $0.isCached }
        XCTAssertNotNil(cached)
        XCTAssertEqual(cached?.closed.count, 2)
        XCTAssertEqual(cached?.badge(now: Date()), Badge(kind: .offline, cached: true))
        let live = await waitFor(c) { !$0.isCached && $0.closed.count == 3 }
        await c.stop()
        XCTAssertNotNil(live)
    }

    func testUnauthorizedStopsWithoutRetry() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 3, lastEvent: 10)], scripts: [])
        t.failuresLeft = 5
        t.snapshotFailures = LiveError.unauthorized
        let c = makeClient(t)
        await c.start()
        await c.join()
        let s = await c.state
        XCTAssertEqual(s.lastError, "unauthorized")
        XCTAssertEqual(t.snapshotCalls, 1)
    }

    func testSignalsDecodeThroughClient() async throws {
        let t = FakeTransport(snapshots: [snapshotJSON(count: 1, lastEvent: 1)], scripts: [])
        let c = makeClient(t)
        let sig = try await c.signals()
        XCTAssertEqual(sig.first?.record.signal?.label, "S+")
    }
}
