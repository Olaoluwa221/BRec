# Catalog pipeline

Builds `Catalog.json`, the app's catalog of movies, TV shows, anime, animated shows,
games and books. Runs on Windows (or Mac/Linux) with Python.

```
1. fetch_sources.py   ->  data/raw/*.jsonl       download from TMDB, AniList, IGDB, Open Library
2. fetch_wikipedia.py ->  data/wikipedia.jsonl   each item's Wikipedia intro, plot and themes sections
3. extract_facets.py  ->  data/facets.jsonl      an LLM describes every item along 6 facets,
                                                 using ONLY that Wikipedia text
4. build_catalog.py   ->  output/Catalog.json    embed overall text + each facet, compress, check
                          output/report.md       counts + "nearest books" spot check
```

**Wikipedia step.** Each item is matched to its exact English Wikipedia article through
Wikidata, using the item's TMDB, AniList (or MyAnimeList), IGDB or Open Library ID. Items
Wikidata can't map are found by title: an exact-name guess ("Title (novel)"), then a search
(redirects count), then the bare title, also trying variants without a subtitle or a leading
"The". A title match only counts if the article's opening describes the right kind of work,
so a book called *November 9* never picks up the article about the date. Anime "season 1"
and adaptation pages usually have no plot, so the plot comes from the parent (manga)
article. Long-running TV shows often have no plot section on Wikipedia at all; their
opening paragraph is used. Lookups and facets are redone automatically when these rules or
an item's Wikipedia text change. The facet step then describes each work from that article's text
alone. The model is told not to use its own knowledge, so facets don't depend on whether
it happens to know a work. Items with no article use their source's own description.

**Facets.** Every item, books included, is described in the same medium-neutral terms:
tone, themes, setting, characters, story and audience. Each facet gets its own embedding,
so the app compares a game's tone with a novel's tone, its themes with the novel's
themes, and so on, instead of comparing two blended descriptions.

## 1. One-time setup (Windows)

1. Install Python 3.11 or newer from python.org (tick **Add python.exe to PATH**).
2. In a terminal, from this folder:
   ```
   py -m venv .venv
   .venv\Scripts\activate
   pip install torch --index-url https://download.pytorch.org/whl/cpu
   pip install -r requirements.txt
   ```
   (The first line installs the CPU-only PyTorch, which is much smaller than the default.)
3. Get the keys and put them in `.env` (copy `.env.example` to `.env`):
   - **TMDB_READ_TOKEN**: create a free account at themoviedb.org, then
     Settings > API > request a key; copy the **API Read Access Token**.
   - **TWITCH_CLIENT_ID / TWITCH_CLIENT_SECRET** (for IGDB): dev.twitch.tv/console >
     Register Your Application (any name, OAuth redirect `http://localhost`, category
     "Application Integration"), then copy the Client ID and create a Client Secret.
   - **OPENLIBRARY_CONTACT**: your email or website. Open Library and Wikipedia both ask API
     users to identify themselves.
   - **GROQ_API_KEY** (free, no card): console.groq.com > API Keys.
   - AniList needs nothing.

## 2. Try a small run first (about 5 minutes)

```
python fetch_sources.py --movies 50 --tv 20 --animated 10 --anime 50 --games 50 --books 100
python fetch_wikipedia.py
python extract_facets.py
python build_catalog.py
```
Open `output/report.md` and look at the spot check. Then delete the `data` folder
before the full run (the `.cache` folder can stay; it speeds everything up).

## 3. Full run

```
python fetch_sources.py
python fetch_wikipedia.py
python extract_facets.py
python build_catalog.py
```
Defaults: 1,500 movies, 600 TV shows, 250 animated shows, 1,200 anime, 1,200 games,
3,000 books (about 7,500 items after cleaning).

Rough first-run times: TMDB ~10 min, AniList ~2 min (it allows 30 requests a minute),
IGDB under a minute, **Open Library ~1 hour** (one request a second for book descriptions).
`fetch_wikipedia.py` takes roughly 1-2 hours for ~7,500 items (one Wikidata query per 100
items, then one or two Wikipedia requests per item). It prints how many items of each
kind got a plot section, only an intro, or no article.
Every response is cached, so if it stops you can just run it again. For a much faster
but weaker book set, add `--skip-book-descriptions`. To refresh only one source:
`--only anilist`.

