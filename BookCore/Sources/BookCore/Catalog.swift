import Foundation

public enum CatalogError: Error, Equatable {
    case empty
    case duplicateID(String)
    case dimensionMismatch(itemID: String, expected: Int, found: Int)
    case facetDimensionMismatch(itemID: String, facet: Facet, expected: Int, found: Int)
}

/// Every item the app knows about. Validated on creation so the rest of the
/// code can assume ids are unique, all embeddings have the same dimension,
/// and each facet's vectors have the same dimension as each other.
public struct Catalog: Sendable {
    /// In file order. Catalogs from the pipeline are ordered most popular first.
    public let items: [CatalogItem]
    public let dimension: Int
    private let itemsByID: [String: CatalogItem]
    /// Folded titles, computed once so search stays fast on big catalogs.
    private let searchKeys: [String]

    public init(items: [CatalogItem]) throws {
        guard let first = items.first else { throw CatalogError.empty }
        var byID: [String: CatalogItem] = [:]
        var facetDimensions: [Facet: Int] = [:]
        for item in items {
            for facet in Facet.allCases {
                guard let vector = item.facet(facet) else { continue }
                if let expected = facetDimensions[facet], expected != vector.dimension {
                    throw CatalogError.facetDimensionMismatch(itemID: item.id, facet: facet,
                                                              expected: expected, found: vector.dimension)
                }
                facetDimensions[facet] = vector.dimension
            }
            guard item.embedding.dimension == first.embedding.dimension else {
                throw CatalogError.dimensionMismatch(itemID: item.id,
                                                     expected: first.embedding.dimension,
                                                     found: item.embedding.dimension)
            }
            guard byID[item.id] == nil else { throw CatalogError.duplicateID(item.id) }
            byID[item.id] = item
        }
        self.items = items
        self.dimension = first.embedding.dimension
        self.itemsByID = byID
        self.searchKeys = items.map { Catalog.fold($0.title) }
    }

    /// Loads a catalog from a JSON array of items (the format your Python
    /// embedding script should write).
    public init(jsonData: Data) throws {
        let items = try JSONDecoder().decode([CatalogItem].self, from: jsonData)
        try self.init(items: items)
    }

    public func item(id: String) -> CatalogItem? {
        itemsByID[id]
    }

    public func items(of type: MediaType) -> [CatalogItem] {
        items.filter { $0.mediaType == type }
    }

    /// Simple title search for the "pick your favorites" screen.
    /// Ignores case and accents ("pokemon" finds "Pokémon").
    public func search(_ query: String,
                       in types: Set<MediaType> = Set(MediaType.allCases),
                       limit: Int = 20) -> [CatalogItem] {
        let needle = Catalog.fold(query.trimmingCharacters(in: .whitespacesAndNewlines))
        guard !needle.isEmpty else { return [] }
        // Titles that start with the query come first; otherwise keep catalog
        // order (most popular first for pipeline catalogs).
        let matches = items.indices.filter {
            types.contains(items[$0].mediaType) && searchKeys[$0].contains(needle)
        }
        let sorted = matches.sorted { a, b in
            let aPrefix = searchKeys[a].hasPrefix(needle)
            let bPrefix = searchKeys[b].hasPrefix(needle)
            if aPrefix != bPrefix { return aPrefix }
            return a < b
        }
        return sorted.prefix(limit).map { items[$0] }
    }

    /// The first `limit` items of the given types, in catalog order (most popular first
    /// for pipeline catalogs). Used for browsing before the user types anything.
    public func popular(in types: Set<MediaType> = Set(MediaType.allCases), limit: Int = 200) -> [CatalogItem] {
        Array(items.lazy.filter { types.contains($0.mediaType) }.prefix(limit))
    }

    static func fold(_ s: String) -> String {
        s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: nil)
    }
}
