import SwiftUI
import BookCore

/// Decides what to show: a spinner at launch, the sign-in screen, or the app.
/// Also connects the store to the server when someone signs in.
struct ContentView: View {
    @State private var auth = AuthManager()
    @State private var store = RecommendationStore()
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            switch auth.state {
            case .loading:
                ProgressView()
            case .signedOut:
                SignInView(auth: auth)
            case .guest, .signedIn:
                MainTabView(store: store, auth: auth)
            }
        }
        .task { await auth.restore() }
        .task { await store.loadCatalog() }
        .onChange(of: auth.state) { _, newState in
            Task { await handle(newState) }
        }
        .onChange(of: scenePhase) { _, phase in
            if phase == .active {
                Task { await store.refreshFromServer() }
            }
        }
    }

    private func handle(_ state: AuthManager.State) async {
        switch state {
        case .signedIn(let userID, _):
            await store.connect(SyncService(client: auth.client, userID: userID))
        case .signedOut:
            store.disconnect()
        case .loading, .guest:
            break
        }
    }
}

struct MainTabView: View {
    let store: RecommendationStore
    let auth: AuthManager

    var body: some View {
        if let error = store.loadError {
            ContentUnavailableView("Couldn't load the catalog",
                                   systemImage: "exclamationmark.triangle",
                                   description: Text(error))
        } else if store.catalog == nil {
            ProgressView("Loading catalog…")
        } else {
            TabView {
                FavoritesView(store: store)
                    .tabItem { Label("Favorites", systemImage: "heart") }
                RecommendationsView(store: store)
                    .tabItem { Label("For You", systemImage: "books.vertical") }
                ListsView(store: store)
                    .tabItem { Label("My Lists", systemImage: "bookmark") }
                AccountView(store: store, auth: auth)
                    .tabItem { Label("Account", systemImage: "person.crop.circle") }
            }
        }
    }
}
