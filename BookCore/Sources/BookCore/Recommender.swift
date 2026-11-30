import Foundation

/// A recommended book, with the liked items that most explain the pick.
public struct Recommendation: Identifiable, Sendable {
    public let book: CatalogItem
    /// How well the book matches the user's taste, roughly -1...1.
    public let score: Float
    /// The user's liked items most similar to this book, best first.
    /// Use these for "Because you liked X and Y".
    public let because: [CatalogItem]
    /// The facets where the book is closest to `because.first`, strongest first
    /// ("similar tone and themes"). Empty when the catalog has no facets.
    public let sharedFacets: [Facet]

    public var id: String { book.id }
}

/// Content-based recommender with multi-interest matching.
///
/// 1. **Item similarity**: two items are compared on their overall embedding and,
///    when both have them, facet by facet (tone with tone, themes with themes...).
///    The result is a weighted average of those similarities.
/// 2. **Multi-interest pooling**: each book is compared with *every* liked item,
///    and the similarities are combined with a weighted "soft maximum". A book that
///    strongly matches one of the user's tastes scores well even if it has nothing
///    to do with their other tastes, so a horror-and-romance fan gets great horror
///    and great romance picks instead of a bland average of the two.
/// 3. **Dislikes** subtract a penalty based on the closest disliked item.
/// 4. **Variety**: maximal marginal relevance avoids near-duplicate picks.
///
/// The default weights are **learned**, not hand-set: a logistic regression trained on
/// 2,341 Amazon reviewers (films they liked -> books they enjoyed), then rescaled to raw
/// similarities and normalized so all seven weights sum to 1. On held-out reviewers this
/// scoring gets Hit@10 22.5% vs 16.8% for the old hand-set weights (see the evaluation
/// report, pipeline/evaluate.py). The overall embedding carries most of the signal.
public struct Recommender: Sendable {
    /// Learned facet weights (see the type's documentation). The old hand-set weights were
    /// themes 0.25, tone 0.20, story 0.10, characters 0.10, setting 0.08, audience 0.07,
    /// with overall 0.20.
    public static let defaultFacetWeights: [Facet: Float] = [
        .characters: 0.107, .setting: 0.082, .tone: 0.055, .themes: 0.043, .story: 0.024, .audience: 0.013,
    ]
    /// Learned weight of the overall embedding.
    public static let defaultOverallWeight: Float = 0.677
    /// Chosen on held-out reviewers: dislikes barely helped in the evaluation data, and a
    /// penalty of 0.1 scored best (0.5 cost about half a point of Hit@10). It still pushes
    /// recommendations away from thumbs-down items.
    public static let defaultDislikePenalty: Float = 0.1

    /// Weight of each facet in item similarity (missing facets count as 0).
    public var facetWeights: [Facet: Float] { didSet { weightTable = Recommender.table(facetWeights) } }
    /// Weight of the overall embedding in item similarity.
    public var overallWeight: Float
    /// How "max-like" the pooling over liked items is. Small (0.05) ≈ only the best match
    /// counts; large (1) ≈ a plain average. 0.1 lets the best match lead while several
    /// good matches still add up a little (chosen on held-out reviewers; it beat averaging).
    public var poolingTemperature: Float
    /// How strongly the closest thumbs-down item lowers a book's score (0 = ignore dislikes).
    public var dislikePenalty: Float
    /// 0 = purely most-similar books; higher values trade similarity for variety
    /// between the picks (maximal marginal relevance). 0.2...0.4 is a good start.
    public var diversity: Float
    /// How many liked items to return in `Recommendation.because`.
    public var explanationCount: Int

    private var weightTable: [Float]

