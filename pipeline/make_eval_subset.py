from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LIKED = 4.0  # same rule as prepare_amazon.py: 4 or 5 stars means "enjoyed"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--prepared", type=Path, default=ROOT / "data" / "amazon" / "prepared")
    parser.add_argument("--films", type=int, default=1000, help="most-rated films to keep")
    parser.add_argument("--books", type=int, default=1000, help="most-rated books to keep")
    parser.add_argument("--min-movie-likes", type=int, default=5, help="kept films a person must have rated 4-5")
    parser.add_argument("--min-book-likes", type=int, default=2, help="kept books a person must have rated 4-5")
    parser.add_argument("--out", type=Path, default=None, help="default: data/amazon/eval_<films>_<books>")
    args = parser.parse_args()
    out = args.out or args.prepared.parent / f"eval_{args.films}_{args.books}"

    ratings_path = args.prepared / "ratings.csv"
    if not ratings_path.exists():
        sys.exit(f"Missing {ratings_path}. Run prepare_amazon.py first.")
    summary_path = args.prepared / "summary.md"
    if summary_path.exists() and "too little text" not in summary_path.read_text(encoding="utf-8"):
        print("Warning: this prepared data was made by the old prepare_amazon.py, without the latest "
              "cleaning. Rerun prepare_amazon.py first for a clean set.", flush=True)

    # 1. Popularity: prepared ratings have one row per person and work, so this counts people.
    print("Counting ratings...", flush=True)
    count: Counter[str] = Counter()
    domain: dict[str, str] = {}
    with ratings_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            count[row["item_id"]] += 1
            domain[row["item_id"]] = row["domain"]

    def top(kind: str, n: int) -> list[str]:
        ids = [i for i in count if domain[i] == kind]
        return sorted(ids, key=lambda i: (-count[i], i))[:n]

    films, books = top("movie", args.films), top("book", args.books)
    kept_works = set(films) | set(books)

    # 2. People who still enjoyed enough of the kept works.
    liked: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    with ratings_path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["item_id"] in kept_works and float(row["rating"]) >= LIKED:
                liked[row["user_id"]][0 if row["domain"] == "movie" else 1] += 1
    people = {u for u, (m, b) in liked.items() if m >= args.min_movie_likes and b >= args.min_book_likes}

    # 3. Their ratings of the kept works (low ratings too: they are the dislikes).
    out.mkdir(parents=True, exist_ok=True)
    rows = 0
    per_person: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])  # films, books, enjoyed films, enjoyed books
    with ratings_path.open(newline="", encoding="utf-8") as f, \
            (out / "ratings.csv").open("w", newline="", encoding="utf-8") as g:
        reader = csv.DictReader(f)
        writer = csv.DictWriter(g, fieldnames=reader.fieldnames)
        writer.writeheader()
        for row in reader:
            if row["user_id"] in people and row["item_id"] in kept_works:
                writer.writerow(row)
                rows += 1
                stats = per_person[row["user_id"]]
                film = row["domain"] == "movie"
                stats[0 if film else 1] += 1
                if float(row["rating"]) >= LIKED:
                    stats[2 if film else 3] += 1

    # 4. The kept works' lines, unchanged, most-rated first.
    (out / "raw").mkdir(exist_ok=True)
    for name, ids in (("amazon_movies.jsonl", films), ("amazon_books.jsonl", books)):
        wanted = set(ids)
        lines: dict[str, str] = {}
        with (args.prepared / "raw" / name).open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    item_id = json.loads(line)["id"]
                    if item_id in wanted:
                        lines[item_id] = line if line.endswith("\n") else line + "\n"
        with (out / "raw" / name).open("w", encoding="utf-8") as g:
            g.writelines(lines[i] for i in ids if i in lines)

    # 5. Summary.
    n = len(people)
    avg = [sum(s[k] for s in per_person.values()) / n for k in range(4)] if n else [0, 0, 0, 0]
    rel = out.relative_to(ROOT).as_posix() if out.is_relative_to(ROOT) else out.as_posix()
    summary = f"""# Evaluation subset: top {len(films):,} films + top {len(books):,} books

- Works kept: {len(films):,} films (each rated by at least {count[films[-1]] if films else 0} people) and
  {len(books):,} books (each rated by at least {count[books[-1]] if books else 0} people)
- People kept: **{n:,}** (at least {args.min_movie_likes} kept films and {args.min_book_likes} kept books rated 4-5)
- Ratings: {rows:,}
- Per person, on average: {avg[0]:.1f} films rated ({avg[2]:.1f} enjoyed), {avg[1]:.1f} books rated ({avg[3]:.1f} enjoyed)

## Next steps (from the pipeline folder)

```
python fetch_wikipedia.py --raw-dir {rel}/raw --out {rel}/wikipedia.jsonl
python extract_facets.py --raw-dir {rel}/raw --wikipedia {rel}/wikipedia.jsonl --out {rel}/facets.jsonl
python build_catalog.py --raw-dir {rel}/raw --facets {rel}/facets.jsonl --out {rel}/EvalCatalog.json
```
"""
    (out / "summary.md").write_text(summary, encoding="utf-8")
    print(summary)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()