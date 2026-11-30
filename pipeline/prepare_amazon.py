from __future__ import annotations

import argparse
import csv
import gzip
import json
import re
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from catalog_pipeline.build import MIN_TEXT_CHARS, save_raw  # noqa: E402  (same rules as the pipeline)
from catalog_pipeline.model import RawItem  # noqa: E402
from catalog_pipeline.text import clean_text, embedding_text  # noqa: E402

LIKED = 4.0  # a rating of 4 or 5 stars counts as "enjoyed"

# ---------- cleaning rules ----------

# Formats and edition words in movie listing titles: "Inception [Blu-ray]", "Alien (Director's Cut) (DVD)".
MOVIE_NOISE = re.compile(
    r"\s*[\[(][^\])]*\b(blu-?ray|dvd|vhs|4k|uhd|ultra hd|hd dvd|digital|widescreen|full ?screen|"
    r"edition|cut|version|unrated|rated|region|import|steelbook|remaster(ed)?|restored|subtitled|dubbed|"
    r"anniversary|collector'?s|special|deluxe|limited|ws|fs|nr|pal|ntsc|copy|bonus|includes?)\b[^\])]*[\])]",
    re.IGNORECASE)
MOVIE_TRAILING = re.compile(
    r"\s*[-:,/]?\s*(\b(blu-?ray|dvd|vhs|4k ultra hd|digital hd|widescreen|special edition|"
    r"collector'?s edition|director'?s cut)\b[\s+/&-]*)+$", re.IGNORECASE)

# Listings that are not a single narrative film.
NOT_A_FILM = re.compile(
    r"\b(season|seasons|series|episodes?|complete collection|box ?set|boxed set|trilogy|quadrilogy|"
    r"collection|double feature|triple feature|\d+[- ]film|\d+[- ]movie|movie pack|pack\b|vol\.?|volume|"
    r"workout|fitness|yoga|pilates|exercise|tai chi|zumba|aerobics|dance lesson|how to|instructional|"
    r"lecture|course|concert|live at|live in|music video|karaoke|sermon|bible study|documentary|"
    r"behind the scenes|making of|soundtrack|anthology|two-movie|\d-movie|movie collection)\b", re.IGNORECASE)
# Category words that mean "not a narrative film". TV and anime are out of scope for a
# movies-to-books question; "tv" is matched as a whole category only ("Movies & TV" is every listing).
NOT_A_FILM_CATEGORY_WORDS = (
    "fitness", "exercise", "yoga", "documentar", "special interest", "music video", "concert",
    "performing arts", "educational", "instructional", "faith", "religio", "sports", "anime",
    "television", "tv series", "tv shows",
)
NOT_A_FILM_CATEGORY_EXACT = ("tv",)

# Edition words in book listing titles: "Dune (Deluxe Edition)", "The Road: A Novel", "Shatter Me (Book 1)".
BOOK_NOISE = re.compile(
    r"\s*[\[(][^\])]*\b(edition|paperback|hardcover|mass market|large print|kindle|audio|unabridged|"
    r"abridged|book\s*\d+|vol\.?\s*\d+|volume\s*\d+|series|novel|reissue|movie tie-?in|tie-?in|"
    r"anniversary|illustrated|annotated|classics?|penguin|vintage|signet|bantam|reprint)\b[^\])]*[\])]",
    re.IGNORECASE)
BOOK_SUBTITLE_NOISE = re.compile(r"\s*[:\-–—]\s*a novel\b.*$|\s*[:\-–—]\s*a thriller\b.*$",
                                 re.IGNORECASE)
FICTION_CATEGORIES = (
    "literature & fiction", "science fiction & fantasy", "mystery, thriller & suspense", "romance",
    "teen & young adult", "fiction", "fantasy", "science fiction", "thrillers", "horror", "mystery",
    "classics", "historical fiction", "graphic novels", "comics & graphic novels", "action & adventure",
    "children's books",
)
NONFICTION_CATEGORIES = (
    "cookbooks", "self-help", "biographies & memoirs", "history", "reference", "test preparation",
    "textbooks", "business & money", "health, fitness & dieting", "computers & technology",
    "crafts, hobbies & home", "medical books", "law", "politics & social sciences", "parenting & relationships",
    "education & teaching", "engineering & transportation", "science & math", "travel", "calendars",
    "religion & spirituality", "christian books & bibles", "sports & outdoors", "arts & photography",
)

