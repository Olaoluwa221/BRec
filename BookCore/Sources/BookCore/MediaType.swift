/// The kinds of things a user can say they like.
/// Only `.book` items are ever recommended; everything else is used to build taste.
public enum MediaType: String, Codable, CaseIterable, Sendable {
    case movie
    case tvShow
    case anime
    case animatedShow
    case videoGame
    case book
}
