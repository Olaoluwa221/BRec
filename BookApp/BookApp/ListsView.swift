import SwiftUI
import BookCore

/// The user's saved books. Swipe left to remove one.
struct ListsView: View {
    let store: RecommendationStore

    var body: some View {
        NavigationStack {
            List {
                Section("Want to read") {
                    if store.wantToReadBooks.isEmpty {
                        Text("Tap the bookmark on a pick in For You to save it here.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(store.wantToReadBooks) { book in
                        BookRow(book: book)
                            .swipeActions(edge: .leading) {
                                Button("Read", systemImage: "checkmark") {
                                    withAnimation { store.markRead(book) }
                                }
                                .tint(.green)
                            }
                            .swipeActions(edge: .trailing) {
                                Button("Remove", systemImage: "trash", role: .destructive) {
                                    withAnimation { store.toggleWantToRead(book) }
                                }
                            }
                    }
                }
                Section("Read") {
                    if store.readBooks.isEmpty {
                        Text("Books you mark as read show up here.")
                            .foregroundStyle(.secondary)
                    }
                    ForEach(store.readBooks) { book in
                        BookRow(book: book)
                            .swipeActions(edge: .trailing) {
                                Button("Remove", systemImage: "trash", role: .destructive) {
                                    withAnimation { store.unmarkRead(book) }
                                }
                            }
                    }
                }
            }
            .navigationTitle("My Lists")
            .refreshable { await store.refreshFromServer() }
        }
    }
}

private struct BookRow: View {
    let book: CatalogItem

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(book.title)
            Text(book.subtitle)
                .font(.caption)
                .foregroundStyle(.secondary)
        }
    }
}
