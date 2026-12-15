import Foundation

public struct SSEEvent: Equatable, Sendable {
    public var id: String?
    public var event: String      // "message" when the block had no `event:` line
    public var data: String       // multi-line data joined with "\n"
    public var retry: Int?        // reconnection time in ms when announced in this block
}

/// Incremental Server-Sent-Events parser (WHATWG rules): feed arbitrary byte chunks,
/// get complete events. Handles CRLF/LF/CR, chunk boundaries inside a line or a UTF-8
/// sequence, multi-line data, comments (`: keep-alive`) and a leading BOM.
public struct SSEParser: Sendable {
    private var buffer: [UInt8] = []
    private var dataLines: [String] = []
    private var eventName = ""
    private var blockID: String?
    private var blockRetry: Int?
    private var atStart = true
    /// Last `id:` seen on any block (persists across events, WHATWG "last event ID").
    public private(set) var lastEventID: String?
    /// Last `retry:` announced by the server, in milliseconds.
    public private(set) var retryMs: Int?

    public init() {}

    public mutating func feed(_ chunk: Data) -> [SSEEvent] {
        buffer.append(contentsOf: chunk)
        if atStart {
            if buffer.count < 3, [0xEF, 0xBB, 0xBF].starts(with: buffer) { return [] }
            if buffer.starts(with: [0xEF, 0xBB, 0xBF]) { buffer.removeFirst(3) }
            atStart = false
        }
        var out: [SSEEvent] = []
        var start = 0
        var i = 0
        while i < buffer.count {
            let b = buffer[i]
            if b == 0x0A || b == 0x0D {
                var next = i + 1
                if b == 0x0D {
                    if next >= buffer.count { break }          // lone CR at chunk end: wait for a possible LF
                    if buffer[next] == 0x0A { next += 1 }
                }
                let line = String(decoding: buffer[start..<i], as: UTF8.self)
                if let ev = process(line) { out.append(ev) }
                start = next
                i = next
            } else {
                i += 1
            }
        }
        if start > 0 { buffer.removeFirst(start) }
        return out
    }

    private mutating func process(_ line: String) -> SSEEvent? {
        if line.isEmpty { return dispatch() }
        if line.hasPrefix(":") { return nil }                  // comment / keep-alive
        let field: String
        var value: String
        if let colon = line.firstIndex(of: ":") {
            field = String(line[..<colon])
            value = String(line[line.index(after: colon)...])
            if value.hasPrefix(" ") { value.removeFirst() }
        } else {
            field = line; value = ""
        }
        switch field {
        case "event": eventName = value
        case "data": dataLines.append(value)
        case "id":
            if !value.contains("\0") { blockID = value; lastEventID = value }
        case "retry":
            if let n = Int(value), n >= 0 { blockRetry = n; retryMs = n }
        default: break
        }
        return nil
    }

    private mutating func dispatch() -> SSEEvent? {
        defer { dataLines = []; eventName = ""; blockID = nil; blockRetry = nil }
        guard !dataLines.isEmpty else { return nil }           // retry-only / id-only blocks emit nothing
        return SSEEvent(id: blockID, event: eventName.isEmpty ? "message" : eventName,
                        data: dataLines.joined(separator: "\n"), retry: blockRetry)
    }
}