# Book listings that aren't one novel, whatever their category says.
NOT_A_NOVEL = re.compile(
    r"board ?book|coloring|colouring|sticker|activity book|workbook|blu-?ray|\bdvd\b|digital copy|\bvhs\b|"
    r"box(ed)? ?set|\bbooks? \d+ ?- ?\d+|\b\d+-book\b|volumes? set|book and cd|read-along|\bcalendar\b|"
    r"cookbook|guided journal|composition notebook|puzzle|flash ?cards|phonics|official guide|strategy guide",
    re.IGNORECASE)
# Edition words left outside brackets: "Mary Poppins: 50th Anniversary Edition", "Aladdin: Diamond Edition".
EDITION_SUFFIX = re.compile(
    r"\s*[:,\-\u2013]\s*(the\s+)?([\w'.\s]{0,30}\b)?(anniversary|ultimate|diamond|platinum|collector'?s|special|"
    r"deluxe|extended|theatrical|signature|limited|remastered|definitive|director'?s)\b[\w'.\s]*"
    r"(edition|cut|version|collection)?\s*$", re.IGNORECASE)
PAREN_NOISE = re.compile(r"\s*\((feature|movie|film|theatrical|motion picture)\)\s*", re.IGNORECASE)
MOVED_ARTICLE = re.compile(r"^(.+?), (The|A|An)(?=:|$)")  # "Hobbit, The: X" -> "The Hobbit: X"
NO_CREATOR = {"", "various", "various artists", "various directors", "n a", "na", "unknown", "none",
              "not specified", "multiple", "anonymous"}
YEAR_IN_TITLE = re.compile(r"\((19\d\d|20\d\d)\)")
ROLE_SUFFIX = re.compile(r"\s*\((author|editor|illustrator|translator|narrator|foreword|introduction)[^)]*\)",
                         re.IGNORECASE)
ASIN_IN_LINE = re.compile(r'"parent_asin"\s*:\s*"([^"]+)"')


def polish_title(title: str) -> str:
    """Last fixes for both media: edition suffixes, "(Feature)", moved articles, ALL CAPS."""
    t = PAREN_NOISE.sub(" ", title)
    t = EDITION_SUFFIX.sub("", t)
    t = MOVED_ARTICLE.sub(lambda m: f"{m.group(2)} {m.group(1)}", t)
    t = re.sub(r"\s+", " ", t).strip(" -:,/")
    if t.isupper() and len(t) > 3:  # "MARVEL'S THE AVENGERS" -> "Marvel's The Avengers"
        t = " ".join(w if w.isupper() and len(w) <= 3 and w != "THE" else w.capitalize() for w in t.split())
    return t or title


def norm_creator(name: str | None) -> str:
    """Comparable form of a name: 'Alfonso  Cuar\u00f3n' = 'Alfonso Cuaron'; 'Various' = no creator."""
    folded = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().casefold()
    folded = re.sub(r"[^a-z0-9&]+", " ", folded).strip()
    return "" if folded in NO_CREATOR else folded


def same_creator(a: str, b: str) -> bool:
    """Same person despite middle names or pairs: 'Lee Toland Krieger' / 'Lee Krieger',
    'Anthony Russo' / 'Anthony & Joe Russo'. Different surnames never match."""
    if a == b:
        return True
    last_a, last_b = a.split()[-1], b.split()[-1]
    return last_a == last_b and len(last_a) > 2


def norm_title(title: str) -> str:
    """Comparable form of a title for merging editions."""
    t = re.sub(r"^(marvel'?s|disney'?s|tim burton'?s|disney pixar'?s?)\s+", "", title.casefold())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def clean_movie_title(title: str) -> tuple[str, int | None]:
    year_match = YEAR_IN_TITLE.search(title)
    year = int(year_match.group(1)) if year_match else None
    t = YEAR_IN_TITLE.sub("", title)
    previous = None
    while previous != t:  # strip nested or repeated format brackets
        previous = t
        t = MOVIE_NOISE.sub("", t)
        t = MOVIE_TRAILING.sub("", t)
    return polish_title(re.sub(r"\s+", " ", t).strip(" -:,/+&")), year


def clean_book_title(title: str) -> str:
    t = title
    previous = None
    while previous != t:
        previous = t
        t = BOOK_NOISE.sub("", t)
    t = BOOK_SUBTITLE_NOISE.sub("", t)
    return polish_title(re.sub(r"\s+", " ", t).strip(" -:,/"))


