import Foundation

public struct LiveState: Equatable, Sendable {
    public var subscriptionId: String
    public var closed: [Candle] = []          // final candles only, index == position
    public var partial: Candle? = nil         // forming candle, presentation only; never mixed into `closed`
    public var boot: String? = nil
    public var lineageId: String? = nil
    public var lastEventId: Int? = nil
    public var serverStatus: String? = nil
    public var detail: String? = nil
    public var gaps: Int = 0
    public var connection: ConnectionState = .idle
    public var isCached: Bool = false
    public var cachedAt: Date? = nil
    public var lastError: String? = nil
    public var resyncCount: Int = 0
    public var infoAt: Date? = nil            // client receipt time of the newest candle information
    public var baseAgeMs: Int64? = nil        // server-reported age of that information at `infoAt`
    public var symbol: String? = nil
    public var timeframe: String? = nil
    public var provider: String? = nil

    public init(subscriptionId: String) { self.subscriptionId = subscriptionId }

    public func ageSeconds(now: Date) -> Double? {
        guard let infoAt, let baseAgeMs else { return nil }
        return Double(baseAgeMs) / 1000 + max(0, now.timeIntervalSince(infoAt))
    }
    public func badge(now: Date) -> Badge {
        BadgeMachine.badge(serverStatus: serverStatus, connection: connection, ageSeconds: ageSeconds(now: now), cached: isCached)
    }
}

public struct BackoffPolicy: Sendable {
    public var base: TimeInterval = 1
    public var cap: TimeInterval = 30
    public var jitter: Double = 0.25
    public init(base: TimeInterval = 1, cap: TimeInterval = 30, jitter: Double = 0.25) {
        self.base = base; self.cap = cap; self.jitter = jitter
    }
    /// attempt 1 -> ~base, doubling, capped; `random` in 0...1 adds up to +-jitter.
    public func delay(attempt: Int, random: Double) -> TimeInterval {
        let raw = min(cap, base * pow(2, Double(max(0, attempt - 1))))
        return max(0, raw * (1 + jitter * (2 * random - 1)))
    }
}

