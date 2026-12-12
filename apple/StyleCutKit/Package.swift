// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "StyleCutKit",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "StyleCutKit", targets: ["StyleCutKit"]),
               .executable(name: "stylecut-vision", targets: ["stylecut-vision"])],
    targets: [
        .target(name: "StyleCutKit"),
        // Mac-only: body, hand and face tracks of a recorded take with Apple Vision, on this Mac (backend movement.py)
        .executableTarget(name: "stylecut-vision"),
        .testTarget(name: "StyleCutKitTests", dependencies: ["StyleCutKit"]),
    ]
)