### About the facet step (`extract_facets.py`)

By default it uses **Groq's free tier**. Free models there are limited per day, so the
script describes 5 items per request, waits ~35 seconds between requests (to stay under
the per-minute token limit with the longer Wikipedia text), and rotates through
`openai/gpt-oss-120b`, `qwen/qwen3.8-27b` and `openai/gpt-oss-20b` as each one uses up its
daily quota. When all three are used up it stops by itself and says so; **run the same
command the next day and it continues where it left off.** Expect roughly 700-800 items a
day, so about 10 days for the full ~7,500. A smaller `--context-chars` (default 1800) fits
more items into a day, at some cost in detail.

Facets written by older versions of the prompt are redone automatically (each line in
`data/facets.jsonl` records the prompt version). The most popular items go first, and you can build the catalog at any
point: items without facets are matched on their overall embedding.

Other options:
- `--provider ollama`: a free model on your own PC with no limits. Install Ollama
  (ollama.com), run `ollama pull qwen3:8b`, then use this flag. Fast with a decent NVIDIA
  GPU, very slow on CPU only. Pick a different model with `--models`.
- `--provider claude`: the Claude API (paid, a few dollars for everything, about an hour).
  Needs ANTHROPIC_API_KEY.

Try `--limit 50` first and read `data/facets.jsonl` to check the descriptions make sense.

If you see `json_validate_failed` warnings: Groq sometimes rejects a model's answer as
invalid JSON. The script keeps every complete description from the rejected answer and
retries the rest one item at a time, so most of these recover by themselves. Anything
still missing is retried the next time you run the command.
Using one model throughout gives the most consistent descriptions (`--models
openai/gpt-oss-120b`), at the cost of taking about three times as long on Groq.

`build_catalog.py` downloads the embedding model (BAAI/bge-small-en-v1.5, ~130 MB) the
first time, then embeds everything on the CPU in a few minutes.

## 4. Put it in the app

Copy `output/Catalog.json` into the app folder in Xcode (target membership: the app).
The app loads `Catalog.json` if it's there and falls back to `SampleCatalog.json`, which
you can then delete. Anyone who rated sample items should use Account > Start over,
since the item ids changed.

Vectors are stored compressed (one byte per number), so the file is roughly 10-15 MB
with the defaults. For a smaller one, use `--dims 256` and/or `--facet-dims 64`.

## Options

| Script | Option | What it does |
|---|---|---|
| fetch | `--movies --tv --animated --anime --games --books N` | how many of each |
| fetch | `--only tmdb,anilist,igdb,openlibrary` | fetch just these sources |
| fetch | `--skip-book-descriptions` | skip the slow per-book requests |
| wikipedia | `--no-search` | Wikidata ID matches only, no title search |
| wikipedia | `--limit N` | only the N most popular items |
| facets | `--provider groq/ollama/claude` | which LLM service (default groq, free) |
| facets | `--context-chars N` | Wikipedia text per item (default 1800) |
| facets | `--wikipedia-only` | skip items that have no Wikipedia text |
| facets | `--models a,b,c` | model ids, tried in order |
| facets | `--limit N` | only the N most popular items (for a trial) |
| facets | `--batch-size N` | items per request (default 5; 1 for Ollama) |
| facets | `--interval S` / `--workers N` | pacing between requests / parallel requests |
| facets | `--fake` | no API calls, for a dry run |
| build | `--model NAME` | any sentence-transformers model; `fake` for a dry run |
| build | `--dims N` | shrink overall vectors with PCA |
| build | `--facet-dims N` | numbers per facet vector (default 96) |
| build | `--no-pack` | write plain number lists instead of compressed vectors |
| build | `--no-center` | don't mean-center vectors (centering usually helps) |

## Tests

```
python -m pytest
```
They run offline with fake API responses and a fake model.

## Notes

- Item ids keep the source's id (`tmdb-movie-603`, `anilist-21`, `igdb-1942`,
  `ol-OL27448W`), and `data/raw/*.jsonl` also keeps IMDb and MyAnimeList ids, which
  the v3 account imports will need.
- Licences: TMDB requires the credit line that's in the app's Account tab. The free
  TMDB, AniList and IGDB APIs are meant for non-commercial use; read their terms
  before charging for the app or adding ads.
