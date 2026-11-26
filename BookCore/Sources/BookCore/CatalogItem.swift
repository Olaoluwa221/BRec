import Foundation

/// One movie, show, anime, game or book in the catalog, with its precomputed embeddings.
/// Two items are equal when their ids match.
public struct CatalogItem: Identifiable, Codable, Hashable, Sendable {
    /// Stable, unique id, e.g. "tmdb-movie-603", "anilist-21", "igdb-1942", "ol-OL27448W".
    public let id: String
    public let title: String
    public let mediaType: MediaType
    public let genres: [String]
    public let year: Int?
    /// Authors for books; empty for most other items.
    public let creators: [String]
    /// Poster or cover image, if the source had one.
    public let image: URL?
    /// The whole item in one vector (title, genres, themes and synopsis together).
    public let embedding: Embedding
    /// Short descriptions per facet. The pipeline includes these for books only.
    public let facetText: [Facet: String]
    /// One vector per facet, stored in `Facet.allCases` order; nil where the item has none.
    let facetEmbeddings: [Embedding?]

    public init(id: String,
                title: String,
                mediaType: MediaType,
                genres: [String] = [],
                year: Int? = nil,
                creators: [String] = [],
                image: URL? = nil,
                embedding: Embedding,
                facets: [Facet: Embedding] = [:],
                facetText: [Facet: String] = [:]) {
        self.id = id
        self.title = title
        self.mediaType = mediaType
        self.genres = genres
        self.year = year
        self.creators = creators
        self.image = image
        self.embedding = embedding
        self.facetText = facetText
        self.facetEmbeddings = Facet.allCases.map { facets[$0] }
    }

    /// The vector for one facet, if the item has it.
    public func facet(_ facet: Facet) -> Embedding? {
        facetEmbeddings[facet.index]
    }

    public var hasFacets: Bool {
        facetEmbeddings.contains { $0 != nil }
    }

    private enum CodingKeys: String, CodingKey {
        case id, title, mediaType, genres, year, creators, image, embedding, facets, facetText
    }

    /// Optional fields may be missing from the JSON (the pipeline leaves out empty values).
    /// Unknown facet names are ignored, so older apps can read newer catalogs.
    public init(from decoder: any Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = try c.decode(String.self, forKey: .title)
        mediaType = try c.decode(MediaType.self, forKey: .mediaType)
        genres = try c.decodeIfPresent([String].self, forKey: .genres) ?? []
        year = try c.decodeIfPresent(Int.self, forKey: .year)
        creators = try c.decodeIfPresent([String].self, forKey: .creators) ?? []
        image = try? c.decodeIfPresent(URL.self, forKey: .image)
        embedding = try c.decode(Embedding.self, forKey: .embedding)

        let rawFacets = try c.decodeIfPresent([String: Embedding].self, forKey: .facets) ?? [:]
        facetEmbeddings = Facet.allCases.map { rawFacets[$0.rawValue] }

        let rawText = try c.decodeIfPresent([String: String].self, forKey: .facetText) ?? [:]
        var text: [Facet: String] = [:]
        for (key, value) in rawText {
            if let facet = Facet(rawValue: key) { text[facet] = value }
        }
        facetText = text
    }

    public func encode(to encoder: any Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(title, forKey: .title)
        try c.encode(mediaType, forKey: .mediaType)
        try c.encode(genres, forKey: .genres)
        try c.encodeIfPresent(year, forKey: .year)
        if !creators.isEmpty { try c.encode(creators, forKey: .creators) }
        try c.encodeIfPresent(image, forKey: .image)
        try c.encode(embedding, forKey: .embedding)

        var facets: [String: Embedding] = [:]
        for facet in Facet.allCases {
            if let vector = facetEmbeddings[facet.index] { facets[facet.rawValue] = vector }
        }
        if !facets.isEmpty { try c.encode(facets, forKey: .facets) }
        if !facetText.isEmpty {
            var texts: [String: String] = [:]
            for (facet, text) in facetText { texts[facet.rawValue] = text }
            try c.encode(texts, forKey: .facetText)
        }
    }

    public static func == (lhs: CatalogItem, rhs: CatalogItem) -> Bool {
        lhs.id == rhs.id
    }

    public func hash(into hasher: inout Hasher) {
        hasher.combine(id)
    }
}
