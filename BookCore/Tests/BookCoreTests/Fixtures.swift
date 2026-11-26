@testable import BookCore

/// A tiny 3-dimensional "embedding space" that's easy to reason about:
/// axis 0 = fantasy, axis 1 = sci-fi, axis 2 = romance.
enum Fixtures {
    static func item(_ id: String, _ type: MediaType, _ vector: [Float]) -> CatalogItem {
        CatalogItem(id: id, title: id, mediaType: type, embedding: Embedding(vector))
    }

    // Things users like
    static let fantasyAnime = item("fantasy-anime", .anime, [1, 0, 0])
    static let scifiGame = item("scifi-game", .videoGame, [0, 1, 0])
    static let scifiMovie = item("scifi-movie", .movie, [0, 1, 0])
    static let romanceMovie = item("romance-movie", .movie, [0, 0, 1])

    // Books
    static let fantasyBook = item("fantasy-book", .book, [0.9, 0.1, 0])
    static let fantasyBookSequel = item("fantasy-book-2", .book, [0.88, 0.12, 0])
    static let scifiBook = item("scifi-book", .book, [0.1, 0.9, 0])
    static let romanceBook = item("romance-book", .book, [0, 0.1, 0.9])
    static let mixedBook = item("mixed-book", .book, [0.6, 0.6, 0])

    static var catalog: Catalog {
        try! Catalog(items: [
            fantasyAnime, scifiGame, scifiMovie, romanceMovie,
            fantasyBook, fantasyBookSequel, scifiBook, romanceBook, mixedBook,
        ])
    }
}

func approxEqual(_ a: Float, _ b: Float, tolerance: Float = 1e-5) -> Bool {
    abs(a - b) <= tolerance
}
