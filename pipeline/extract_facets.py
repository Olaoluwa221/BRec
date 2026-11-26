"""Step 3: have an LLM describe every item along six facets (tone, themes, setting,
characters, story, audience), using ONLY the Wikipedia text from fetch_wikipedia.py
(or, for items without an article, the source's own description). Writes data/facets.jsonl.

    python extract_facets.py                     # Groq free tier (default)
    python extract_facets.py --limit 50          # try a few first
    python extract_facets.py --provider ollama   # a free model on your own PC
    python extract_facets.py --provider claude   # Claude API (paid, fastest)
    python extract_facets.py --fake              # offline dry run, no API calls

Most popular items go first. Safe to stop and rerun at any time: finished items are
skipped and every response is cached. On Groq's free tier it stops by itself when the
day's quota is used up; run the same command the next day to continue.
"""
from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from catalog_pipeline.build import clean_items, load_raw, order_by_popularity
from catalog_pipeline.facets import (CLAUDE_MODEL, GROQ_MODELS, OLLAMA_MODEL, ClaudeExtractor,
                                     GroqExtractor, OllamaExtractor, extract_all, fake_extractor)
from catalog_pipeline.http import ApiClient
from catalog_pipeline.wikipedia import load_wikipedia

ROOT = Path(__file__).parent

# Per provider: items per request, parallel requests, seconds between requests, request timeout.
DEFAULTS = {
    "groq": dict(batch_size=5, workers=1, interval=7.0, timeout=120),  # seconds per item: 5-item requests every 35 s
    "ollama": dict(batch_size=1, workers=1, interval=0.0, timeout=600),
    "claude": dict(batch_size=5, workers=4, interval=0.0, timeout=120),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--provider", choices=sorted(DEFAULTS), default="groq")
    parser.add_argument("--models", default=None,
                        help="comma-separated model ids, tried in order (Groq default: "
                             f"{','.join(GROQ_MODELS)}; Ollama default: {OLLAMA_MODEL}; "
                             f"Claude default: {CLAUDE_MODEL})")
    parser.add_argument("--batch-size", type=int, default=None, help="items per request")
    parser.add_argument("--workers", type=int, default=None, help="parallel requests")
    parser.add_argument("--interval", type=float, default=None,
                        help="pacing: seconds per item on Groq (default 7), seconds per request otherwise")
    parser.add_argument("--limit", type=int, default=None, help="only the N most popular items (for a trial)")
    parser.add_argument("--fake", action="store_true", help="no API calls; facets built from genres and tags")
    parser.add_argument("--wikipedia", type=Path, default=ROOT / "data" / "wikipedia.jsonl")
    parser.add_argument("--wikipedia-only", action="store_true",
                        help="skip items without Wikipedia text (they keep their overall embedding only)")
    parser.add_argument("--context-chars", type=int, default=1800,
                        help="characters of Wikipedia text per item (more = better facets, fewer items a day on Groq)")
    parser.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "facets.jsonl")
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

    wiki = load_wikipedia(args.wikipedia)
    contexts = {item.id: text for item in items if item.id in wiki and (text := wiki[item.id].context(args.context_chars))}
    if not wiki:
        logging.warning("No %s: facets will be written from the catalog sources' own descriptions. "
                        "Run fetch_wikipedia.py first for better facets.", args.wikipedia)
    else:
        logging.info("Wikipedia text for %d of %d items", len(contexts), len(items))
    if args.wikipedia_only:
        items = [item for item in items if item.id in contexts]

    settings = DEFAULTS[args.provider]
    batch_size = args.batch_size or settings["batch_size"]
    workers = args.workers or settings["workers"]
    interval = settings["interval"] if args.interval is None else args.interval
    models = tuple(m.strip() for m in args.models.split(",") if m.strip()) if args.models else None

    if args.fake:
        extract = fake_extractor
    else:
        client = ApiClient(args.provider, args.cache_dir, min_interval=0 if args.provider == "groq" else interval,
                           user_agent="BookRecommenderCatalog/1.0", timeout=settings["timeout"], max_wait=90)
        if args.provider == "groq":
            key = os.environ.get("GROQ_API_KEY", "").strip()
            if not key:
                parser.error("Set GROQ_API_KEY in .env (free at console.groq.com > API Keys)")
            extract = GroqExtractor(client, key, models or GROQ_MODELS, seconds_per_item=interval)
        elif args.provider == "ollama":
            extract = OllamaExtractor(client, (models or (OLLAMA_MODEL,))[0])
        else:
            key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
            if not key:
                parser.error("Set ANTHROPIC_API_KEY in .env")
            extract = ClaudeExtractor(client, key, (models or (CLAUDE_MODEL,))[0])

    if not args.fake:
        extract.contexts = contexts
    facets = extract_all(items, extract, args.out, batch_size=batch_size, workers=workers, contexts=contexts)
    logging.info("%d of %d items have facets in %s", sum(1 for i in items if i.id in facets), len(items), args.out)


if __name__ == "__main__":
    main()