def flat_categories(meta: dict) -> list[str]:
    cats = meta.get("categories") or []
    out: list[str] = []
    for c in cats:
        if isinstance(c, list):
            out += [str(x) for x in c]
        elif c:
            out.append(str(c))
    if meta.get("main_category"):
        out.append(str(meta["main_category"]))
    return out


def description(meta: dict) -> str:
    parts = meta.get("description") or []
    if isinstance(parts, str):
        parts = [parts]
    text = " ".join(str(p) for p in parts if p)
    return clean_text(text)


def book_author(meta: dict) -> str | None:
    author = meta.get("author")
    if isinstance(author, dict) and author.get("name"):
        return str(author["name"]).strip()
    details = meta.get("details") or {}
    for key in ("Author", "author"):
        if details.get(key):
            return ROLE_SUFFIX.sub("", str(details[key])).strip()
    store = meta.get("store")  # e.g. "Stephen King (Author)"
    if store and re.search(r"\(author\)", store, re.IGNORECASE):
        return ROLE_SUFFIX.sub("", store.split(",")[0]).strip()
    return None


def movie_director(meta: dict) -> str | None:
    details = meta.get("details") or {}
    for key in ("Directors", "Director", "directors"):
        value = details.get(key)
        if value:
            first = value[0] if isinstance(value, list) else str(value).split(",")[0]
            return str(first).strip()
    return None


def classify_movie(meta: dict) -> tuple[RawItem | None, str]:
    """A cleaned single-film item, or None and the reason it was dropped."""
    raw_title = (meta.get("title") or "").strip()
    if not raw_title:
        return None, "no title"
    cats = [c.casefold() for c in flat_categories(meta)]
    if NOT_A_FILM.search(raw_title):
        return None, "not a single film (title)"
    if any(c in NOT_A_FILM_CATEGORY_EXACT or any(w in c for w in NOT_A_FILM_CATEGORY_WORDS) for c in cats):
        return None, "not a single film (category)"
    title, year = clean_movie_title(raw_title)
    if len(title) < 2:
        return None, "no title left after cleaning"
    director = movie_director(meta)
    if not norm_creator(director):
        director = None
    genres = [c for c in flat_categories(meta) if c.casefold() not in ("movies & tv", "movies", "genre for featured categories", "featured categories", "prime video")]
    return RawItem(id=f"amz-{meta['parent_asin']}", title=title, media_type="movie", year=year,
                   genres=genres[:6], synopsis=description(meta), creators=[director] if director else [],
                   popularity=float(meta.get("rating_number") or 0),
                   external_ids={"amazon": meta["parent_asin"]}), ""


def classify_book(meta: dict) -> tuple[RawItem | None, str]:
    raw_title = (meta.get("title") or "").strip()
    if not raw_title:
        return None, "no title"
    cats = [c.casefold() for c in flat_categories(meta)]
    fiction = any(any(f in c for f in FICTION_CATEGORIES) for c in cats)
    nonfiction = any(any(n == c for n in NONFICTION_CATEGORIES) for c in cats)
    if nonfiction and not fiction:
        return None, "non-fiction (category)"
    if cats and not fiction and not nonfiction and any(c not in ("books",) for c in cats):
        return None, "not fiction (category)"
    if NOT_A_NOVEL.search(raw_title):
        return None, "not a single novel (title)"
    title = clean_book_title(raw_title)
    if len(title) < 2:
        return None, "no title left after cleaning"
    author = book_author(meta)
    if not norm_creator(author):
        author = None
    genres = [c for c in flat_categories(meta) if c.casefold() not in ("books",)]
    return RawItem(id=f"amz-{meta['parent_asin']}", title=title, media_type="book", year=None,
                   genres=genres[:6], synopsis=description(meta), creators=[author] if author else [],
                   popularity=float(meta.get("rating_number") or 0),
                   external_ids={"amazon": meta["parent_asin"]}), ""


# ---------- stages ----------

@dataclass
class Summary:
    lines: list[str] = field(default_factory=list)

    def add(self, text: str) -> None:
        print(text, flush=True)
        self.lines.append(text)


