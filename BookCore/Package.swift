// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "BookCore",
    platforms: [
        .iOS(.v17),
        .macOS(.v14),
    ],
    products: [
        .library(name: "BookCore", targets: ["BookCore"]),
    ],
    targets: [
        .target(name: "BookCore"),
        .testTarget(name: "BookCoreTests", dependencies: ["BookCore"]),
    ]
)
