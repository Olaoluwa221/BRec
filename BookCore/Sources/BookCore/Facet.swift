/// The aspects every catalog item is broken down into, whatever its medium.
/// The pipeline asks an LLM to describe each item along these facets in
/// medium-neutral words, then embeds each facet separately, so a dark,
/// political game and a dark, political novel line up facet by facet.
public enum Facet: String, CaseIterable, Codable, Sendable {
    case tone        // mood and emotional feel
    case themes      // central ideas and questions
    case setting     // world, era, place
    case characters  // protagonist types and relationships
    case story       // premise, plot shape, pacing
    case audience    // intended audience and content intensity

    /// Lowercase name for sentences like "similar tone and themes".
    public var displayName: String {
        switch self {
        case .tone: "tone"
        case .themes: "themes"
        case .setting: "setting"
        case .characters: "characters"
        case .story: "story"
        case .audience: "audience"
        }
    }

    /// Position in `Facet.allCases`, used for fast array storage.
    var index: Int {
        switch self {
        case .tone: 0
        case .themes: 1
        case .setting: 2
        case .characters: 3
        case .story: 4
        case .audience: 5
        }
    }
}