def load_ratings(con, data_dir: Path) -> None:
    """Both rating files into one DuckDB table: domain, user_id, asin, rating, ts."""
    con.execute("""
        CREATE TABLE ratings AS
        SELECT 'movie' AS domain, user_id, parent_asin AS asin, CAST(rating AS DOUBLE) AS rating,
               CAST(timestamp AS BIGINT) AS ts
        FROM read_csv(?, header = true, columns = {'user_id': 'VARCHAR', 'parent_asin': 'VARCHAR',
                                                    'rating': 'DOUBLE', 'timestamp': 'BIGINT'})
        UNION ALL
        SELECT 'book', user_id, parent_asin, CAST(rating AS DOUBLE), CAST(timestamp AS BIGINT)
        FROM read_csv(?, header = true, columns = {'user_id': 'VARCHAR', 'parent_asin': 'VARCHAR',
                                                    'rating': 'DOUBLE', 'timestamp': 'BIGINT'})
    """, [str(data_dir / "Movies_and_TV.csv.gz"), str(data_dir / "Books.csv.gz")])


def candidate_asins(con, min_movie_likes: int, min_book_likes: int) -> tuple[set[str], set[str]]:
    """Listings rated by anyone who could possibly qualify, before cleaning (keeps the metadata pass small)."""
    con.execute("""
        CREATE TABLE candidates AS
        SELECT user_id FROM ratings GROUP BY user_id
        HAVING sum(CASE WHEN domain = 'movie' AND rating >= ? THEN 1 ELSE 0 END) >= ?
           AND sum(CASE WHEN domain = 'book'  AND rating >= ? THEN 1 ELSE 0 END) >= ?
    """, [LIKED, min_movie_likes, LIKED, min_book_likes])
    rows = con.execute("""
        SELECT DISTINCT r.domain, r.asin FROM ratings r JOIN candidates c USING (user_id)
    """).fetchall()
    movies = {asin for domain, asin in rows if domain == "movie"}
    books = {asin for domain, asin in rows if domain == "book"}
    return movies, books


def read_meta(path: Path, wanted: set[str], classify, summary: Summary, label: str) -> list[RawItem]:
    """Streams one metadata file, keeping only wanted listings. Skips the JSON parse for the rest."""
    kept: list[RawItem] = []
    dropped: Counter[str] = Counter()
    seen = 0
    start = time.time()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            match = ASIN_IN_LINE.search(line)
            if not match or match.group(1) not in wanted:
                continue
            seen += 1
            item, reason = classify(json.loads(line))
            if item:
                kept.append(item)
            else:
                dropped[reason] += 1
            if n % 500_000 == 0:
                print(f"  {label}: {n:,} lines read, {seen:,} matched ({time.time() - start:.0f} s)", flush=True)
    summary.add(f"- {label}: {seen:,} listings found in metadata, {len(kept):,} kept")
    for reason, count in dropped.most_common():
        summary.add(f"  - dropped, {reason}: {count:,}")
    return kept


