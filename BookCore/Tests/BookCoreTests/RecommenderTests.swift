import Foundation
import Testing
@testable import BookCore

struct RecommenderTests {
    let catalog = Fixtures.catalog
    let plain = Recommender(diversity: 0) // pure similarity ranking, easier to reason about

    @Test func emptyProfileGetsNoRecommendations() {
        #expect(plain.recommend(for: TasteProfile(), from: catalog).isEmpty)
    }

    @Test func likesMissingFromCatalogAreIgnored() {
        var profile = TasteProfile()
        profile.like("not-in-catalog")
        #expect(plain.recommend(for: profile, from: catalog).isEmpty)
    }

    @Test func fantasyFanGetsFantasyBooksFirst() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)
        let ids = plain.recommend(for: profile, from: catalog, limit: 3).map(\.book.id)
        #expect(ids == ["fantasy-book", "fantasy-book-2", "mixed-book"])
    }

    @Test func multiInterestServesEachTasteInsteadOfTheBlend() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)
        profile.like(Fixtures.scifiGame.id)
        // Averaging would point at the half-fantasy, half-sci-fi "mixed" book.
        // Multi-interest matching gives the best book for each taste instead.
        let ids = plain.recommend(for: profile, from: catalog, limit: 2).map(\.book.id)
        #expect(ids == ["fantasy-book", "scifi-book"])
    }

    @Test func highPoolingTemperatureBehavesLikeAveraging() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)
        profile.like(Fixtures.scifiGame.id)
        let averaging = Recommender(poolingTemperature: 10, diversity: 0)
        #expect(averaging.recommend(for: profile, from: catalog, limit: 1).first?.book.id == "mixed-book")
    }

    @Test func onlyBooksAreRecommended() {
        var profile = TasteProfile()
        profile.like(Fixtures.romanceMovie.id)
        let results = plain.recommend(for: profile, from: catalog, limit: 100)
        #expect(results.allSatisfy { $0.book.mediaType == .book })
        #expect(results.count == catalog.items(of: .book).count)
    }

    @Test func ratedAndExcludedBooksAreSkipped() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)
        profile.like(Fixtures.fantasyBook.id)      // already liked
        profile.dislike(Fixtures.mixedBook.id)     // thumbs-down
        let ids = Set(plain.recommend(for: profile, from: catalog,
                                      excluding: [Fixtures.fantasyBookSequel.id], // "already read"
                                      limit: 100).map(\.book.id))
        #expect(ids == ["scifi-book", "romance-book"])
    }

    @Test func dislikesPushRecommendationsAway() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)
        profile.like(Fixtures.scifiGame.id)
        profile.dislike(Fixtures.scifiMovie.id)
        let results = plain.recommend(for: profile, from: catalog, limit: 100)
        let fantasy = results.first { $0.book.id == "fantasy-book" }!
        let scifi = results.first { $0.book.id == "scifi-book" }!
        #expect(fantasy.score > scifi.score)
    }

    @Test func diversityAvoidsNearDuplicates() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)

        let similarOnly = plain.recommend(for: profile, from: catalog, limit: 2).map(\.book.id)
        #expect(similarOnly == ["fantasy-book", "fantasy-book-2"])

        let varied = Recommender(diversity: 0.8).recommend(for: profile, from: catalog, limit: 2).map(\.book.id)
        #expect(varied.first == "fantasy-book")
        #expect(varied.last != "fantasy-book-2")
    }

    @Test func explainsPicksWithMostSimilarLikedItems() {
        var profile = TasteProfile()
        profile.like(Fixtures.scifiGame.id)
        profile.like(Fixtures.fantasyAnime.id)
        profile.like(Fixtures.romanceMovie.id)
        let rec = plain.recommend(for: profile, from: catalog, limit: 100)
            .first { $0.book.id == "fantasy-book" }!
        // Romance has zero overlap with this book, so it's never used as a reason.
        #expect(rec.because.map(\.id) == ["fantasy-anime", "scifi-game"])
        #expect(rec.sharedFacets.isEmpty) // this catalog has no facets
    }

    @Test func respectsLimit() {
        var profile = TasteProfile()
        profile.like(Fixtures.fantasyAnime.id)
        #expect(Recommender().recommend(for: profile, from: catalog, limit: 2).count == 2)
        #expect(Recommender().recommend(for: profile, from: catalog, limit: 0).isEmpty)
    }
}

struct FacetMatchingTests {
    // A dark show, a book that is similar "overall" but different in feel,
    // and a book that is a little less similar overall but matches tone and themes.
    let darkShow = CatalogItem(id: "dark-show", title: "Dark Show", mediaType: .tvShow,
                               embedding: Embedding([1, 0]),
                               facets: [.tone: Embedding([1, 0]), .themes: Embedding([1, 0])])
    let sameOverall = CatalogItem(id: "same-overall-book", title: "Same Overall", mediaType: .book,
                                  embedding: Embedding([1, 0]),
                                  facets: [.tone: Embedding([0, 1]), .themes: Embedding([0, 1])])
    let sameFeel = CatalogItem(id: "same-feel-book", title: "Same Feel", mediaType: .book,
                               embedding: Embedding([0.8, 0.6]),
                               facets: [.tone: Embedding([0.9, 0.436]), .themes: Embedding([1, 0])],
                               facetText: [.themes: "power, betrayal"])

