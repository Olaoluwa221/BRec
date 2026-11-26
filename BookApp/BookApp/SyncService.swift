import Foundation
import Supabase
import BookCore

/// Everything about a user that follows them between devices.
nonisolated struct UserData: Sendable, Equatable {
    var profile = TasteProfile()
    var read: Set<String> = []
    var wantToRead: Set<String> = []
}

nonisolated enum UserList: String, Codable, Sendable {
    case read
    case wantToRead = "want_to_read"
}

/// Reads and writes one signed-in user's data in Supabase.
/// Table layout lives in Supabase/schema.sql.
nonisolated struct SyncService: Sendable {
    let client: SupabaseClient
    let userID: UUID

    nonisolated private struct RatingRow: Codable, Sendable {
        let userID: UUID
        let itemID: String
        let rating: String   // "like" or "dislike"
        let weight: Float

        enum CodingKeys: String, CodingKey {
            case userID = "user_id"
            case itemID = "item_id"
            case rating, weight
        }
    }

    nonisolated private struct ListRow: Codable, Sendable {
        let userID: UUID
        let list: UserList
        let itemID: String

        enum CodingKeys: String, CodingKey {
            case userID = "user_id"
            case list
            case itemID = "item_id"
        }
    }

    private var userFilter: String { userID.uuidString }

    // MARK: - Read

    func fetch() async throws -> UserData {
        let ratings: [RatingRow] = try await client.from("ratings")
            .select("user_id,item_id,rating,weight")
            .eq("user_id", value: userFilter)
            .execute()
            .value
        let lists: [ListRow] = try await client.from("list_items")
            .select("user_id,list,item_id")
            .eq("user_id", value: userFilter)
            .execute()
            .value

        var data = UserData()
        for row in ratings {
            if row.rating == "dislike" {
                data.profile.dislike(row.itemID)
            } else {
                data.profile.like(row.itemID, weight: row.weight)
            }
        }
        for row in lists {
            switch row.list {
            case .read: data.read.insert(row.itemID)
            case .wantToRead: data.wantToRead.insert(row.itemID)
            }
        }
        return data
    }

    // MARK: - Write one change

    func setRating(itemID: String, liked: Bool, weight: Float = 1) async throws {
        let row = RatingRow(userID: userID, itemID: itemID, rating: liked ? "like" : "dislike", weight: weight)
        try await client.from("ratings").upsert(row).execute()
    }

    func removeRating(itemID: String) async throws {
        try await client.from("ratings")
            .delete()
            .eq("user_id", value: userFilter)
            .eq("item_id", value: itemID)
            .execute()
    }

    func setList(_ list: UserList, itemID: String, contains: Bool) async throws {
        if contains {
            try await client.from("list_items")
                .upsert(ListRow(userID: userID, list: list, itemID: itemID))
                .execute()
        } else {
            try await client.from("list_items")
                .delete()
                .eq("user_id", value: userFilter)
                .eq("list", value: list.rawValue)
                .eq("item_id", value: itemID)
                .execute()
        }
    }

    // MARK: - Bulk

    /// Writes everything in `data` to the server (used when a guest signs in).
    func upload(_ data: UserData) async throws {
        var ratings: [RatingRow] = data.profile.liked.map {
            RatingRow(userID: userID, itemID: $0.key, rating: "like", weight: $0.value)
        }
        ratings += data.profile.disliked.map {
            RatingRow(userID: userID, itemID: $0, rating: "dislike", weight: 1)
        }
        let lists = data.read.map { ListRow(userID: userID, list: .read, itemID: $0) }
            + data.wantToRead.map { ListRow(userID: userID, list: .wantToRead, itemID: $0) }

        if !ratings.isEmpty {
            try await client.from("ratings").upsert(ratings).execute()
        }
        if !lists.isEmpty {
            try await client.from("list_items").upsert(lists).execute()
        }
    }

    /// Removes all of this user's ratings and lists ("Start over").
    func deleteAll() async throws {
        try await client.from("ratings").delete().eq("user_id", value: userFilter).execute()
        try await client.from("list_items").delete().eq("user_id", value: userFilter).execute()
    }
}
