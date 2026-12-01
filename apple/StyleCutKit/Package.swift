// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "StyleCutKit",
    platforms: [.iOS(.v17), .macOS(.v14)],
    products: [.library(name: "StyleCutKit", targets: ["StyleCutKit"])],
    targets: [
        .target(name: "StyleCutKit"),
        .testTarget(name: "StyleCutKitTests", dependencies: ["StyleCutKit"]),
    ]
)
