import SwiftUI
import MSASCore

@MainActor
final class AppModel: ObservableObject {
    enum Tab: Hashable { case chart, watchlist, alerts, settings }

    @Published var tab: Tab = .chart
    @Published var serverURLText: String { didSet { defaults.set(serverURLText, forKey: "serverURL") } }
    @Published var language: Language { didSet { defaults.set(language.rawValue, forKey: "language") } }
    @Published var showMajor: Bool { didSet { defaults.set(showMajor, forKey: "layerMajor") } }
    @Published var showSignals: Bool { didSet { defaults.set(showSignals, forKey: "layerSignals") } }
    @Published var showPartial: Bool { didSet { defaults.set(showPartial, forKey: "layerPartial") } }
    @Published var state: LiveState?
    @Published var signals: [SignalEntry] = []
    @Published var series: [LiveStatus] = []
    @Published var selected: String?
    @Published var now = Date()
    @Published var message: String?
    @Published var hasToken = false

    let tokens: TokenStore = KeychainTokenStore()
    let push: PushRegistrar = NoopPushRegistrar()   // TODO(owner): real APNs registration, see docs/v7/IOS_BUILD_AND_INSTALL.md
    private let defaults = UserDefaults.standard
    private var client: LiveClient?
    private var consumer: Task<Void, Never>?
    private var ticker: Task<Void, Never>?
    private var lastCount = -1

    /// Plain http to a non-loopback host is only possible in DEBUG builds.
    var allowInsecureDebug: Bool {
        #if DEBUG
        return defaults.bool(forKey: "allowInsecureDebug")
        #else
        return false
        #endif
    }

    init() {
        let d = UserDefaults.standard
        serverURLText = d.string(forKey: "serverURL") ?? ""
        language = Language(rawValue: d.string(forKey: "language") ?? "en") ?? .en
        showMajor = d.object(forKey: "layerMajor") as? Bool ?? true
        showSignals = d.object(forKey: "layerSignals") as? Bool ?? true
        showPartial = d.object(forKey: "layerPartial") as? Bool ?? true
        hasToken = ((try? tokens.token()) ?? nil)?.isEmpty == false
    }

    func t(_ key: String) -> String { Strings.text(key, language) }

    func bootstrap() {
        if ticker == nil {
            ticker = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(nanoseconds: 1_000_000_000)
                    self?.now = Date()
                }
            }
        }
        Task { await refreshSeries() }
    }

    private func makeTransport() throws -> URLSessionTransport {
        let url = try EndpointPolicy.parse(serverURLText, allowInsecureDebug: allowInsecureDebug)
        return try URLSessionTransport(baseURL: url, tokens: tokens, allowInsecureDebug: allowInsecureDebug)
    }

    func saveToken(_ value: String) {
        do { try tokens.setToken(value.isEmpty ? nil : value); hasToken = !value.isEmpty; message = nil }
        catch { message = "Keychain error" }
    }

    func refreshSeries() async {
        guard !serverURLText.isEmpty else { return }
        do {
            let raw = try await makeTransport().fetchSeries()
            series = try MSASJSON.decoder.decode(SeriesList.self, from: raw).series
            message = nil
            if selected == nil, let first = series.first { select(first.subscriptionId) }
        } catch EndpointError.insecureScheme {
            message = "Plain http is only allowed for localhost. Use https."
        } catch LiveError.unauthorized {
            message = "Token rejected (401). Check Settings."
        } catch {
            message = "Server unreachable"
        }
    }

    func select(_ id: String) {
        consumer?.cancel()
        if let old = client { Task { await old.stop() } }
        selected = id; state = nil; signals = []; lastCount = -1
        guard let transport = try? makeTransport() else { message = "Invalid server URL"; return }
        let c = LiveClient(subscriptionId: id, transport: transport, cache: FileSnapshotCache(directory: FileSnapshotCache.defaultDirectory()))
        client = c
        consumer = Task { [weak self] in
            for await s in c.updates {
                guard let self else { return }
                self.state = s
                if s.closed.count != self.lastCount, !s.isCached {
                    self.lastCount = s.closed.count
                    if let list = try? await c.signals(limit: 200) { self.signals = list }
                }
            }
        }
        Task { await c.start() }
    }

    var badge: Badge? { state?.badge(now: now) }
    var ageSeconds: Double? { state?.ageSeconds(now: now) }
}
