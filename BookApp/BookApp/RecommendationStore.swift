import Foundation
import Observation
import BookCore

/// The app's single source of truth: loads the catalog, keeps the user's
/// favorites, ratings and lists, and keeps recommendations up to date.
///
/// Data is always saved on the device first, so the app stays fast and works
/// offline. When someone is signed in, every change is also sent to Supabase,
/// and the server copy is pulled in at launch and whenever the app comes back
/// to the foreground.
@MainActor
@Observable
final class RecommendationStore {
    enum SyncStatus: Equatable {
        case off            // guest: data stays on this device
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

    /// Loads Catalog.json (from the Python pipeline), or SampleCatalog.json if it isn't
    /// in the app yet. Decoding a big catalog takes a moment, so it happens off the main thread.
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

    // MARK: - Reading

    /// Everything the user has hearted, alphabetically.
    var favorites: [CatalogItem] { items(withIDs: profile.liked.keys) }
    var wantToReadBooks: [CatalogItem] { items(withIDs: wantToReadIDs) }
    var readBooks: [CatalogItem] { items(withIDs: readIDs) }

    var isSignedIn: Bool { sync != nil }

    func isLiked(_ item: CatalogItem) -> Bool { profile.liked[item.id] != nil }
    func isWantToRead(_ book: CatalogItem) -> Bool { wantToReadIDs.contains(book.id) }

    /// With an empty query, lists the most popular items (of the chosen type).
    func search(_ query: String, type: MediaType?) -> [CatalogItem] {
        guard let catalog else { return [] }
        let types = type.map { Set([$0]) } ?? Set(MediaType.allCases)
        if query.trimmingCharacters(in: .whitespaces).isEmpty {
            return catalog.popular(in: types, limit: 200)
        }
        return catalog.search(query, in: types, limit: 50)
    }

    // MARK: - Changing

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

    /// Moves a book to "Read" (and off "Want to read").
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

    /// Clears favorites, ratings and lists, on this device and (if signed in) the server.
    func startOver() {
        apply(UserData())
        push { try await $0.deleteAll() }
    }

    // MARK: - Sync lifecycle

    /// Call after sign-in or at launch with a saved session.
    /// Anything saved here as a guest is merged into the account.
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

    /// Pulls the latest from the server (changes made on other devices).
    func refreshFromServer() async {
        guard let sync else { return }
        // If a change failed to upload, merge instead of overwriting so it isn't lost.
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

    /// Call on sign-out or account deletion. Clears this device's copy so the
    /// next person to use the phone doesn't see it.
    func disconnect() {
        sync = nil
        syncStatus = .off
        apply(UserData())
    }

    // MARK: - Private

    /// Server wins when both sides rated the same item; everything else is combined.
    private static func merge(remote: UserData, local: UserData) -> UserData {
        var merged = remote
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

    /// Sends one change to the server in the background. Local data is already saved;
    /// a failure shows in the Account tab, and the next sync merges this device's
    /// data back in instead of overwriting it.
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

    /// Recomputes picks in the background (comparing every book with every favorite,
    /// facet by facet, takes a moment on big catalogs). Only the latest request wins.
    private func refresh() {
        guard let catalog else {
            recommendations = []
            return
        }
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
