import Foundation
import Testing
@testable import BookCore

struct CatalogTests {
    @Test func rejectsEmptyCatalog() {
        #expect(throws: CatalogError.empty) {
            try Catalog(items: [])
        }
    }

    @Test func rejectsDuplicateIDs() {
        #expect(throws: CatalogError.duplicateID("a")) {
            try Catalog(items: [
                Fixtures.item("a", .book, [1, 0]),
                Fixtures.item("a", .movie, [0, 1]),
            ])
        }
    }

    @Test func rejectsMixedEmbeddingSizes() {
        #expect(throws: CatalogError.dimensionMismatch(itemID: "b", expected: 2, found: 3)) {
            try Catalog(items: [
                Fixtures.item("a", .book, [1, 0]),
                Fixtures.item("b", .book, [1, 0, 0]),
            ])
        }
    }

    @Test func loadsFromJSON() throws {
        let json = """
        [
          {"id": "tmdb-movie-1", "title": "Spirited Away", "mediaType": "movie",
           "genres": ["Fantasy", "Animation"], "year": 2001, "embedding": [0.1, 0.2, 0.3]},
          {"id": "ol-1", "title": "A Wizard of Earthsea", "mediaType": "book",
           "genres": ["Fantasy"], "embedding": [0.3, 0.2, 0.1]}
        ]
        """
        let catalog = try Catalog(jsonData: Data(json.utf8))
        #expect(catalog.items.count == 2)
        #expect(catalog.dimension == 3)
        #expect(catalog.item(id: "ol-1")?.year == nil)
        #expect(catalog.item(id: "tmdb-movie-1")?.genres == ["Fantasy", "Animation"])
        #expect(catalog.items(of: .book).map(\.id) == ["ol-1"])
    }

    @Test func searchIgnoresCaseAndAccents() throws {
        let catalog = try Catalog(items: [
            CatalogItem(id: "1", title: "Pokémon Red", mediaType: .videoGame, embedding: Embedding([1])),
            CatalogItem(id: "2", title: "Dune", mediaType: .book, embedding: Embedding([1])),
        ])
        #expect(catalog.search("POKEMON").map(\.id) == ["1"])
        #expect(catalog.search("   ").isEmpty)
    }

    @Test func searchPutsPrefixMatchesFirstAndFiltersByType() throws {
        let catalog = try Catalog(items: [
            CatalogItem(id: "1", title: "Children of Dune", mediaType: .book, embedding: Embedding([1])),
            CatalogItem(id: "2", title: "Dune", mediaType: .book, embedding: Embedding([1])),
            CatalogItem(id: "3", title: "Dune: Part Two", mediaType: .movie, embedding: Embedding([1])),
        ])
        #expect(catalog.search("dune").map(\.id) == ["2", "3", "1"])
        #expect(catalog.search("dune", in: [.movie]).map(\.id) == ["3"])
    }

    @Test func decodesPipelineFieldsAndToleratesMissingOnes() throws {
        let json = """
        [
          {"id": "ol-OL27448W", "title": "The Lord of the Rings", "mediaType": "book",
           "genres": ["Fantasy"], "year": 1954, "creators": ["J.R.R. Tolkien"],
           "image": "https://covers.openlibrary.org/b/id/1-M.jpg", "embedding": [0.1, 0.2]},
          {"id": "igdb-1", "title": "Mystery Game", "mediaType": "videoGame", "embedding": [0.2, 0.1]}
        ]
        """
        let catalog = try Catalog(jsonData: Data(json.utf8))
        let book = try #require(catalog.item(id: "ol-OL27448W"))
        #expect(book.creators == ["J.R.R. Tolkien"])
        #expect(book.image?.host() == "covers.openlibrary.org")
        let game = try #require(catalog.item(id: "igdb-1"))
        #expect(game.creators.isEmpty && game.genres.isEmpty && game.year == nil && game.image == nil)
    }

    @Test func popularKeepsFileOrderAndFiltersByType() throws {
        let catalog = try Catalog(items: [
            CatalogItem(id: "1", title: "Z movie", mediaType: .movie, embedding: Embedding([1])),
            CatalogItem(id: "2", title: "A book", mediaType: .book, embedding: Embedding([1])),
            CatalogItem(id: "3", title: "B book", mediaType: .book, embedding: Embedding([1])),
        ])
        #expect(catalog.popular(limit: 2).map(\.id) == ["1", "2"])
        #expect(catalog.popular(in: [.book]).map(\.id) == ["2", "3"])
    }
}
