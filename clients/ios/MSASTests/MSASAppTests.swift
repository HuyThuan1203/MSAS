import XCTest
import MSASCore
@testable import MSAS

final class MSASAppTests: XCTestCase {
    func testChartPaletteIsCanonical() {
        XCTAssertFalse(ChartTheme.hasGrid)
    }

    @MainActor
    func testModelDefaults() {
        let m = AppModel()
        XCTAssertEqual(m.t("chart"), Strings.text("chart", m.language))
    }

    func testInsecureRemoteRejectedByPolicy() {
        XCTAssertThrowsError(try EndpointPolicy.parse("http://10.1.2.3:8080"))
    }
}
