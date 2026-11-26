/// What a user likes and dislikes, stored as catalog item ids.
///
/// This is plain data so it is easy to save (it's Codable) and easy to test.
/// Turning it into a taste vector is the `Recommender`'s job.
public struct TasteProfile: Codable, Equatable, Sendable {
    /// Liked item id -> weight. Onboarding favorites and thumbs-up both land here.
    public private(set) var liked: [String: Float] = [:]
    /// Item ids the user gave a thumbs-down.
    public private(set) var disliked: Set<String> = []

    public init() {}

    public var isEmpty: Bool { liked.isEmpty }

    /// Use a higher weight for "all-time favorite", lower for "it was fine".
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

    /// Every id the user has rated either way.
    public var ratedIDs: Set<String> {
        disliked.union(liked.keys)
    }
}
