import Foundation

/// Horizontal viewport of the chart in candle units. Pure value type so zoom/pan/follow
/// behaviour is unit-tested without UI. `rightEdge` is the (fractional) index at the right border.
public struct ChartViewport: Equatable, Sendable {
    public static let padding: Double = 3          // empty candle slots right of the newest candle
    public static let minVisible: Double = 10
    public static let maxVisible: Double = 400

    public var visibleCount: Double = 80
    public var rightEdge: Double = 0
    public var follow: Bool = true

    public init(visibleCount: Double = 80, follow: Bool = true) { self.visibleCount = visibleCount; self.follow = follow }

    public static func liveEdge(total: Int) -> Double { Double(total) + padding }

    /// Call when the number of candles changes. Following keeps the newest candle in view;
    /// a panned viewport never moves (no jump).
    public mutating func totalChanged(_ total: Int) {
        if follow { rightEdge = Self.liveEdge(total: total) }
    }

    public mutating func setFollow(_ on: Bool, total: Int) {
        follow = on
        if on { rightEdge = Self.liveEdge(total: total) }
    }

    /// Positive `candles` moves the view towards older candles (finger drags right).
    public mutating func pan(candles: Double, total: Int) {
        let live = Self.liveEdge(total: total)
        let lowest = min(visibleCount, live)
        rightEdge = min(live, max(lowest, rightEdge - candles))
        follow = rightEdge >= live - 0.5
        if follow { rightEdge = live }
    }

    /// `scale` > 1 zooms in. `anchor` (0...1 across the width) stays under the fingers.
    public mutating func zoom(scale: Double, anchor: Double, total: Int) {
        guard scale > 0 else { return }
        let anchorIndex = rightEdge - visibleCount * (1 - anchor)
        visibleCount = min(Self.maxVisible, max(Self.minVisible, visibleCount / scale))
        rightEdge = anchorIndex + visibleCount * (1 - anchor)
        let live = Self.liveEdge(total: total)
        rightEdge = min(live, max(min(visibleCount, live), rightEdge))
        follow = follow && rightEdge >= live - 0.5
        if follow { rightEdge = live }
    }

    /// Inclusive index range of candles intersecting the view, or nil when there are none.
    public func range(total: Int) -> ClosedRange<Int>? {
        guard total > 0 else { return nil }
        let first = max(0, Int((rightEdge - visibleCount).rounded(.down)))
        let last = min(total - 1, Int((rightEdge - 1).rounded(.down)))
        return first <= last ? first...last : nil
    }
}
