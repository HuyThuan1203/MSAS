import XCTest
@testable import MSASCore

final class PolicyTests: XCTestCase {
    func testHTTPSAllowed() throws { _ = try EndpointPolicy.parse("https://msas.example.net:8443") }

    func testPlainHTTPOnlyOnLoopback() throws {
        _ = try EndpointPolicy.parse("http://127.0.0.1:8080")
        _ = try EndpointPolicy.parse("http://localhost:8080")
        XCTAssertThrowsError(try EndpointPolicy.parse("http://192.168.1.5:8080")) { XCTAssertEqual($0 as? EndpointError, .insecureScheme) }
        XCTAssertThrowsError(try EndpointPolicy.parse("http://msas.example.net"))
        _ = try EndpointPolicy.parse("http://192.168.1.5:8080", allowInsecureDebug: true)
    }

    func testRejectsCredentialsAndOtherSchemes() {
        XCTAssertThrowsError(try EndpointPolicy.parse("https://user:pw@host.example")) { XCTAssertEqual($0 as? EndpointError, .credentialsInURL) }
        XCTAssertThrowsError(try EndpointPolicy.parse("ftp://host.example"))
        XCTAssertThrowsError(try EndpointPolicy.parse("not a url"))
    }

    func testTokenStoreInMemory() throws {
        let s = InMemoryTokenStore()
        XCTAssertNil(try s.token())
        try s.setToken("abc")
        XCTAssertEqual(try s.token(), "abc")
        try s.setToken(nil)
        XCTAssertNil(try s.token())
    }

    func testRequestUsesBearerHeaderNotQueryToken() throws {
        let t = try URLSessionTransport(baseURL: URL(string: "http://127.0.0.1:8080")!, tokens: InMemoryTokenStore("secret"))
        let r = try t.makeRequest(path: "/api/live/events", query: [URLQueryItem(name: "subscription_id", value: "a:b:c"), URLQueryItem(name: "after", value: "10")], sse: true)
        XCTAssertEqual(r.value(forHTTPHeaderField: "Authorization"), "Bearer secret")
        XCTAssertEqual(r.value(forHTTPHeaderField: "Accept"), "text/event-stream")
        XCTAssertFalse(r.url!.absoluteString.contains("secret"))
        XCTAssertEqual(r.url?.path, "/api/live/events")
        XCTAssertTrue(r.url!.query!.contains("after=10"))
    }

    func testTransportRefusesInsecureRemote() {
        XCTAssertThrowsError(try URLSessionTransport(baseURL: URL(string: "http://10.0.0.2:8080")!, tokens: InMemoryTokenStore()))
    }

    func testBackoffGrowsCapsAndJitters() {
        let p = BackoffPolicy(base: 1, cap: 30, jitter: 0.25)
        XCTAssertEqual(p.delay(attempt: 1, random: 0.5), 1, accuracy: 1e-9)
        XCTAssertEqual(p.delay(attempt: 3, random: 0.5), 4, accuracy: 1e-9)
        XCTAssertEqual(p.delay(attempt: 20, random: 0.5), 30, accuracy: 1e-9)
        XCTAssertEqual(p.delay(attempt: 2, random: 1.0), 2.5, accuracy: 1e-9)
        XCTAssertEqual(p.delay(attempt: 2, random: 0.0), 1.5, accuracy: 1e-9)
    }

    func testFileCacheRoundTrip() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("msas-test-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: dir) }
        let c = FileSnapshotCache(directory: dir)
        XCTAssertNil(c.load(for: "binance:BTCUSDT:M15"))
        c.save(Data("{}".utf8), for: "binance:BTCUSDT:M15")
        XCTAssertEqual(c.load(for: "binance:BTCUSDT:M15")?.data, Data("{}".utf8))
    }
}
