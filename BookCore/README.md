# BookCore

Recommendation engine for the book app: content-based matching from a user's
favorite movies, shows, anime, games and books to book recommendations.
Pure Swift with no UI frameworks, so it builds and tests on Windows, macOS and Linux.

## Run the tests

```
swift build
swift test
```

In Xcode, Cmd+U runs the same tests.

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
     every facet both items have (`facetWeights`, `overallWeight`). A facet one item
     lacks is left out and the rest are re-weighted.
   - *Multi-interest pooling*: each book is compared with **every** liked item and the
     results are combined with a weighted soft maximum (`poolingTemperature`), so each
     of a user's tastes gets strong picks instead of one blurry average.
   - *Dislikes*: a penalty from the closest thumbs-down item (`dislikePenalty`).
   - *Variety*: maximal marginal relevance (`diversity`).
   - Each `Recommendation` has `because` (the liked items it matched best) and
     `sharedFacets` (where it matched them best), for "Because you liked *Arcane*:
     similar tone and themes".

## Default weights are learned

The defaults in `Recommender` come from the Amazon Reviews evaluation in `../pipeline`
(`evaluate.py`): a logistic regression trained on 2,341 reviewers learned how much each
similarity predicts that a person enjoys a book. Its weights were rescaled to raw
similarities and normalized to sum to 1.

| Setting | Learned default | Old hand-set value |
|---|---|---|
| `overallWeight` | 0.677 | 0.20 |
| characters | 0.107 | 0.10 |
| setting | 0.082 | 0.08 |
| tone | 0.055 | 0.20 |
| themes | 0.043 | 0.25 |
| story | 0.024 | 0.10 |
| audience | 0.013 | 0.07 |
| `poolingTemperature` | 0.1 (chosen on validation people) | 0.1 |
| `dislikePenalty` | 0.1 | 0.5 |

On held-out reviewers, this scoring gets **22.5% Hit@10**, against 16.8% for the old
hand-set weights. The overall embedding carries most of the signal.

The dislike penalty is not the trained model's: on Amazon, a low-rated film still shows
interest in its genre, so the trained dislike weights were near zero. The app keeps a small
penalty (0.1 scored best of the values tried) so a thumbs-down still pushes similar books away.

Pass your own values to `Recommender(facetWeights:overallWeight:...)` to experiment;
`Recommender.defaultFacetWeights`, `defaultOverallWeight` and `defaultDislikePenalty` hold
the learned ones.

## Using it in the Xcode app

The app in `../BookApp` already depends on this package. For a new project: File > Add
Package Dependencies > Add Local... and pick this folder, then `import BookCore` in the
app target.