/// Snapshot + resume client for one series.
///
/// Sequence: GET snapshot (high-watermark = live.last_event_id) -> open SSE with
/// after=<watermark>. Closed candles must arrive with index == closed.count; a lower
/// index is a duplicate (ignored), a higher one is a miss (resync = reload snapshot).
/// resync / history.reset / source.changed / boot or lineage change also reload.
public actor LiveClient {
    public nonisolated let updates: AsyncStream<LiveState>
    private let continuation: AsyncStream<LiveState>.Continuation

    private let subscriptionId: String
    private let transport: LiveTransport
    private let cache: SnapshotCache
    private let backoff: BackoffPolicy
    private let now: @Sendable () -> Date
    private let random: @Sendable () -> Double
    private let sleep: @Sendable (TimeInterval) async throws -> Void
    private let idleTimeout: TimeInterval

    public private(set) var state: LiveState
    private var task: Task<Void, Never>?
    private var lastActivity: Date
    private var failures = 0        // consecutive failures; reset on the first received chunk
    private var resyncStreak = 0    // consecutive resyncs without an applied event

    public init(subscriptionId: String, transport: LiveTransport, cache: SnapshotCache = InMemorySnapshotCache(),
                backoff: BackoffPolicy = BackoffPolicy(), idleTimeout: TimeInterval = 45,
                now: @escaping @Sendable () -> Date = { Date() },
                random: @escaping @Sendable () -> Double = { Double.random(in: 0...1) },
                sleep: @escaping @Sendable (TimeInterval) async throws -> Void = { try await Task.sleep(nanoseconds: UInt64($0 * 1e9)) }) {
        self.subscriptionId = subscriptionId; self.transport = transport; self.cache = cache
        self.backoff = backoff; self.idleTimeout = idleTimeout; self.now = now; self.random = random; self.sleep = sleep
        self.state = LiveState(subscriptionId: subscriptionId)
        self.lastActivity = now()
        let (s, c) = AsyncStream<LiveState>.makeStream(bufferingPolicy: .bufferingNewest(1))
        self.updates = s; self.continuation = c
    }

    public func start() {
        guard task == nil else { return }
        task = Task { await self.runLoop() }
    }

    public func stop() {
        task?.cancel(); task = nil
        continuation.finish()
    }

    /// Await the run loop (tests / shutdown).
    public func join() async { await task?.value }

    // MARK: run loop

    enum Outcome: Error { case resync }

    func runLoop() async {
        var needSnapshot = true
        while !Task.isCancelled {
            do {
                if needSnapshot {
                    publish { $0.connection = .loading }
                    try await loadSnapshot()
                    needSnapshot = false
                }
                try await stream()
            } catch is CancellationError {
                break
            } catch Outcome.resync {
                needSnapshot = true
                resyncStreak += 1
                publish { $0.resyncCount += 1 }
                if resyncStreak > 3 {      // (reset in apply() once an event is applied)      // avoid a hot loop when the server keeps asking
                    do { try await sleep(backoff.delay(attempt: resyncStreak - 3, random: random())) } catch { break }
                }
            } catch LiveError.unauthorized {
                publish { $0.connection = .offline; $0.lastError = "unauthorized" }
                break
            } catch {
                failures += 1
                let attempt = failures
                let hadSnapshot = !state.closed.isEmpty && !state.isCached
                if !hadSnapshot { needSnapshot = true; loadCacheIfEmpty() }
                let desc = String(describing: error)
                publish {
                    $0.lastError = desc
                    $0.connection = hadSnapshot ? .reconnecting(attempt: attempt) : (attempt >= BadgeMachine.offlineAfterAttempts || $0.isCached ? .offline : .reconnecting(attempt: attempt))
                }
                do { try await sleep(backoff.delay(attempt: attempt, random: random())) } catch { break }
            }
        }
    }

    private func loadCacheIfEmpty() {
        guard state.closed.isEmpty, let hit = cache.load(for: subscriptionId),
              let snap = try? MSASJSON.decoder.decode(Snapshot.self, from: hit.data) else { return }
        publish {
            $0.closed = snap.candles; $0.partial = nil; $0.isCached = true; $0.cachedAt = hit.savedAt
            $0.lineageId = snap.meta.lineageId ?? snap.live.lineageId
            $0.symbol = snap.live.symbol; $0.timeframe = snap.live.timeframe; $0.provider = snap.live.provider
            $0.serverStatus = nil
        }
    }

    func loadSnapshot() async throws {
        let raw = try await transport.fetchSnapshot(subscriptionId: subscriptionId)
        let snap = try MSASJSON.decoder.decode(Snapshot.self, from: raw)
        cache.save(raw, for: subscriptionId)
        let received = now()
        publish {
            $0.closed = snap.candles
            $0.partial = snap.live.partial
            $0.boot = snap.live.boot
            $0.lineageId = snap.meta.lineageId ?? snap.live.lineageId
            $0.lastEventId = snap.live.lastEventId
            $0.serverStatus = snap.live.status
            $0.detail = snap.live.detail
            $0.gaps = snap.live.gaps ?? snap.meta.gaps ?? 0
            $0.isCached = false; $0.cachedAt = nil; $0.lastError = nil
            $0.infoAt = received; $0.baseAgeMs = snap.live.freshnessMs
            $0.symbol = snap.live.symbol; $0.timeframe = snap.live.timeframe; $0.provider = snap.live.provider
        }
    }

    private func stream() async throws {
        let chunks = try await transport.openEvents(subscriptionId: subscriptionId, after: state.lastEventId)
        lastActivity = now()
        publish { $0.connection = .streaming; $0.lastError = nil }
        try await withThrowingTaskGroup(of: Void.self) { group in
            group.addTask { try await self.pump(chunks) }
            group.addTask { try await self.watchdog() }
            defer { group.cancelAll() }
            _ = try await group.next()
        }
        throw LiveError.streamEnded      // server closed the stream: reconnect and resume
    }

    private func pump(_ chunks: AsyncThrowingStream<Data, Error>) async throws {
        var parser = SSEParser()
        for try await chunk in chunks {
            lastActivity = now()
            failures = 0
            for ev in parser.feed(chunk) { try handle(ev) }
        }
    }

    private func watchdog() async throws {
        let step = max(0.05, idleTimeout / 4)
        while true {
            try await Task.sleep(nanoseconds: UInt64(step * 1e9))   // real clock on purpose: never starve the pump
            if now().timeIntervalSince(lastActivity) > idleTimeout { throw LiveError.idleTimeout }
        }
    }

    // MARK: event handling (internal for tests)

    func handle(_ sse: SSEEvent) throws {
        if sse.event == LiveEventType.resync.rawValue { throw Outcome.resync }
        guard let data = sse.data.data(using: .utf8), let ev = try? MSASJSON.decoder.decode(LiveEvent.self, from: data) else { return }
        try apply(ev)
    }

    func apply(_ ev: LiveEvent) throws {
        guard let kind = ev.kind else { return }          // unknown additive event type: ignore
        switch kind {
        case .resync, .historyReset, .sourceChanged: throw Outcome.resync
        default: break
        }
        if let b = ev.boot, let mine = state.boot, b != mine { throw Outcome.resync }
        if let l = ev.lineageId, let mine = state.lineageId, l != mine { throw Outcome.resync }
        if let id = ev.id {
            if let last = state.lastEventId, id <= last { return }     // replay overlap / duplicate
            publish { $0.lastEventId = id }
        }
        resyncStreak = 0
        switch kind {
        case .partial:
            guard let c = ev.candle else { return }
            if c.index < state.closed.count { return }                 // stale forming candle
            publish { $0.partial = c; $0.infoAt = now(); $0.baseAgeMs = 0 }
        case .closed:
            guard let c = ev.candle else { return }
            let n = state.closed.count
            if c.index < n {
                if state.closed[c.index].openMs != c.openMs { throw Outcome.resync }   // different series: not a duplicate
                return                                                  // duplicate closed: ignored
            }
            if c.index > n { throw Outcome.resync }                     // missed index
            if let prev = state.closed.last, c.openMs <= prev.openMs { throw Outcome.resync }
            publish {
                $0.closed.append(c)
                if let p = $0.partial, p.index <= c.index { $0.partial = nil }
                $0.infoAt = now(); $0.baseAgeMs = 0
                if let g = ev.gaps { $0.gaps = g }
            }
        case .corrected:
            guard let c = ev.candle else { return }
            if c.index >= state.closed.count { throw Outcome.resync }
            let old = state.closed[c.index]
            if old.openMs != c.openMs { throw Outcome.resync }
            if c.revision <= old.revision { return }
            publish { $0.closed[c.index] = c; $0.infoAt = now(); $0.baseAgeMs = 0 }
        case .feedStatus:
            publish { $0.serverStatus = ev.status ?? $0.serverStatus; $0.detail = ev.detail }
        case .gap:
            publish { if let g = ev.gaps { $0.gaps = g }; $0.serverStatus = "gap" }
        default: break
        }
    }

    // MARK: other endpoints

    public func signals(limit: Int = 100) async throws -> [SignalEntry] {
        let raw = try await transport.fetchSignals(subscriptionId: subscriptionId, limit: limit)
        return try MSASJSON.decoder.decode(SignalsResponse.self, from: raw).signals
    }

    private func publish(_ change: (inout LiveState) -> Void) {
        change(&state)
        continuation.yield(state)
    }
}