    public init(facetWeights: [Facet: Float] = Recommender.defaultFacetWeights,
                overallWeight: Float = Recommender.defaultOverallWeight,
                poolingTemperature: Float = 0.1,
                dislikePenalty: Float = Recommender.defaultDislikePenalty,
                diversity: Float = 0.3,
                explanationCount: Int = 2) {
        self.facetWeights = facetWeights
        self.weightTable = Recommender.table(facetWeights)
        self.overallWeight = overallWeight
        self.poolingTemperature = poolingTemperature
        self.dislikePenalty = dislikePenalty
        self.diversity = min(max(diversity, 0), 1)
        self.explanationCount = explanationCount
    }

    // MARK: - Item similarity

    /// Similarity of two items, -1...1: a weighted average of overall similarity and
    /// the similarity of every facet both items have.
    public func similarity(_ a: CatalogItem, _ b: CatalogItem) -> Float {
        var total = overallWeight * a.embedding.cosineSimilarity(to: b.embedding)
        var weightSum = overallWeight
        for index in 0..<weightTable.count {
            let weight = weightTable[index]
            guard weight > 0,
                  let fa = a.facetEmbeddings[index],
                  let fb = b.facetEmbeddings[index],
                  fa.dimension == fb.dimension else { continue }
            total += weight * fa.cosineSimilarity(to: fb)
            weightSum += weight
        }
        return weightSum > 0 ? total / weightSum : 0
    }

    /// Facets both items have, most similar first.
    public func sharedFacets(_ a: CatalogItem, _ b: CatalogItem) -> [Facet] {
        var pairs: [(facet: Facet, score: Float)] = []
        for facet in Facet.allCases {
            guard let fa = a.facet(facet), let fb = b.facet(facet), fa.dimension == fb.dimension else { continue }
            pairs.append((facet: facet, score: fa.cosineSimilarity(to: fb)))
        }
        pairs.sort { (x: (facet: Facet, score: Float), y: (facet: Facet, score: Float)) -> Bool in
            x.score > y.score
        }
        var result: [Facet] = []
        for pair in pairs {
            result.append(pair.facet)
        }
        return result
    }

    // MARK: - Recommending

    /// Top `limit` books for this profile. Never returns books the user already
    /// rated or that are in `excluding` (e.g. books marked "already read").
    public func recommend(for profile: TasteProfile,
                          from catalog: Catalog,
                          excluding excluded: Set<String> = [],
                          limit: Int = 10) -> [Recommendation] {
        guard limit > 0 else { return [] }
        var liked: [(item: CatalogItem, weight: Float)] = []
        for (id, weight) in profile.liked {
            if let item = catalog.item(id: id) {
                liked.append((item: item, weight: max(weight, Float(0.0001))))
            }
        }
        liked.sort { (a: (item: CatalogItem, weight: Float), b: (item: CatalogItem, weight: Float)) -> Bool in
            a.item.id < b.item.id
        }
        guard !liked.isEmpty else { return [] }
        var disliked: [CatalogItem] = []
        for id in profile.disliked.sorted() {
            if let item = catalog.item(id: id) { disliked.append(item) }
        }
        var totalWeight: Float = 0
        for entry in liked { totalWeight += entry.weight }
        let skip = excluded.union(profile.ratedIDs)

        var similarities = [Float](repeating: 0, count: liked.count)
        var scored: [(book: CatalogItem, score: Float)] = []
        for book in catalog.items(of: .book) where !skip.contains(book.id) {
            for (i, entry) in liked.enumerated() {
                similarities[i] = similarity(entry.item, book)
            }
            var score = pool(similarities, liked: liked, totalWeight: totalWeight)
            if dislikePenalty > 0, !disliked.isEmpty {
                var closest: Float = 0
                for (index, item) in disliked.enumerated() {
                    let value: Float = similarity(item, book)
                    if index == 0 || value > closest { closest = value }
                }
                if closest > 0 { score -= dislikePenalty * closest }
            }
            scored.append((book: book, score: score))
        }
        scored.sort { (a: (book: CatalogItem, score: Float), b: (book: CatalogItem, score: Float)) -> Bool in
            if a.score != b.score { return a.score > b.score }
            return a.book.id < b.book.id
        }

        // Only re-rank the strongest candidates for variety; keeps this fast on big catalogs.
        let poolSize: Int = max(limit * 10, 50)
        let candidates: [(book: CatalogItem, score: Float)] = Array(scored.prefix(poolSize))
        let picked: [(book: CatalogItem, score: Float)]
        if diversity > 0 {
            picked = pickDiverse(from: candidates, limit: limit)
        } else {
            picked = Array(candidates.prefix(limit))
        }
        var likedItems: [CatalogItem] = []
        for entry in liked { likedItems.append(entry.item) }

        var results: [Recommendation] = []
        for candidate in picked {
            let because: [CatalogItem] = explanation(for: candidate.book, liked: likedItems)
            var facets: [Facet] = []
            if let top = because.first {
                facets = Array(sharedFacets(top, candidate.book).prefix(2))
            }
            results.append(Recommendation(book: candidate.book,
                                          score: candidate.score,
                                          because: because,
                                          sharedFacets: facets))
        }
        return results
    }

