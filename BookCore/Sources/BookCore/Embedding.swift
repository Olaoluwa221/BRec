import Foundation

/// A text embedding: a list of numbers describing what an item is "about".
///
/// Values are normalized to length 1 when created, so cosine similarity
/// is just a dot product.
///
/// In JSON it can be either a plain array of numbers, or (to keep big catalogs
/// small) a base64 string of signed bytes, each byte being the value × 127.
/// Encoding always writes the plain array.
public struct Embedding: Codable, Hashable, Sendable {
    public let values: [Float]

    public init(_ values: [Float]) {
        self.values = Embedding.normalized(values)
    }

    public var dimension: Int { values.count }

    /// Cosine similarity in the range -1...1 (1 = same direction, 0 = unrelated).
    /// Both embeddings must have the same dimension; `Catalog` checks this when loading.
    public func cosineSimilarity(to other: Embedding) -> Float {
        precondition(dimension == other.dimension,
                     "Embedding dimension mismatch: \(dimension) vs \(other.dimension)")
        return values.withUnsafeBufferPointer { a in
            other.values.withUnsafeBufferPointer { b in
                var sum: Float = 0
                for i in 0..<a.count {
                    sum += a[i] * b[i]
                }
                return sum
            }
        }
    }

    var isZero: Bool { values.allSatisfy { $0 == 0 } }

    static func normalized(_ v: [Float]) -> [Float] {
        var sumOfSquares: Float = 0
        for x in v { sumOfSquares += x * x }
        let norm: Float = sumOfSquares.squareRoot()
        guard norm > 0 else { return v }
        return v.map { $0 / norm }
    }

    public init(from decoder: any Decoder) throws {
        let container = try decoder.singleValueContainer()
        if let packed = try? container.decode(String.self) {
            guard let data = Data(base64Encoded: packed) else {
                throw DecodingError.dataCorruptedError(in: container,
                                                       debugDescription: "Embedding string is not valid base64")
            }
            var values: [Float] = []
            values.reserveCapacity(data.count)
            for byte in data {
                values.append(Float(Int8(bitPattern: byte)) / Float(127))
            }
            self.init(values)
        } else {
            self.init(try container.decode([Float].self))
        }
    }

    public func encode(to encoder: any Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(values)
    }
}