def merge_editions(items: list[RawItem]) -> tuple[list[RawItem], dict[str, str], int]:
    """One item per work. Listings with the same cleaned title are editions of one work when their
    first creators (director or author) are the same person. Listings with no creator join the
    named ones only when the title has a single named creator, so remakes (same title, different
    director) stay apart. The most-rated listing becomes the work and the rest map onto it.
    Works left with too little text for the pipeline to embed are dropped (the count is returned)."""
    parent = list(range(len(items)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(idx: list[int]) -> None:
        for i in idx[1:]:
            parent[find(i)] = find(idx[0])

    groups: dict[tuple, list[int]] = defaultdict(list)
    for i, item in enumerate(items):
        groups[(item.media_type, norm_title(item.title))].append(i)
    for members in groups.values():
        if len(members) < 2:
            continue
        clusters: list[list[int]] = []
        unnamed: list[int] = []
        for i in members:
            creator = norm_creator((items[i].creators or [""])[0])
            if not creator:
                unnamed.append(i)
                continue
            for cluster in clusters:
                if same_creator(creator, norm_creator(items[cluster[0]].creators[0])):
                    cluster.append(i)
                    break
            else:
                clusters.append([i])
        for cluster in clusters:
            union(cluster)
        union(unnamed)  # listings with no creator and the same title always count as one work
        if unnamed and len(clusters) == 1:
            union(clusters[0] + unnamed)

    components: dict[int, list[RawItem]] = defaultdict(list)
    for i, item in enumerate(items):
        components[find(i)].append(item)
    works: list[RawItem] = []
    asin_to_work: dict[str, str] = {}
    too_short = 0
    for group in components.values():
        group.sort(key=lambda i: (-i.popularity, -len(i.synopsis), i.id))
        work = group[0]
        longest = max(group, key=lambda i: len(i.synopsis))
        if len(longest.synopsis) > len(work.synopsis):  # borrow the best description from another edition
            work.synopsis = longest.synopsis
        work.creators = work.creators or next((i.creators for i in group if i.creators), [])
        work.year = work.year or next((i.year for i in group if i.year), None)
        work.genres = work.genres or next((i.genres for i in group if i.genres), [])
        work.popularity = sum(i.popularity for i in group)
        if len(embedding_text(work)) < MIN_TEXT_CHARS:
            too_short += 1
            continue
        for item in group:
            asin_to_work[item.external_ids["amazon"]] = work.id
        works.append(work)
    return works, asin_to_work, too_short


def final_ratings(con, asin_to_work: dict[str, str], args, summary: Summary) -> list[tuple]:
    """Ratings mapped onto works, one per person and work, keeping only qualifying people and items.
    Repeats the filters until stable, because dropping rare items can drop people and vice versa."""
    con.execute("CREATE TABLE asin_map (asin VARCHAR, item_id VARCHAR)")
    con.executemany("INSERT INTO asin_map VALUES (?, ?)", list(asin_to_work.items()))
    # Several editions of one work rated by the same person: keep the highest rating and first date.
    con.execute("""
        CREATE TABLE work_ratings AS
        SELECT r.user_id, m.item_id, r.domain, max(r.rating) AS rating, min(r.ts) AS ts
        FROM ratings r JOIN candidates c USING (user_id) JOIN asin_map m ON m.asin = r.asin
        GROUP BY r.user_id, m.item_id, r.domain
    """)
    for round_no in range(1, 11):
        before = con.execute("SELECT count(*) FROM work_ratings").fetchone()[0]
        con.execute("""
            DELETE FROM work_ratings WHERE user_id NOT IN (
                SELECT user_id FROM work_ratings GROUP BY user_id
                HAVING sum(CASE WHEN domain = 'movie' AND rating >= ? THEN 1 ELSE 0 END) >= ?
                   AND sum(CASE WHEN domain = 'book'  AND rating >= ? THEN 1 ELSE 0 END) >= ?)
        """, [LIKED, args.min_movie_likes, LIKED, args.min_book_likes])
        con.execute("""
            DELETE FROM work_ratings WHERE item_id NOT IN (
                SELECT item_id FROM work_ratings GROUP BY item_id HAVING count(*) >= ?)
        """, [args.min_item_ratings])
        after = con.execute("SELECT count(*) FROM work_ratings").fetchone()[0]
        if after == before:
            break
    if args.max_users:
        con.execute("""
            DELETE FROM work_ratings WHERE user_id NOT IN (
                SELECT user_id FROM work_ratings GROUP BY user_id
                ORDER BY count(*) DESC, user_id LIMIT ?)
        """, [args.max_users])
    return con.execute("SELECT user_id, item_id, domain, rating, ts FROM work_ratings "
                       "ORDER BY user_id, ts, item_id").fetchall()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data" / "amazon")
    parser.add_argument("--out-dir", type=Path, default=None, help="default: <data-dir>/prepared")
    parser.add_argument("--min-movie-likes", type=int, default=5, help="movies rated 4-5 a person needs")
    parser.add_argument("--min-book-likes", type=int, default=2, help="books rated 4-5 a person needs (some are hidden)")
    parser.add_argument("--min-item-ratings", type=int, default=2,
                        help="drop works rated by fewer of the selected people (keeps facet costs down)")
    parser.add_argument("--max-users", type=int, default=None, help="keep only the N most active people")
    args = parser.parse_args()
    out_dir = args.out_dir or args.data_dir / "prepared"

    try:
        import duckdb
    except ImportError:
        sys.exit("This script needs DuckDB: pip install duckdb")
    for name in ("Movies_and_TV.csv.gz", "Books.csv.gz", "meta_Movies_and_TV.jsonl.gz", "meta_Books.jsonl.gz"):
        if not (args.data_dir / name).exists():
            sys.exit(f"Missing {args.data_dir / name}. See EVALUATION-DATA.md for the download links.")

    summary = Summary()
    summary.add("# Amazon Reviews 2023: preparation summary\n")
    summary.add(f"Thresholds per person: at least {args.min_movie_likes} movie(s) and {args.min_book_likes} "
                f"book(s) rated 4-5; works rated by at least {args.min_item_ratings} selected people.\n")
    out_dir.mkdir(parents=True, exist_ok=True)
    # A database file (not memory) lets DuckDB spill to disk on a laptop with little RAM.
    con = duckdb.connect(str(args.data_dir / "work.duckdb"))
    con.execute("DROP TABLE IF EXISTS ratings; DROP TABLE IF EXISTS candidates; "
                "DROP TABLE IF EXISTS asin_map; DROP TABLE IF EXISTS work_ratings")

    print("Loading ratings (a few minutes the first time)...", flush=True)
    load_ratings(con, args.data_dir)
    totals = dict(con.execute("SELECT domain, count(*) FROM ratings GROUP BY domain").fetchall())
    people = con.execute("SELECT count(DISTINCT user_id) FROM ratings").fetchone()[0]
    summary.add("## 1. Ratings files")
    summary.add(f"- {totals.get('movie', 0):,} movie and TV ratings, {totals.get('book', 0):,} book ratings, "
                f"{people:,} people\n")

    movie_asins, book_asins = candidate_asins(con, args.min_movie_likes, args.min_book_likes)
    n_candidates = con.execute("SELECT count(*) FROM candidates").fetchone()[0]
    summary.add("## 2. People who rated both (before cleaning)")
    summary.add(f"- {n_candidates:,} people; they rated {len(movie_asins):,} movie/TV listings and "
                f"{len(book_asins):,} book listings\n")

    summary.add("## 3. Cleaning listings into works")
    movies = read_meta(args.data_dir / "meta_Movies_and_TV.jsonl.gz", movie_asins, classify_movie, summary,
                       "Movies")
    books = read_meta(args.data_dir / "meta_Books.jsonl.gz", book_asins, classify_book, summary, "Books")
    movie_works, movie_map, short_films = merge_editions(movies)
    book_works, book_map, short_books = merge_editions(books)
    summary.add(f"- Editions merged: {len(movies):,} movie listings -> {len(movie_works) + short_films:,} films; "
                f"{len(books):,} book listings -> {len(book_works) + short_books:,} books")
    summary.add(f"- Dropped for too little text to embed: {short_films:,} films, {short_books:,} books")
    summary.add(f"- Works kept: {len(movie_works):,} films, {len(book_works):,} books\n")

    rows = final_ratings(con, {**movie_map, **book_map}, args, summary)
    used = {item_id for _, item_id, _, _, _ in rows}
    users = {user_id for user_id, _, _, _, _ in rows}
    movie_works = [w for w in movie_works if w.id in used]
    book_works = [w for w in book_works if w.id in used]
    liked_books = Counter(u for u, _, d, r, _ in rows if d == "book" and r >= LIKED)
    liked_movies = Counter(u for u, _, d, r, _ in rows if d == "movie" and r >= LIKED)

    summary.add("## 4. Final evaluation set")
    summary.add(f"- **{len(users):,} people**, {len(rows):,} ratings")
    summary.add(f"- **{len(movie_works):,} films** and **{len(book_works):,} books** (these need Wikipedia text "
                f"and facets)")
    if users:
        avg_m = sum(liked_movies.values()) / len(users)
        avg_b = sum(liked_books.values()) / len(users)
        share_5 = sum(1 for r in rows if r[3] >= 5) / len(rows)
        summary.add(f"- On average {avg_m:.1f} enjoyed films and {avg_b:.1f} enjoyed books per person")
        summary.add(f"- {share_5:.0%} of the ratings are 5 stars")
        no_text = sum(1 for w in movie_works + book_works if len(w.synopsis) < 60)
        summary.add(f"- {no_text:,} works have almost no Amazon description (genres carry them; "
                    f"Wikipedia adds the rest)")

    save_raw(movie_works, out_dir / "raw" / "amazon_movies.jsonl")
    save_raw(book_works, out_dir / "raw" / "amazon_books.jsonl")
    with (out_dir / "ratings.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["user_id", "item_id", "domain", "rating", "timestamp"])
        writer.writerows(rows)
    with (out_dir / "asin_map.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["parent_asin", "item_id"])
        writer.writerows(sorted((a, w) for a, w in {**movie_map, **book_map}.items() if w in used))
    (out_dir / "summary.md").write_text("\n".join(summary.lines) + "\n", encoding="utf-8")
    print(f"\nWrote {out_dir}")


if __name__ == "__main__":
    main()