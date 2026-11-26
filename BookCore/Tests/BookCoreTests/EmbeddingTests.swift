import Foundation
import Testing
@testable import BookCore

struct EmbeddingTests {
    @Test func isNormalizedToLengthOne() {
        let e = Embedding([3, 4])
        let length = e.values.reduce(Float(0)) { $0 + $1 * $1 }.squareRoot()
        #expect(approxEqual(length, 1))
        #expect(approxEqual(e.values[0], 0.6))
        #expect(approxEqual(e.values[1], 0.8))
    }

    @Test func identicalVectorsHaveSimilarityOne() {
        let e = Embedding([1, 2, 3])
        #expect(approxEqual(e.cosineSimilarity(to: Embedding([2, 4, 6])), 1))
    }

    @Test func unrelatedVectorsHaveSimilarityZero() {
        #expect(approxEqual(Embedding([1, 0]).cosineSimilarity(to: Embedding([0, 1])), 0))
    }

    @Test func zeroVectorStaysZero() {
        let e = Embedding([0, 0, 0])
        #expect(e.isZero)
        #expect(e.cosineSimilarity(to: Embedding([1, 0, 0])) == 0)
    }

    @Test func encodesAsPlainArray() throws {
        let data = try JSONEncoder().encode(Embedding([1, 0]))
        #expect(try JSONDecoder().decode([Float].self, from: data) == [1, 0])
        let decoded = try JSONDecoder().decode(Embedding.self, from: Data("[0,5]".utf8))
        #expect(decoded.values == [0, 1])
    }

    @Test func decodesPackedBase64Bytes() throws {
        // Bytes 127, 0 -> values 1, 0.   Bytes 129 (-127), 0 -> values -1, 0.
        let up = try JSONDecoder().decode(Embedding.self, from: Data("\"fwA=\"".utf8))
        #expect(up.values == [1, 0])
        let down = try JSONDecoder().decode(Embedding.self, from: Data("\"gQA=\"".utf8))
        #expect(down.values == [-1, 0])
        #expect(throws: (any Error).self) {
            try JSONDecoder().decode(Embedding.self, from: Data("\"not base64!\"".utf8))
        }
    }
}
