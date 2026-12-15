import Foundation

// Codable models matching the MSAS server JSON (market_gateway/manager.py snapshot(),
// status_view(), _emit(); notification records of /api/live/signals).
// Decoding uses `MSASJSON.decoder` (convertFromSnakeCase), so property names are the
// camelCase form of the server keys. Unknown keys are ignored (contract is additive).

public enum MSASJSON {
    public static var decoder: JSONDecoder {
        let d = JSONDecoder()
        d.keyDecodingStrategy = .convertFromSnakeCase
        return d
    }
}

public struct Candle: Codable, Equatable, Sendable {
    public var time: String?
    public var lineageId: String?
    public var openMs: Int64
    public var closeMs: Int64?
    public var revision: Int
    public var open: Double
    public var high: Double
    public var low: Double
    public var close: Double
    public var volume: Double?   // null when the source has no volume; never 0
    public var index: Int

    public init(time: String? = nil, lineageId: String? = nil, openMs: Int64, closeMs: Int64? = nil, revision: Int = 1,
                open: Double, high: Double, low: Double, close: Double, volume: Double? = nil, index: Int) {
        self.time = time; self.lineageId = lineageId; self.openMs = openMs; self.closeMs = closeMs
        self.revision = revision; self.open = open; self.high = high; self.low = low; self.close = close
        self.volume = volume; self.index = index
    }

    private enum CodingKeys: String, CodingKey {
        case time, lineageId, openMs, closeMs, revision, open, high, low, close, volume, index
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        time = try c.decodeIfPresent(String.self, forKey: .time)
        lineageId = try c.decodeIfPresent(String.self, forKey: .lineageId)
        openMs = try c.decode(Int64.self, forKey: .openMs)
        closeMs = try c.decodeIfPresent(Int64.self, forKey: .closeMs)
        revision = try c.decodeIfPresent(Int.self, forKey: .revision) ?? 1
        open = try c.decode(Double.self, forKey: .open)
        high = try c.decode(Double.self, forKey: .high)
        low = try c.decode(Double.self, forKey: .low)
        close = try c.decode(Double.self, forKey: .close)
        volume = try c.decodeIfPresent(Double.self, forKey: .volume)
        index = try c.decode(Int.self, forKey: .index)
    }
}

public struct SourceInfo: Codable, Equatable, Sendable {
    public var provider: String?
    public var venue: String?
    public var feed: String?
    public var symbol: String?
    public var timeframe: String?
    public var priceBasis: String?
    public var volumeKind: String?
}

/// status_view() of a series (also `snapshot.live`).
public struct LiveStatus: Codable, Equatable, Sendable {
    public var subscriptionId: String
    public var boot: String?
    public var lineageId: String?
    public var status: String
    public var detail: String?
    public var provider: String?
    public var symbol: String?
    public var timeframe: String?
    public var seriesKey: String?
    public var bootstrapped: Bool?
    public var closedRows: Int?
    public var gaps: Int?
    public var lastEventId: Int
    public var partial: Candle?
    public var transport: String?
    public var freshnessMs: Int64?
    public var autostart: Bool?
}

public struct SnapshotMeta: Codable, Equatable, Sendable {
    public var source: String?
    public var rows: Int?
    public var timeframe: String?
    public var gaps: Int?
    public var provider: String?
    public var venue: String?
    public var symbol: String?
    public var seriesKey: String?
    public var lineageId: String?
    public var live: Bool?
}

/// GET /api/live/history response.
public struct Snapshot: Codable, Equatable, Sendable {
    public var candles: [Candle]
    public var meta: SnapshotMeta
    public var warnings: [String]?
    public var live: LiveStatus
}

public struct SeriesList: Codable, Equatable, Sendable {
    public var series: [LiveStatus]
}

public enum LiveEventType: String, Sendable {
    case partial = "candle.partial", closed = "candle.closed", corrected = "candle.corrected"
    case historyReset = "history.reset", gap = "gap.detected", feedStatus = "feed.status"
    case sourceChanged = "source.changed", resync = "resync"
}

/// One SSE `data:` payload. Only `type` is required: the `resync` frame carries just type + reason.
public struct LiveEvent: Codable, Equatable, Sendable {
    public var type: String
    public var id: Int?
    public var boot: String?
    public var subscriptionId: String?
    public var lineageId: String?
    public var seriesKey: String?
    public var gaps: Int?
    public var emitMs: Int64?
    public var eventId: String?
    public var cursor: Int?
    public var transport: String?
    public var sourceEventMs: Int64?
    public var finality: String?
    public var closed: Bool?
    public var revision: Int?
    public var status: String?     // feed.status
    public var detail: String?
    public var reason: String?     // resync
    public var candle: Candle?
    public var source: SourceInfo?

    public var kind: LiveEventType? { LiveEventType(rawValue: type) }
}

// MARK: signals (notification records, docs/notify/notification.schema.json)

public struct SignalsResponse: Codable, Equatable, Sendable {
    public var signals: [SignalEntry]
}

public struct SignalEntry: Codable, Equatable, Sendable, Identifiable {
    public var key: String
    public var receivedMs: Int64?
    public var record: SignalRecord
    public var id: String { record.id }
}

public struct SignalRecord: Codable, Equatable, Sendable {
    public var id: String
    public var dedupeKey: String?
    public var kind: String
    public var priority: String?
    public var status: String?
    public var candle: SignalCandle?
    public var levels: SignalLevels?
    public var trend: SignalTrend?
    public var signal: SignalInfo?
    public var provisional: SignalProvisional?
    public var text: SignalTexts?
}

public extension SignalRecord {
    /// The venue revised the candle and the signal no longer exists: never show it like a valid alert.
    var isRetracted: Bool { status == "retract" }
    /// Strings key of the correction badge; nil for a normal alert.
    var correctionBadgeKey: String? {
        switch status {
        case "retract": return "retracted"
        case "update": return "updated"
        default: return nil
        }
    }
}

public struct SignalCandle: Codable, Equatable, Sendable {
    public var index: Int
    public var openUtc: String?
    public var closeUtc: String?
}

public struct SignalLevels: Codable, Equatable, Sendable {
    public var mh: Double?
    public var ml: Double?
    public var internalHigh: Double?
    public var internalLow: Double?
    private enum CodingKeys: String, CodingKey {   // keys after convertFromSnakeCase
        case mh = "MH", ml = "ML", internalHigh, internalLow
    }
}

public struct SignalTrend: Codable, Equatable, Sendable {
    public var main: String?
    public var `internal`: String?
}

public struct SignalInfo: Codable, Equatable, Sendable {
    public var label: String      // S+ | C | B | MH/ML | FLIP
    public var direction: String?
    public var price: Double?
    public var levelBroken: Double?
}

public struct SignalProvisional: Codable, Equatable, Sendable {
    public var levels: Bool?
    public var fvg: Bool?
    public var reasons: [String]?
}

public struct SignalText: Codable, Equatable, Sendable {
    public var short: String
    public var long: String?
}

public struct SignalTexts: Codable, Equatable, Sendable {
    public var en: SignalText?
    public var vi: SignalText?
    public func text(_ lang: Language) -> SignalText? { lang == .vi ? (vi ?? en) : (en ?? vi) }
}
