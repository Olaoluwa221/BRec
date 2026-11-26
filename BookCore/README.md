# BookCore

Recommendation engine for the book app: content-based matching from a user's
favorite movies, shows, anime, games and books to book recommendations.
Pure Swift with no UI frameworks, so it builds and tests on Windows, macOS and Linux.

## Run the tests

```
swift build
swift test
```

## How it works

1. **Catalog** (`Catalog`, `CatalogItem`): every item has an overall embedding and,
   for catalogs built with facet extraction, one embedding per **facet**
   (`Facet`: tone, themes, setting, characters, story, audience). The pipeline
   describes every item, books included, along the same facets in medium-neutral
   words, so a game and a novel can be compared tone-to-tone and themes-to-themes.

   JSON format (written by the pipeline):

   ```json
   [{"id": "ol-OL27448W", "title": "The Lord of the Rings", "mediaType": "book",
     "genres": ["Fantasy"], "year": 1954, "creators": ["J.R.R. Tolkien"],
     "image": "https://covers.openlibrary.org/b/id/1-M.jpg",
     "embedding": "base64…",
     "facets": {"tone": "base64…", "themes": "base64…"},
     "facetText": {"themes": "fellowship, corrupting power, sacrifice"}}]
   ```

   `mediaType` is one of `movie`, `tvShow`, `anime`, `animatedShow`, `videoGame`, `book`.
   Embeddings may be plain number arrays or base64 strings of signed bytes (value × 127).
   `genres`, `year`, `creators`, `image`, `facets` and `facetText` are optional.
   Items are ordered most popular first; `Catalog.popular(in:limit:)` uses that order.

2. **Taste** (`TasteProfile`): ids of items the user liked (with a weight) or disliked.
   Codable, so the app can save it.

3. **Recommend** (`Recommender`):
   - *Item similarity*: weighted average of overall similarity and the similarity of
     every facet both items have (`facetWeights`, `overallWeight`).
   - *Multi-interest pooling*: each book is compared with **every** liked item and the
     results are combined with a weighted soft maximum (`poolingTemperature`), so each
     of a user's tastes gets strong picks instead of one blurry average.
   - *Dislikes*: a penalty from the closest thumbs-down item (`dislikePenalty`).
   - *Variety*: maximal marginal relevance (`diversity`).
   - Each `Recommendation` has `because` (the liked items it matched best) and
     `sharedFacets` (where it matched them best), for "Because you liked *Arcane*:
     similar tone and themes".

## Using it in the Xcode app

In Xcode: File > Add Package Dependencies > Add Local... and pick this folder,
then `import BookCore` in the app target.
