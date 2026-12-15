import SwiftUI
import MSASCore

struct BadgeView: View {
    let badge: Badge
    let lang: Language
    let age: Double?

    private var color: Color {
        switch badge.kind {
        case .live: return .green
        case .delayed, .gap, .reconnecting: return .orange
        case .marketClosed, .connecting: return .gray
        case .offline: return .red
        }
    }

    var text: String {
        var s = Strings.label(badge, lang)
        if let age, !badge.cached { s += String(format: " · %.0fs", age) }
        return s
    }

    var body: some View {
        Text(text)
            .font(.caption.weight(.bold))
            .padding(.horizontal, 8).padding(.vertical, 4)
            .background(color.opacity(0.25), in: Capsule())
            .overlay(Capsule().stroke(color, lineWidth: 1))
            .accessibilityLabel(text)
    }
}

struct ChartScreen: View {
    @EnvironmentObject var model: AppModel
    @State private var viewport = ChartViewport()

    var body: some View {
        NavigationStack {
            VStack(spacing: 8) {
                header
                if let state = model.state, !state.closed.isEmpty {
                    CandleChart(state: state, signals: model.signals, viewport: $viewport,
                                showMajor: model.showMajor, showSignals: model.showSignals, showPartial: model.showPartial)
                        .onChange(of: state.closed.count) { _, n in viewport.totalChanged(n) }
                        .onAppear { viewport.totalChanged(state.closed.count) }
                } else {
                    Spacer()
                    Text(model.message ?? (model.serverURLText.isEmpty ? model.t("settings") + ": " + model.t("serverURL") : "…"))
                        .foregroundStyle(.secondary).multilineTextAlignment(.center).padding()
                    Spacer()
                }
                if let m = model.message, model.state != nil { Text(m).font(.footnote).foregroundStyle(.orange) }
            }
            .padding(.horizontal)
            .navigationTitle(title)
            .navigationBarTitleDisplayMode(.inline)
        }
    }

    private var title: String {
        guard let s = model.state, let sym = s.symbol else { return "MSAS" }
        return "\(sym) \(s.timeframe ?? "")"
    }

    private var header: some View {
        HStack {
            if let b = model.badge { BadgeView(badge: b, lang: model.language, age: model.ageSeconds) }
            Spacer()
            Toggle(model.t("follow"), isOn: Binding(
                get: { viewport.follow },
                set: { viewport.setFollow($0, total: model.state?.closed.count ?? 0) }))
                .toggleStyle(.button)
                .font(.caption)
                .accessibilityHint("Keeps the newest candle in view")
        }
    }
}

struct CandleChart: View {
    let state: LiveState
    let signals: [SignalEntry]
    @Binding var viewport: ChartViewport
    let showMajor: Bool
    let showSignals: Bool
    let showPartial: Bool

    @State private var lastTranslation: CGFloat = 0
    @State private var pinchBase: Double?

    /// MH/ML: the levels carried by the newest signal record that has them (display only).
    private var levels: SignalLevels? { signals.last(where: { $0.record.levels?.mh != nil || $0.record.levels?.ml != nil })?.record.levels }

    var body: some View {
        GeometryReader { geo in
            Canvas { ctx, size in draw(ctx, size) }
                .frame(width: geo.size.width, height: geo.size.height)
                .background(ChartTheme.background)
                .clipShape(RoundedRectangle(cornerRadius: 6))
                .gesture(DragGesture(minimumDistance: 4)
                    .onChanged { v in
                        let cw = geo.size.width / viewport.visibleCount
                        viewport.pan(candles: Double(v.translation.width - lastTranslation) / cw, total: state.closed.count)
                        lastTranslation = v.translation.width
                    }
                    .onEnded { _ in lastTranslation = 0 })
                .simultaneousGesture(MagnifyGesture()
                    .onChanged { v in
                        let base = pinchBase ?? viewport.visibleCount
                        pinchBase = base
                        let target = base / max(0.05, v.magnification)
                        viewport.zoom(scale: viewport.visibleCount / target, anchor: Double(v.startAnchor.x), total: state.closed.count)
                    }
                    .onEnded { _ in pinchBase = nil })
                .accessibilityElement()
                .accessibilityLabel(summary)
                .accessibilityAddTraits(.isImage)
        }
    }

    private var summary: String {
        guard let last = state.closed.last else { return "Empty chart" }
        return "\(state.symbol ?? "") \(state.timeframe ?? ""), \(state.closed.count) closed candles, last close \(last.close)"
    }

    private func draw(_ ctx: GraphicsContext, _ size: CGSize) {
        let total = state.closed.count
        guard let r = viewport.range(total: total) else { return }
        let cw = size.width / viewport.visibleCount
        var visible = Array(state.closed[r])
        let partial = showPartial ? state.partial : nil
        if let p = partial, p.index >= r.lowerBound, p.index <= Int(viewport.rightEdge) { visible.append(p) }   // separate from closed
        var lo = visible.map(\.low).min() ?? 0, hi = visible.map(\.high).max() ?? 1
        if hi <= lo { hi = lo + 1 }
        let pad = (hi - lo) * 0.08
        lo -= pad; hi += pad
        func x(_ index: Int) -> CGFloat { size.width - CGFloat(viewport.rightEdge - Double(index)) * cw }
        func y(_ price: Double) -> CGFloat { size.height * CGFloat((hi - price) / (hi - lo)) }

        func drawCandle(_ c: Candle, forming: Bool) {
            let cx = x(c.index) - cw / 2
            var wick = Path(); wick.move(to: CGPoint(x: cx, y: y(c.high))); wick.addLine(to: CGPoint(x: cx, y: y(c.low)))
            ctx.stroke(wick, with: .color(ChartTheme.wick), lineWidth: 1)
            let top = y(max(c.open, c.close)), bottom = y(min(c.open, c.close))
            let rect = CGRect(x: cx - cw * 0.35, y: top, width: max(1, cw * 0.7), height: max(1, bottom - top))
            ctx.fill(Path(rect), with: .color(c.close >= c.open ? ChartTheme.upBody : ChartTheme.downBody))
            ctx.stroke(Path(rect), with: .color(ChartTheme.border), style: StrokeStyle(lineWidth: 1, dash: forming ? [3, 2] : []))
        }
        for c in visible { drawCandle(c, forming: c.index >= total) }

        if showMajor, let lv = levels {
            for (label, value) in [("MH", lv.mh), ("ML", lv.ml)] {
                guard let v = value, v >= lo, v <= hi else { continue }
                var line = Path(); line.move(to: CGPoint(x: 0, y: y(v))); line.addLine(to: CGPoint(x: size.width, y: y(v)))
                ctx.stroke(line, with: .color(ChartTheme.level), style: StrokeStyle(lineWidth: 1, dash: [6, 4]))
                ctx.draw(Text("\(label) \(String(format: "%g", v))").font(.caption2.monospaced()).foregroundColor(.black),
                         at: CGPoint(x: 4, y: y(v) - 8), anchor: .leading)
            }
        }
        if showSignals {
            for e in signals {
                guard let s = e.record.signal, ["S+", "C", "B"].contains(s.label), let idx = e.record.candle?.index,
                      idx >= r.lowerBound, idx <= r.upperBound else { continue }
                let c = state.closed[idx]
                let up = s.direction != "down"
                let pos = CGPoint(x: x(idx) - cw / 2, y: up ? y(c.high) - 12 : y(c.low) + 12)
                ctx.draw(Text(s.label).font(.caption.bold()).foregroundColor(.black), at: pos, anchor: .center)
            }
        }
    }
}
