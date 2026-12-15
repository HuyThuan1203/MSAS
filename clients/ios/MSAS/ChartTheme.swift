import SwiftUI

/// Canonical MSAS chart palette (static/chart-theme.js). Independent of the dark app chrome:
/// do not tint, theme or "improve" these. No grid lines.
enum ChartTheme {
    static let background = Color(hex: 0xC6D2DF)
    static let upBody = Color.white                      // opacity 1.0
    static let downBody = Color(hex: 0x66BB6A).opacity(0.9)
    static let border = Color.black.opacity(0.6)
    static let wick = Color.black                        // opacity 1.0
    static let level = Color.black.opacity(0.75)
    static let hasGrid = false
}

extension Color {
    init(hex: UInt32) {
        self.init(.sRGB, red: Double((hex >> 16) & 0xFF) / 255, green: Double((hex >> 8) & 0xFF) / 255, blue: Double(hex & 0xFF) / 255, opacity: 1)
    }
}
