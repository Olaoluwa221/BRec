import BookCore

extension MediaType {
    var displayName: String {
        switch self {
        case .movie: "Movie"
        case .tvShow: "TV show"
        case .anime: "Anime"
        case .animatedShow: "Animated show"
        case .videoGame: "Video game"
        case .book: "Book"
        }
    }

    var systemImage: String {
        switch self {
        case .movie: "film"
        case .tvShow: "tv"
        case .anime: "sparkles.tv"
        case .animatedShow: "paintpalette"
        case .videoGame: "gamecontroller"
        case .book: "book"
        }
    }
}

extension CatalogItem {
    var subtitle: String {
        [mediaType.displayName, year.map { String($0) }, creators.first]
            .compactMap { $0 }
            .joined(separator: " · ")
    }
}
