import Foundation

// Embeddings are normalized so cosine similarity is a dot product.
public struct Embedding: Codable, Hashable, Sendable {
    public let values: [Float]

    public init(_ values: [Float]) {
        self.values = Embedding.normalized(values)
    }

    public var dimension: Int { values.count }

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
