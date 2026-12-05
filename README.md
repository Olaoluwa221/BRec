# Films to Books

An iPhone app that recommends books from the movies, TV shows, anime, games and books you love,
and the research evaluation behind it: can the meaning of a person's favorite films predict which
books they'll enjoy?

Recommendations are **content-based**: an LLM describes every title along six facets (tone,
themes, setting, characters, story, audience) from its Wikipedia plot, each facet is embedded,
and books are matched to your favorites facet by facet. Each pick comes with a reason
("Because you liked *Dune*: similar setting and themes"), and it works for titles no one has
rated yet.

## What's in this repo

| Folder | What it is | Runs on |
|---|---|---|
| `BookApp/` | The SwiftUI iPhone app (`BookApp.xcodeproj`), with `Catalog.json` and `SampleCatalog.json` | Mac (Xcode) |
| `BookCore/` | The recommendation engine, a Swift package with unit tests. See [BookCore/README.md](BookCore/README.md). | Mac, Windows, Linux |
| `pipeline/` | Python: builds the app's catalog, and runs the Amazon Reviews evaluation. See [pipeline/README.md](pipeline/README.md). | Windows, Mac, Linux |
| `Supabase/schema.sql` | Database tables and rules for account sync | Supabase dashboard |
| `SIGN-IN-SETUP.md` | Setting up Sign in with Apple + Supabase | |

## Run the app

1. Open `BookApp/BookApp.xcodeproj` in Xcode (iOS 17 or later).
2. Pick an **iPhone simulator** as the run destination (the app is iOS-only), then press Cmd+R.
3. Tap **Continue without an account** to use the app with no setup. Accounts and sync need
   Sign in with Apple and Supabase: follow `SIGN-IN-SETUP.md`.

The app's tabs: **Favorites** (search and heart what you love), **For You** (recommended books
with reasons; like, skip, save or mark as read), **My Lists** (Want to Read and Read) and
**Account** (sync, sign out, delete account).

Run the engine's tests with Cmd+U in Xcode, or `swift test` in the `BookCore` folder.

## Research evaluation

**Question:** using the concepts in the plots of a person's favorite films, can we accurately
predict books they'll enjoy?

We tested this offline on **Amazon Reviews 2023** (McAuley Lab, UC San Diego): 3,902 people who
rated both films and books, the 1,000 most-rated films and 1,000 most-rated books, 81,216 ratings.
People were split 60/20/20 into train, validation and test groups. Each test person's films go in,
all 999 books are ranked, and we check whether the books they rated 4-5 stars reach the top 10.

| Model (781 test people) | Hit@10 | NDCG@10 |
|---|---|---|
| Random picks | 5.4% | |
| Most popular books (sanity check) | 21.5% | 0.054 |
| Collaborative filtering (**baseline**) | 21.5% | 0.052 |
| Hand-set facet weights (the app's old scoring) | 16.8% | 0.041 |
| Learned weights (**main approach**) | 22.3% | 0.060 |
| Learned weights + collaborative filtering | **27.3%** | **0.071** |

- Matching by meaning **does as well as** the behavior-based baseline (not a significant
  difference), and combining the two is best (p = 0.007 against the main approach).
- **Learning the weights** (logistic regression) clearly beats setting them by hand.
- With only **10% of the training people**, the main approach still gets 21.9% while the baseline
  drops to 9.6%.
- The **overall description** carries most of the signal: the plot facets alone get 15.1%, the
  overall description alone 22.2%.
- A **soft maximum** over a person's favorites (22.3%) beats averaging them (18.1%).

The app now uses the learned weights. How to reproduce every number is in
[pipeline/README.md](pipeline/README.md#5-amazon-reviews-evaluation). The data and results are
not in git (`pipeline/data/` is ignored); running the steps recreates them.

## Data and licences

- Amazon Reviews 2023: Hou et al., *Bridging Language and Items for Retrieval and
  Recommendation*, arXiv:2403.03952 (2024).
- Catalog sources: TMDB, AniList, IGDB, Open Library and Wikipedia. TMDB requires the credit line
  shown in the app's Account tab; the free TMDB, AniList and IGDB APIs are meant for
  non-commercial use.
- Keys go in `pipeline/.env`, which git ignores. Never put the Supabase secret (service_role) key
  in the app.
