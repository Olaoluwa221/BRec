public struct TasteProfile: Codable, Equatable, Sendable {
    public private(set) var liked: [String: Float] = [:]
    public private(set) var disliked: Set<String> = []

    public init() {}

    public var isEmpty: Bool { liked.isEmpty }

    public mutating func like(_ itemID: String, weight: Float = 1.0) {
        liked[itemID] = weight
        disliked.remove(itemID)
    }

    public mutating func dislike(_ itemID: String) {
        disliked.insert(itemID)
        liked.removeValue(forKey: itemID)
    }

    public mutating func forget(_ itemID: String) {
        liked.removeValue(forKey: itemID)
        disliked.remove(itemID)
    }

    public var ratedIDs: Set<String> {
        disliked.union(liked.keys)
    }
}