    /// Weighted log-sum-exp ("soft maximum") of the similarities to each liked item.
    private func pool(_ similarities: [Float], liked: [(item: CatalogItem, weight: Float)], totalWeight: Float) -> Float {
        let temperature: Float = max(poolingTemperature, Float(0.0001))
        let best: Float = similarities.max() ?? 0
        var sum: Float = 0
        for (i, value) in similarities.enumerated() {
            let share: Float = liked[i].weight / totalWeight
            sum += share * exp((value - best) / temperature)
        }
        return best + temperature * log(sum)
    }

    /// Maximal marginal relevance: each next pick balances its score against its
    /// similarity to books already picked (overall embeddings, for speed).
    private func pickDiverse(from pool: [(book: CatalogItem, score: Float)],
                             limit: Int) -> [(book: CatalogItem, score: Float)] {
        var remaining = pool
        var picked: [(book: CatalogItem, score: Float)] = []
        while picked.count < limit, !remaining.isEmpty {
            var bestIndex = 0
            var bestValue = -Float.infinity
            for (i, candidate) in remaining.enumerated() {
                var redundancy: Float = 0
                for (index, chosen) in picked.enumerated() {
                    let value: Float = candidate.book.embedding.cosineSimilarity(to: chosen.book.embedding)
                    if index == 0 || value > redundancy { redundancy = value }
                }
                let balanced: Float = (1 - diversity) * candidate.score - diversity * redundancy
                if balanced > bestValue {
                    bestValue = balanced
                    bestIndex = i
                }
            }
            picked.append(remaining.remove(at: bestIndex))
        }
        return picked
    }

    private func explanation(for book: CatalogItem, liked: [CatalogItem]) -> [CatalogItem] {
        var matches: [ScoredItem] = []
        for item in liked {
            let value: Float = similarity(item, book)
            if value > 0 {
                matches.append(ScoredItem(item: item, score: value))
            }
        }
        matches.sort(by: ScoredItem.isBetter)
        var result: [CatalogItem] = []
        for match in matches.prefix(explanationCount) {
            result.append(match.item)
        }
        return result
    }

    /// A liked item and how similar it is to a book, for explanations.
    private struct ScoredItem {
        let item: CatalogItem
        let score: Float

        /// Most similar first; ties broken by id so results are stable.
        static func isBetter(_ a: ScoredItem, _ b: ScoredItem) -> Bool {
            if a.score != b.score { return a.score > b.score }
            return a.item.id < b.item.id
        }
    }

    private static func table(_ weights: [Facet: Float]) -> [Float] {
        var table: [Float] = []
        for facet in Facet.allCases {
            let weight: Float = weights[facet] ?? 0
            table.append(weight > 0 ? weight : 0)
        }
        return table
    }
}
