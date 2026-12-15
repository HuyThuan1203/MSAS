import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public enum LiveError: Error, Equatable, Sendable {
    case http(status: Int, code: String?)
    case unauthorized
    case streamEnded
    case idleTimeout
    case badResponse
}

/// Network seam of LiveClient. Production: URLSessionTransport. Tests: an in-memory fake.
public protocol LiveTransport: Sendable {
    func fetchSnapshot(subscriptionId: String) async throws -> Data
    func fetchSignals(subscriptionId: String, limit: Int) async throws -> Data
    func fetchSeries() async throws -> Data
    func openEvents(subscriptionId: String, after: Int?) async throws -> AsyncThrowingStream<Data, Error>
}

public struct URLSessionTransport: LiveTransport {
    private let base: URL
    private let tokens: TokenStore
    private let session: URLSession

    public init(baseURL: URL, tokens: TokenStore, allowInsecureDebug: Bool = false, session: URLSession? = nil) throws {
        self.base = try EndpointPolicy.validate(baseURL, allowInsecureDebug: allowInsecureDebug)
        self.tokens = tokens
        if let session { self.session = session } else {
            let cfg = URLSessionConfiguration.ephemeral
            cfg.timeoutIntervalForRequest = 30
            cfg.timeoutIntervalForResource = 60 * 60 * 24   // the SSE request is long-lived
            cfg.waitsForConnectivity = false
            self.session = URLSession(configuration: cfg)
        }
    }

    /// Pure request builder (tested): path + query, Bearer header, never the token in the URL.
    public func makeRequest(path: String, query: [URLQueryItem], sse: Bool = false) throws -> URLRequest {
        guard var comps = URLComponents(url: base, resolvingAgainstBaseURL: false) else { throw LiveError.badResponse }
        let prefix = comps.path.hasSuffix("/") ? String(comps.path.dropLast()) : comps.path
        comps.path = prefix + path
        comps.queryItems = query.isEmpty ? nil : query
        guard let url = comps.url else { throw LiveError.badResponse }
        var req = URLRequest(url: url)
        req.setValue(sse ? "text/event-stream" : "application/json", forHTTPHeaderField: "Accept")
        if sse { req.setValue("no-cache", forHTTPHeaderField: "Cache-Control") }
        if let t = try tokens.token(), !t.isEmpty { req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization") }
        return req
    }

    private func check(_ resp: URLResponse, body: Data? = nil) throws {
        guard let http = resp as? HTTPURLResponse else { throw LiveError.badResponse }
        if http.statusCode == 401 { throw LiveError.unauthorized }
        guard http.statusCode == 200 else {
            let code = body.flatMap { (try? JSONSerialization.jsonObject(with: $0) as? [String: Any])?["code"] as? String }
            throw LiveError.http(status: http.statusCode, code: code)
        }
    }

    private func get(_ path: String, _ query: [URLQueryItem]) async throws -> Data {
        let (data, resp) = try await session.data(for: try makeRequest(path: path, query: query))
        try check(resp, body: data)
        return data
    }

    public func fetchSnapshot(subscriptionId: String) async throws -> Data {
        try await get("/api/live/history", [URLQueryItem(name: "subscription_id", value: subscriptionId)])
    }
    public func fetchSignals(subscriptionId: String, limit: Int) async throws -> Data {
        try await get("/api/live/signals", [URLQueryItem(name: "subscription_id", value: subscriptionId),
                                            URLQueryItem(name: "limit", value: String(limit))])
    }
    public func fetchSeries() async throws -> Data { try await get("/api/live/series", []) }

    public func openEvents(subscriptionId: String, after: Int?) async throws -> AsyncThrowingStream<Data, Error> {
        var q = [URLQueryItem(name: "subscription_id", value: subscriptionId)]
        if let after { q.append(URLQueryItem(name: "after", value: String(after))) }
        var req = try makeRequest(path: "/api/live/events", query: q, sse: true)
        req.timeoutInterval = 60 * 60 * 24
        let (bytes, resp) = try await session.bytes(for: req)
        try check(resp)
        return AsyncThrowingStream { cont in
            let task = Task {
                do {
                    var buf = [UInt8]()
                    buf.reserveCapacity(1024)
                    for try await b in bytes {
                        buf.append(b)
                        if b == 0x0A || buf.count >= 1024 {      // flush per line: low latency, few allocations
                            cont.yield(Data(buf)); buf.removeAll(keepingCapacity: true)
                        }
                    }
                    if !buf.isEmpty { cont.yield(Data(buf)) }
                    cont.finish()
                } catch { cont.finish(throwing: error) }
            }
            cont.onTermination = { _ in task.cancel() }
        }
    }
}
