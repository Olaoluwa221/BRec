import SwiftUI
import BookCore

/// Search the catalog and heart the things you love.
struct FavoritesView: View {
    let store: RecommendationStore
    @State private var query = ""
    @State private var filter: MediaType? = nil

    var body: some View {
        NavigationStack {
            List {
                if query.isEmpty && filter == nil && !store.favorites.isEmpty {
                    Section("Your favorites") {
                        ForEach(store.favorites) { item in
                            ItemRow(item: item, store: store)
                        }
                    }
                }
                Section(query.isEmpty ? "Popular" : "Results") {
                    ForEach(store.search(query, type: filter)) { item in
                        ItemRow(item: item, store: store)
                    }
                }
            }
            .navigationTitle("Favorites")
            .searchable(text: $query, prompt: "Movies, shows, anime, games, books")
            .toolbar {
                ToolbarItem(placement: .topBarTrailing) {
                    Menu {
                        Picker("Type", selection: $filter) {
                            Text("Everything").tag(MediaType?.none)
                            ForEach(MediaType.allCases, id: \.self) { type in
                                Label(type.displayName, systemImage: type.systemImage)
                                    .tag(MediaType?.some(type))
                            }
                        }
                    } label: {
                        Label("Filter", systemImage: filter == nil
                              ? "line.3.horizontal.decrease.circle"
                              : "line.3.horizontal.decrease.circle.fill")
                    }
                }
            }
        }
    }
}

struct ItemRow: View {
    let item: CatalogItem
    let store: RecommendationStore

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: item.mediaType.systemImage)
                .foregroundStyle(.secondary)
                .frame(width: 28)
            VStack(alignment: .leading, spacing: 2) {
                Text(item.title)
                Text(item.subtitle)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer()
            Button {
                withAnimation { store.toggleLike(item) }
            } label: {
                Image(systemName: store.isLiked(item) ? "heart.fill" : "heart")
                    .foregroundStyle(.pink)
                    .font(.title3)
            }
            .buttonStyle(.borderless)
            .accessibilityLabel(store.isLiked(item) ? "Remove from favorites" : "Add to favorites")
        }
    }
}

#Preview {
    FavoritesView(store: RecommendationStore())
}
