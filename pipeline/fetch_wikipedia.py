"""Step 2: find each item's English Wikipedia article and save its opening paragraph,
plot section and themes section. Writes data/wikipedia.jsonl.

    python fetch_wikipedia.py
    python fetch_wikipedia.py --no-search     # Wikidata ID matches only (no title search)

Articles are found through Wikidata using each item's TMDB, AniList, IGDB or Open Library ID,
then (for the rest) by an exact-title search. Needs no key, but set OPENLIBRARY_CONTACT in .env:
Wikipedia also asks API users to identify themselves. Safe to stop and rerun.
"""
from __future__ import annotations

import argparse
import logging
import os
from collections import Counter
from pathlib import Path

from catalog_pipeline.build import clean_items, load_raw, order_by_popularity
from catalog_pipeline.http import ApiClient
from catalog_pipeline.wikipedia import fetch_all

ROOT = Path(__file__).parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-search", action="store_true", help="skip the title-search fallback")
    parser.add_argument("--limit", type=int, default=None, help="only the N most popular items")
    parser.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "wikipedia.jsonl")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".cache")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    items = order_by_popularity(clean_items(load_raw(args.raw_dir)))
    if not items:
        parser.error(f"No items in {args.raw_dir}. Run fetch_sources.py first.")
    if args.limit:
        items = items[: args.limit]

    contact = os.environ.get("OPENLIBRARY_CONTACT", "").strip()
    if not contact:
        logging.warning("Wikipedia asks API users to identify themselves: set OPENLIBRARY_CONTACT in .env")
    client = ApiClient("wikipedia", args.cache_dir, min_interval=0.3,
                       user_agent=f"BookRecommenderCatalog/1.0 ({contact or 'no contact given'})")

    entries = fetch_all(client, items, args.out, use_search=not args.no_search)

    # Summary by media type: how many got a plot section, only an intro, or nothing.
    summary: dict[str, Counter] = {}
    for item in items:
        entry = entries.get(item.id)
        kind = "plot" if entry and entry.plot else "intro only" if entry and entry.lead else "no article"
        summary.setdefault(item.media_type, Counter())[kind] += 1
    for media_type, counts in summary.items():
        total = sum(counts.values())
        logging.info("%-12s %4d items: %s", media_type, total,
                     ", ".join(f"{counts[k]} {k}" for k in ("plot", "intro only", "no article")))


if __name__ == "__main__":
    main()
