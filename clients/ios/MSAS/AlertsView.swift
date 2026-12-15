import SwiftUI
import MSASCore

struct AlertsView: View {
    @EnvironmentObject var model: AppModel
    var body: some View {
        NavigationStack {
            List(model.signals.reversed()) { e in
                VStack(alignment: .leading, spacing: 4) {
                    HStack {
                        Text(e.record.signal?.label ?? e.record.kind).font(.headline).strikethrough(e.record.isRetracted)
                        if let badge = e.record.correctionBadgeKey {
                            Text(model.t(badge)).font(.caption2.bold()).padding(.horizontal, 6)
                                .background((e.record.isRetracted ? Color.red : Color.blue).opacity(0.25), in: Capsule())
                        }
                        if e.record.provisional?.levels == true {
                            Text("provisional").font(.caption2).padding(.horizontal, 6).background(.orange.opacity(0.3), in: Capsule())
                        }
                        Spacer()
                        Text(e.record.candle?.closeUtc ?? "").font(.caption2).foregroundStyle(.secondary)
                    }
                    Text(e.record.text?.text(model.language)?.short ?? e.record.kind).font(.subheadline)
                }
                .accessibilityElement(children: .combine)
            }
            .overlay { if model.signals.isEmpty { Text(model.t("noAlerts")).foregroundStyle(.secondary) } }
            .navigationTitle(model.t("alerts"))
        }
    }
}
