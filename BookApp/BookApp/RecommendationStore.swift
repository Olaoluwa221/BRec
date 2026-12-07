import Foundation
import Observation
import BookCore

@MainActor
@Observable
final class RecommendationStore {
    enum SyncStatus: Equatable {
        case off
        case syncing
        case synced(Date)
        case failed(String)
    }

    private(set) var catalog: Catalog?
    private(set) var loadError: String?
    private(set) var profile = TasteProfile()
    private(set) var readIDs: Set<String> = []
    private(set) var wantToReadIDs: Set<String> = []
    private(set) var recommendations: [Recommendation] = []
    private(set) var syncStatus: SyncStatus = .off

    private var sync: SyncService?
    @ObservationIgnored private var refreshTask: Task<Void, Never>?
    private let recommender = Recommender()
    private let defaults = UserDefaults.standard

    private enum Key {
        static let profile = "tasteProfile"
        static let read = "readBookIDs"
        static let wantToRead = "wantToReadBookIDs"
    }

    init() {
        if let data = defaults.data(forKey: Key.profile),
           let saved = try? JSONDecoder().decode(TasteProfile.self, from: data) {
            profile = saved
        }
        readIDs = Set(defaults.stringArray(forKey: Key.read) ?? [])
        wantToReadIDs = Set(defaults.stringArray(forKey: Key.wantToRead) ?? [])
    }

    func loadCatalog() async {
        guard catalog == nil else { return }
        guard let url = Bundle.main.url(forResource: "Catalog", withExtension: "json")
                ?? Bundle.main.url(forResource: "SampleCatalog", withExtension: "json") else {
            loadError = "Add Catalog.json (or SampleCatalog.json) to the app target."
            return
        }
        do {
            catalog = try await Task.detached(priority: .userInitiated) {
                try Catalog(jsonData: Data(contentsOf: url))
            }.value
            refresh()
        } catch {
            loadError = "\(url.lastPathComponent): \(error)"
        }
    }

    var favorites: [CatalogItem] { items(withIDs: profile.liked.keys) }
    var wantToReadBooks: [CatalogItem] { items(withIDs: wantToReadIDs) }
    var readBooks: [CatalogItem] { items(withIDs: readIDs) }

    var isSignedIn: Bool { sync != nil }

    func isLiked(_ item: CatalogItem) -> Bool { profile.liked[item.id] != nil }
    func isWantToRead(_ book: CatalogItem) -> Bool { wantToReadIDs.contains(book.id) }

    func search(_ query: String, type: MediaType?) -> [CatalogItem] {
        guard let catalog else { return [] }
        let types = type.map { Set([$0]) } ?? Set(MediaType.allCases)
        if query.trimmingCharacters(in: .whitespaces).isEmpty {
            return catalog.popular(in: types, limit: 200)
        }
        return catalog.search(query, in: types, limit: 50)
    }

    func toggleLike(_ item: CatalogItem) {
        let id = item.id
        if isLiked(item) {
            profile.forget(id)
            push { try await $0.removeRating(itemID: id) }
        } else {
            profile.like(id)
            push { try await $0.setRating(itemID: id, liked: true) }
        }
        changed()
    }

    func like(_ item: CatalogItem) {
        let id = item.id
        profile.like(id)
        push { try await $0.setRating(itemID: id, liked: true) }
        changed()
    }

    func dislike(_ item: CatalogItem) {
        let id = item.id
        profile.dislike(id)
        push { try await $0.setRating(itemID: id, liked: false) }
        changed()
    }

    func toggleWantToRead(_ book: CatalogItem) {
        let id = book.id
        let adding = !wantToReadIDs.contains(id)
        if adding { wantToReadIDs.insert(id) } else { wantToReadIDs.remove(id) }
        push { try await $0.setList(.wantToRead, itemID: id, contains: adding) }
        changed()
    }

    func markRead(_ book: CatalogItem) {
        let id = book.id
        readIDs.insert(id)
        let wasSaved = wantToReadIDs.remove(id) != nil
        push { sync in
            try await sync.setList(.read, itemID: id, contains: true)
            if wasSaved { try await sync.setList(.wantToRead, itemID: id, contains: false) }
        }
        changed()
    }

    func unmarkRead(_ book: CatalogItem) {
        let id = book.id
        readIDs.remove(id)
        push { try await $0.setList(.read, itemID: id, contains: false) }
        changed()
    }

    func startOver() {
        apply(UserData())
        push { try await $0.deleteAll() }
    }

    func connect(_ service: SyncService) async {
        sync = service
        syncStatus = .syncing
        do {
            let remote = try await service.fetch()
            let local = UserData(profile: profile, read: readIDs, wantToRead: wantToReadIDs)
            let merged = Self.merge(remote: remote, local: local)
            if merged != remote {
                try await service.upload(merged)
            }
            apply(merged)
            syncStatus = .synced(.now)
        } catch {
            syncStatus = .failed(error.localizedDescription)
        }
    }

    func refreshFromServer() async {
        guard let sync else { return }
        if case .failed = syncStatus {
            await connect(sync)
            return
        }
        syncStatus = .syncing
        do {
            apply(try await sync.fetch())
            syncStatus = .synced(.now)
        } catch {
            syncStatus = .failed(error.localizedDescription)
        }
    }

    func disconnect() {
        sync = nil
        syncStatus = .off
        apply(UserData())
    }

    private static func merge(remote: UserData, local: UserData) -> UserData {
        var merged = remote
        // Server ratings win conflicts; missing local changes fill in the rest.
        let remoteRated = remote.profile.ratedIDs
        for (id, weight) in local.profile.liked where !remoteRated.contains(id) {
            merged.profile.like(id, weight: weight)
        }
        for id in local.profile.disliked where !remoteRated.contains(id) {
            merged.profile.dislike(id)
        }
        merged.read.formUnion(local.read)
        merged.wantToRead.formUnion(local.wantToRead.subtracting(merged.read))
        return merged
    }

    private func apply(_ data: UserData) {
        profile = data.profile
        readIDs = data.read
        wantToReadIDs = data.wantToRead
        changed()
    }

    private func push(_ operation: @escaping @Sendable (SyncService) async throws -> Void) {
        guard let sync else { return }
        Task {
            do {
                try await operation(sync)
                syncStatus = .synced(.now)
            } catch {
                syncStatus = .failed(error.localizedDescription)
            }
        }
    }

    private func changed() {
        if let data = try? JSONEncoder().encode(profile) {
            defaults.set(data, forKey: Key.profile)
        }
        defaults.set(Array(readIDs), forKey: Key.read)
        defaults.set(Array(wantToReadIDs), forKey: Key.wantToRead)
        refresh()
    }

    private func refresh() {
        guard let catalog else {
            recommendations = []
            return
        }
        // Cancel older work so rapid changes only publish the latest result.
        let profile = profile
        let excluded = readIDs.union(wantToReadIDs)
        let recommender = recommender
        refreshTask?.cancel()
        refreshTask = Task {
            let picks = await Task.detached(priority: .userInitiated) {
                recommender.recommend(for: profile, from: catalog, excluding: excluded, limit: 10)
            }.value
            guard !Task.isCancelled else { return }
            recommendations = picks
        }
    }

    private func items<S: Sequence<String>>(withIDs ids: S) -> [CatalogItem] {
        guard let catalog else { return [] }
        return ids.compactMap { catalog.item(id: $0) }.sorted { $0.title < $1.title }
    }
}
