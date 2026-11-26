"""Step 4: embed everything and write output/Catalog.json + output/report.md.

    python build_catalog.py
    python build_catalog.py --dims 256          # smaller file
    python build_catalog.py --model fake        # quick dry run without downloading a model

Uses data/facets.jsonl from extract_facets.py when it exists (strongly recommended);
without it, items are matched on their overall embedding only.
Then copy output/Catalog.json into the Xcode app folder (it replaces SampleCatalog.json).
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from catalog_pipeline.build import (build_catalog, clean_items, load_raw, order_by_popularity,
                                    validate_catalog, write_catalog, write_report)
from catalog_pipeline.embed import DEFAULT_MODEL
from catalog_pipeline.facets import load_facets

ROOT = Path(__file__).parent


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=DEFAULT_MODEL,
                        help=f"sentence-transformers model name (default {DEFAULT_MODEL}), or 'fake'")
    parser.add_argument("--dims", type=int, default=None,
                        help="shrink overall vectors to this many numbers with PCA (e.g. 256)")
    parser.add_argument("--facet-dims", type=int, default=96,
                        help="numbers per facet vector after PCA (default 96; 0 keeps the model's size)")
    parser.add_argument("--no-center", action="store_true", help="skip mean-centering the vectors")
    parser.add_argument("--no-pack", action="store_true",
                        help="write vectors as plain number lists (bigger file, easier to read)")
    parser.add_argument("--raw-dir", type=Path, default=ROOT / "data" / "raw")
    parser.add_argument("--facets", type=Path, default=ROOT / "data" / "facets.jsonl")
    parser.add_argument("--out", type=Path, default=ROOT / "output" / "Catalog.json")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    raw = load_raw(args.raw_dir)
    if not raw:
        parser.error(f"No items in {args.raw_dir}. Run fetch_sources.py first.")
    items = order_by_popularity(clean_items(raw))
    logging.info("%d items after cleaning (from %d fetched)", len(items), len(raw))

    facets = load_facets(args.facets)
    if facets:
        covered = sum(1 for item in items if item.id in facets)
        logging.info("Facets for %d of %d items", covered, len(items))
    else:
        logging.warning("No %s: matching on overall embeddings only. Run extract_facets.py for "
                        "facet matching.", args.facets)

    catalog, vectors = build_catalog(items, args.model, dims=args.dims, center=not args.no_center,
                                     facets=facets, facet_dims=args.facet_dims or None,
                                     packed=not args.no_pack)
    validate_catalog(catalog)
    write_catalog(catalog, args.out)
    report = args.out.with_name("report.md")
    write_report(items, vectors, args.out, report)
    logging.info("Wrote %s (%.1f MB) and %s", args.out, args.out.stat().st_size / 1e6, report)


if __name__ == "__main__":
    main()
