import Foundation

public protocol SnapshotCache: Sendable {
    func save(_ raw: Data, for subscriptionId: String)
    func load(for subscriptionId: String) -> (data: Data, savedAt: Date)?
}

/// Last snapshot per subscription as the raw server JSON, in the caches directory
/// (system-purgeable; it is a read cache, never a source of truth).
public struct FileSnapshotCache: SnapshotCache {
    private let directory: URL
    public init(directory: URL) { self.directory = directory }

    public static func defaultDirectory() -> URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("msas-snapshots", isDirectory: true)
    }

    private func file(_ id: String) -> URL {
        let safe = id.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? "series"
        return directory.appendingPathComponent(safe + ".json")
    }

    public func save(_ raw: Data, for subscriptionId: String) {
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        try? raw.write(to: file(subscriptionId), options: .atomic)
    }

    public func load(for subscriptionId: String) -> (data: Data, savedAt: Date)? {
        let url = file(subscriptionId)
        guard let data = try? Data(contentsOf: url),
              let date = (try? FileManager.default.attributesOfItem(atPath: url.path))?[.modificationDate] as? Date else { return nil }
        return (data, date)
    }
}

public final class InMemorySnapshotCache: SnapshotCache, @unchecked Sendable {
    private let lock = NSLock()
    private var items: [String: (Data, Date)] = [:]
    public init() {}
    public func save(_ raw: Data, for id: String) { lock.lock(); items[id] = (raw, Date()); lock.unlock() }
    public func load(for id: String) -> (data: Data, savedAt: Date)? {
        lock.lock(); defer { lock.unlock() }
        return items[id].map { ($0.0, $0.1) }
    }
}
