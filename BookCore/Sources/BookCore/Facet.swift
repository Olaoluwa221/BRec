public enum Facet: String, CaseIterable, Codable, Sendable {
    case tone
    case themes
    case setting
    case characters
    case story
    case audience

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
