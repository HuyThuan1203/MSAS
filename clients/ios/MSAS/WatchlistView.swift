import SwiftUI
import MSASCore

struct WatchlistView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        NavigationStack {
            List(model.series, id: \.subscriptionId) { s in
                Button {
                    model.select(s.subscriptionId); model.tab = .chart
                } label: {
                    HStack {
                        VStack(alignment: .leading) {
                            Text("\(s.symbol ?? "?") \(s.timeframe ?? "")").font(.headline)
                            Text(s.provider ?? "").font(.caption).foregroundStyle(.secondary)
                        }
                        Spacer()
                        BadgeView(badge: BadgeMachine.badge(serverStatus: s.status, connection: .streaming,
                                                            ageSeconds: s.freshnessMs.map { Double($0) / 1000 }, cached: false),
                                  lang: model.language, age: nil)
                    }
                }
                .accessibilityLabel("\(s.symbol ?? "") \(s.timeframe ?? "") \(s.status)")
            }
            .overlay { if model.series.isEmpty { Text(model.message ?? "…").foregroundStyle(.secondary) } }
            .refreshable { await model.refreshSeries() }
            .navigationTitle(model.t("watchlist"))
        }
    }
}
