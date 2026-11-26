"""Step 1: download items from TMDB, AniList, IGDB and Open Library into data/raw/.

    python fetch_sources.py
    python fetch_sources.py --only anilist,openlibrary --books 500

Responses are cached in .cache/, so rerunning only downloads what's missing.
"""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from catalog_pipeline.build import save_raw
from catalog_pipeline.http import ApiClient
from catalog_pipeline.sources import anilist, igdb, openlibrary, tmdb

ROOT = Path(__file__).parent
SOURCES = ("tmdb", "anilist", "igdb", "openlibrary")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--movies", type=int, default=1500)
    parser.add_argument("--tv", type=int, default=600)
    parser.add_argument("--animated", type=int, default=250, help="non-Japanese animated shows")
    parser.add_argument("--anime", type=int, default=1200)
    parser.add_argument("--games", type=int, default=1200)
    parser.add_argument("--books", type=int, default=3000)
    parser.add_argument("--only", default=",".join(SOURCES), help="comma-separated: " + ", ".join(SOURCES))
    parser.add_argument("--skip-book-descriptions", action="store_true",
                        help="use Open Library subjects only (much faster, weaker book matches)")
    parser.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--cache-dir", type=Path, default=ROOT / ".cache")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    _load_env()
    selected = {s.strip() for s in args.only.split(",") if s.strip()}
    unknown = selected - set(SOURCES)
    if unknown:
        parser.error(f"unknown source(s): {', '.join(sorted(unknown))}")

    contact = os.environ.get("OPENLIBRARY_CONTACT", "").strip()
    user_agent = f"BookRecommenderCatalog/1.0 ({contact or 'no contact given'})"

    def client(name: str, interval: float) -> ApiClient:
        return ApiClient(name, args.cache_dir, interval, user_agent)

    if "tmdb" in selected:
        token = os.environ.get("TMDB_READ_TOKEN", "").strip()
        if not token:
            logging.warning("Skipping TMDB: set TMDB_READ_TOKEN in .env")
        else:
            items = tmdb.fetch(client("tmdb", 0.05), token, args.movies, args.tv, args.animated)
            _save(items, args.raw_dir / "tmdb.jsonl")

    if "anilist" in selected:
        items = anilist.fetch(client("anilist", 2.2), args.anime)
        _save(items, args.raw_dir / "anilist.jsonl")

    if "igdb" in selected:
        client_id = os.environ.get("TWITCH_CLIENT_ID", "").strip()
        secret = os.environ.get("TWITCH_CLIENT_SECRET", "").strip()
        if not (client_id and secret):
            logging.warning("Skipping IGDB: set TWITCH_CLIENT_ID and TWITCH_CLIENT_SECRET in .env")
        else:
            items = igdb.fetch(client("igdb", 0.3), client_id, secret, args.games)
            _save(items, args.raw_dir / "igdb.jsonl")

    if "openlibrary" in selected:
        if not contact:
            logging.warning("Open Library asks API users to identify themselves: "
                            "set OPENLIBRARY_CONTACT in .env (an email or website)")
        items = openlibrary.fetch(client("openlibrary", 1.0), args.books,
                                  with_descriptions=not args.skip_book_descriptions)
        _save(items, args.raw_dir / "openlibrary.jsonl")


def _save(items, path: Path) -> None:
    save_raw(items, path)
    logging.info("Saved %d items to %s", len(items), path)


def _load_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / ".env")


if __name__ == "__main__":
    main()
