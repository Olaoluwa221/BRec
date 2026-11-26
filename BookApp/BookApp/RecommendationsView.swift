import SwiftUI
import BookCore

/// Book picks based on the user's favorites, with quick feedback buttons.
struct RecommendationsView: View {
    let store: RecommendationStore

    var body: some View {
        NavigationStack {
            Group {
                if store.recommendations.isEmpty {
                    ContentUnavailableView(
                        "No picks yet",
                        systemImage: "books.vertical",
                        description: Text(store.profile.isEmpty
                            ? "Heart a few movies, shows, anime, games or books in Favorites."
                            : "You've rated or saved every book in the catalog.")
                    )
                } else {
                    List(store.recommendations) { recommendation in
                        RecommendationRow(recommendation: recommendation, store: store)
                    }
                }
            }
            .navigationTitle("For You")
        }
    }
}

struct RecommendationRow: View {
    let recommendation: Recommendation
    let store: RecommendationStore

    private var book: CatalogItem { recommendation.book }

    /// "2015 · Fantasy · Heist"
    private var details: String {
        var parts = book.genres
        if let year = book.year { parts.insert(String(year), at: 0) }
        return parts.joined(separator: " · ")
    }

    /// "Because you liked Arcane and Hollow Knight: similar tone and themes"
    private var reason: String? {
        guard !recommendation.because.isEmpty else { return nil }
        let titles = recommendation.because.map(\.title)
        var text = "Because you liked " + ListFormatter.localizedString(byJoining: titles)
        let facets = recommendation.sharedFacets.map(\.displayName)
        if !facets.isEmpty {
            text += ": similar " + ListFormatter.localizedString(byJoining: facets)
        }
        return text
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(book.title)
                .font(.headline)
            if !book.creators.isEmpty {
                Text("by " + ListFormatter.localizedString(byJoining: book.creators))
                    .font(.subheadline)
            }
            Text(details)
                .font(.caption)
                .foregroundStyle(.secondary)
            if let themes = book.facetText[.themes] {
                Text(themes.prefix(1).uppercased() + themes.dropFirst())
                    .font(.subheadline)
                    .lineLimit(2)
            }
            if let reason {
                Text(reason)
                    .font(.subheadline)
                    .foregroundStyle(.secondary)
            }
            HStack {
                Button {
                    withAnimation { store.like(book) }
                } label: {
                    Image(systemName: "hand.thumbsup")
                }
                .accessibilityLabel("Like")

                Button {
                    withAnimation { store.dislike(book) }
                } label: {
                    Image(systemName: "hand.thumbsdown")
                }
                .accessibilityLabel("Not for me")

                Button {
                    withAnimation { store.toggleWantToRead(book) }
                } label: {
                    Image(systemName: store.isWantToRead(book) ? "bookmark.fill" : "bookmark")
                }
                .accessibilityLabel("Want to read")

                Button("Already read") {
                    withAnimation { store.markRead(book) }
                }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
        }
        .padding(.vertical, 4)
    }
}
