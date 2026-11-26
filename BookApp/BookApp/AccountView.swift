import SwiftUI
import BookCore

struct AccountView: View {
    let store: RecommendationStore
    let auth: AuthManager
    @State private var confirmingDelete = false
    @State private var confirmingStartOver = false
    @State private var working = false

    var body: some View {
        NavigationStack {
            Form {
                switch auth.state {
                case .signedIn(_, let email):
                    Section {
                        LabeledContent("Signed in with Apple", value: email ?? "Hidden email")
                        LabeledContent("Sync", value: syncText)
                        Button("Sync now") {
                            Task { await store.refreshFromServer() }
                        }
                    } footer: {
                        Text("Your favorites, ratings and lists are saved to your account and appear on any device where you sign in.")
                    }
                default:
                    Section {
                        AppleSignInButton(auth: auth)
                            .listRowInsets(EdgeInsets())
                    } header: {
                        Text("You're using the app without an account")
                    } footer: {
                        Text("Sign in to back up your favorites and lists and use them on other devices. Everything you've saved so far comes with you.")
                    }
                }

                Section {
                    Button("Start over", role: .destructive) {
                        confirmingStartOver = true
                    }
                } footer: {
                    Text("Clears your favorites, ratings and lists.")
                }

                if case .signedIn = auth.state {
                    Section {
                        Button("Sign out") {
                            Task { await auth.signOut() }
                        }
                        Button("Delete account", role: .destructive) {
                            confirmingDelete = true
                        }
                        .disabled(working)
                    }
                }

                if let error = auth.errorMessage {
                    Section {
                        Text(error).foregroundStyle(.red)
                    }
                }

                Section("Data sources") {
                    Text("Movie and TV data from TMDB, anime data from AniList, game data from IGDB, and book data from Open Library.")
                    Text("This product uses the TMDB API but is not endorsed or certified by TMDB.")
                }
                .font(.footnote)
                .foregroundStyle(.secondary)
            }
            .navigationTitle("Account")
            .confirmationDialog("Start over?", isPresented: $confirmingStartOver, titleVisibility: .visible) {
                Button("Clear everything", role: .destructive) {
                    withAnimation { store.startOver() }
                }
            } message: {
                Text(store.isSignedIn
                     ? "This removes your favorites, ratings and lists from all your devices."
                     : "This removes your favorites, ratings and lists from this device.")
            }
            .confirmationDialog("Delete your account?", isPresented: $confirmingDelete, titleVisibility: .visible) {
                Button("Delete account", role: .destructive) {
                    working = true
                    Task {
                        await auth.deleteAccount()
                        working = false
                    }
                }
            } message: {
                Text("Your account and everything saved with it will be permanently deleted. This can't be undone.")
            }
        }
    }

    private var syncText: String {
        switch store.syncStatus {
        case .off: "Off"
        case .syncing: "Syncing…"
        case .synced(let date): "Up to date · \(date.formatted(date: .omitted, time: .shortened))"
        case .failed: "Couldn't sync, will retry"
        }
    }
}