    /// Facet-heavy weights (the app's old hand-set ones), to test the facet mechanism itself.
    let facetHeavy = Recommender(facetWeights: [.themes: 0.25, .tone: 0.20, .story: 0.10, .characters: 0.10,
                                                .setting: 0.08, .audience: 0.07],
                                 overallWeight: 0.2, dislikePenalty: 0.5, diversity: 0)

    @Test func facetsCanOutweighOverallSimilarity() throws {
        let catalog = try Catalog(items: [darkShow, sameOverall, sameFeel])
        var profile = TasteProfile()
        profile.like(darkShow.id)
        let picks = facetHeavy.recommend(for: profile, from: catalog, limit: 2)
        #expect(picks.map(\.book.id) == ["same-feel-book", "same-overall-book"])
        #expect(approxEqual(picks[0].score, 0.9077, tolerance: 1e-3))
        #expect(picks[0].because.map(\.id) == ["dark-show"])
        #expect(picks[0].sharedFacets == [.themes, .tone])
    }

    @Test func learnedDefaultsLeanOnTheOverallEmbedding() throws {
        // The learned weights put about two-thirds of the weight on the overall embedding,
        // so here the book that matches overall wins, unlike with facet-heavy weights.
        let catalog = try Catalog(items: [darkShow, sameOverall, sameFeel])
        var profile = TasteProfile()
        profile.like(darkShow.id)
        let picks = Recommender(diversity: 0).recommend(for: profile, from: catalog, limit: 2)
        #expect(picks.map(\.book.id) == ["same-overall-book", "same-feel-book"])
    }

    @Test func learnedDefaultWeightsSumToOne() {
        var total = Recommender.defaultOverallWeight
        for weight in Recommender.defaultFacetWeights.values { total += weight }
        #expect(approxEqual(total, 1, tolerance: 0.01))
        let recommender = Recommender()
        #expect(recommender.overallWeight == Recommender.defaultOverallWeight)
        #expect(recommender.dislikePenalty == Recommender.defaultDislikePenalty)
    }

    @Test func withoutFacetWeightsOnlyOverallCounts() {
        let overallOnly = Recommender(facetWeights: [:])
        #expect(approxEqual(overallOnly.similarity(darkShow, sameOverall), 1))
        #expect(approxEqual(overallOnly.similarity(darkShow, sameFeel), 0.8))
    }

    @Test func missingFacetsFallBackToOverall() {
        let plainBook = CatalogItem(id: "plain", title: "Plain", mediaType: .book, embedding: Embedding([1, 0]))
        #expect(approxEqual(Recommender().similarity(darkShow, plainBook), 1))
    }

    @Test func decodesFacetsFromJSONAndIgnoresUnknownOnes() throws {
        let json = """
        [{"id": "b", "title": "B", "mediaType": "book", "embedding": "fwA=",
          "facets": {"tone": "fwA=", "themes": [0, 1], "smell": [1, 0]},
          "facetText": {"themes": "found family", "smell": "x"}}]
        """
        let item = try #require(try Catalog(jsonData: Data(json.utf8)).item(id: "b"))
        #expect(item.embedding.values == [1, 0])
        #expect(item.facet(.tone)?.values == [1, 0])
        #expect(item.facet(.themes)?.values == [0, 1])
        #expect(item.facet(.setting) == nil)
        #expect(item.facetText == [.themes: "found family"])
    }

    @Test func rejectsMixedFacetSizes() {
        let a = CatalogItem(id: "a", title: "A", mediaType: .book, embedding: Embedding([1, 0]),
                            facets: [.tone: Embedding([1, 0])])
        let b = CatalogItem(id: "b", title: "B", mediaType: .book, embedding: Embedding([1, 0]),
                            facets: [.tone: Embedding([1, 0, 0])])
        #expect(throws: CatalogError.facetDimensionMismatch(itemID: "b", facet: .tone, expected: 2, found: 3)) {
            try Catalog(items: [a, b])
        }
    }
}

struct TasteProfileTests {
    @Test func likeAndDislikeAreMutuallyExclusive() {
        var profile = TasteProfile()
        profile.like("a")
        profile.dislike("a")
        #expect(profile.liked["a"] == nil)
        #expect(profile.disliked == ["a"])
        profile.like("a", weight: 2)
        #expect(profile.liked["a"] == 2)
        #expect(profile.disliked.isEmpty)
        profile.forget("a")
        #expect(profile.ratedIDs.isEmpty)
    }

    @Test func survivesSaveAndLoad() throws {
        var profile = TasteProfile()
        profile.like("a", weight: 1.5)
        profile.dislike("b")
        let data = try JSONEncoder().encode(profile)
        #expect(try JSONDecoder().decode(TasteProfile.self, from: data) == profile)
    }
}
