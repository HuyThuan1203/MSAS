// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "MSASCore",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "MSASCore", targets: ["MSASCore"])],
    targets: [
        .target(name: "MSASCore"),
        .testTarget(name: "MSASCoreTests", dependencies: ["MSASCore"],
                    resources: [.copy("Fixtures")]),
    ]
)
