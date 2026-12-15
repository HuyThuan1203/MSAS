import Foundation

public enum Language: String, Codable, Sendable, CaseIterable { case en, vi }

public enum ConnectionState: Equatable, Sendable {
    case idle
    case loading                    // fetching a snapshot
    case streaming                  // SSE open and in sync
    case reconnecting(attempt: Int)
    case offline                    // never synced (only a cache, or nothing)
}

public enum BadgeKind: String, Equatable, Sendable {
    case live, delayed, gap, reconnecting, marketClosed, offline, connecting
}

public struct Badge: Equatable, Sendable {
    public var kind: BadgeKind
    public var cached: Bool         // showing an offline snapshot: label it "cached", never as live
}

public enum BadgeMachine {
    public static let liveMaxAgeSeconds: Double = 5
    public static let offlineAfterAttempts = 6

    /// LIVE only when the server status is exactly "live", the client is streaming and
    /// the newest information is at most 5 s old. Anything unknown is never LIVE.
    public static func badge(serverStatus: String?, connection: ConnectionState, ageSeconds: Double?, cached: Bool) -> Badge {
        if cached { return Badge(kind: .offline, cached: true) }
        switch connection {
        case .idle, .loading: return Badge(kind: .connecting, cached: false)
        case .offline: return Badge(kind: .offline, cached: false)
        case .reconnecting(let n):
            return Badge(kind: n >= offlineAfterAttempts ? .offline : .reconnecting, cached: false)
        case .streaming: break
        }
        let kind: BadgeKind
        switch serverStatus {
        case "live":
            if let age = ageSeconds, age <= liveMaxAgeSeconds { kind = .live } else { kind = .delayed }
        case "delayed", "stale": kind = .delayed
        case "gap": kind = .gap
        case "reconnecting": kind = .reconnecting
        case "market_closed": kind = .marketClosed
        case "offline", "error": kind = .offline
        case "connecting", "backfilling", "source_changed": kind = .connecting
        default: kind = .delayed
        }
        return Badge(kind: kind, cached: false)
    }
}

public enum Strings {
    private static let table: [Language: [String: String]] = [
        .en: ["live": "LIVE", "delayed": "DELAYED", "gap": "GAP", "reconnecting": "RECONNECTING",
              "marketClosed": "MARKET CLOSED", "offline": "OFFLINE", "connecting": "CONNECTING", "cached": "cached, not live",
              "chart": "Chart", "watchlist": "Watchlist", "alerts": "Alerts", "settings": "Settings",
              "follow": "Follow live", "serverURL": "Server URL", "token": "API token", "language": "Language",
              "layers": "Layers (display only)", "noAlerts": "No alerts yet", "retracted": "RETRACTED", "updated": "UPDATED", "age": "age", "notConfirmed": "not confirmed"],
        .vi: ["live": "TRỰC TIẾP", "delayed": "TRỄ", "gap": "THIẾU NẾN", "reconnecting": "ĐANG KẾT NỐI LẠI",
              "marketClosed": "THỊ TRƯỜNG ĐÓNG", "offline": "NGOẠI TUYẾN", "connecting": "ĐANG KẾT NỐI", "cached": "bộ nhớ đệm, không trực tiếp",
              "chart": "Biểu đồ", "watchlist": "Danh sách", "alerts": "Cảnh báo", "settings": "Cài đặt",
              "follow": "Theo dõi trực tiếp", "serverURL": "Địa chỉ máy chủ", "token": "Mã truy cập API", "language": "Ngôn ngữ",
              "layers": "Lớp hiển thị (chỉ hiển thị)", "noAlerts": "Chưa có cảnh báo", "retracted": "THU HỒI", "updated": "CẬP NHẬT", "age": "tuổi dữ liệu", "notConfirmed": "chưa xác nhận"],
    ]
    public static func text(_ key: String, _ lang: Language) -> String { table[lang]?[key] ?? table[.en]?[key] ?? key }
    public static func label(_ badge: Badge, _ lang: Language) -> String {
        let base = text(badge.kind.rawValue, lang)
        return badge.cached ? "\(base) (\(text("cached", lang)))" : base
    }
}
