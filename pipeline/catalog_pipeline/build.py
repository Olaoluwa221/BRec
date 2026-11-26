"""Turns fetched items into the app's Catalog.json, plus a report for eyeballing quality."""
from __future__ import annotations

import base64
import json
import logging
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from .embed import center as center_vectors
from .embed import embed_texts, pack, reduce_dimensions
from .facets import FACETS
from .model import MEDIA_TYPES, RawItem
from .text import embedding_text

log = logging.getLogger(__name__)

MIN_TEXT_CHARS = 60  # items with less to say than this embed poorly

# Same defaults as the Swift Recommender, so the report scores items the way the app does.
OVERALL_WEIGHT = 0.2
FACET_WEIGHTS = {"themes": 0.25, "tone": 0.20, "story": 0.10, "characters": 0.10, "setting": 0.08, "audience": 0.07}


class Vectors:
    """Overall vectors (one row per item) plus, per facet, vectors for the items that have it."""

    def __init__(self, overall: np.ndarray, facets: dict[str, dict[int, np.ndarray]]):
        self.overall = overall
        self.facets = facets

    @property
    def dimension(self) -> int:
        return self.overall.shape[1]

    def similarity(self, a: int, b: int) -> float:
        """Mirror of Recommender.similarity in Swift."""
        total = OVERALL_WEIGHT * float(self.overall[a] @ self.overall[b])
        weight_sum = OVERALL_WEIGHT
        for facet, weight in FACET_WEIGHTS.items():
            vectors = self.facets.get(facet, {})
            if a in vectors and b in vectors:
                total += weight * float(vectors[a] @ vectors[b])
                weight_sum += weight
        return total / weight_sum


def load_raw(raw_dir: Path) -> list[RawItem]:
    items: list[RawItem] = []
    for path in sorted(raw_dir.glob("*.jsonl")):
        with path.open(encoding="utf-8") as f:
            items += [RawItem.from_json(json.loads(line)) for line in f if line.strip()]
    return items


def save_raw(items: list[RawItem], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for item in items:
            f.write(json.dumps(item.to_json(), ensure_ascii=False) + "\n")


def clean_items(items: list[RawItem]) -> list[RawItem]:
    """Drops duplicates and items without enough text."""
    by_id: dict[str, RawItem] = {}
    for item in items:
        if item.id not in by_id or item.popularity > by_id[item.id].popularity:
            by_id[item.id] = item

    # Same title (and first author) within one media type: keep the most popular.
    best: dict[tuple, RawItem] = {}
    for item in by_id.values():
        key = (item.media_type, _norm_title(item.title), (item.creators or [""])[0].casefold())
        if key not in best or item.popularity > best[key].popularity:
            best[key] = item

    return [item for item in best.values() if len(embedding_text(item)) >= MIN_TEXT_CHARS]


def order_by_popularity(items: list[RawItem]) -> list[RawItem]:
    """Interleaves media types by popularity percentile, so the start of the file
    is "the most popular things of every kind". The app's browse list uses this order."""
    groups: dict[str, list[RawItem]] = defaultdict(list)
    for item in items:
        groups[item.media_type].append(item)
    scored = []
    for group in groups.values():
        group.sort(key=lambda i: (-i.popularity, i.id))
        for rank, item in enumerate(group):
            scored.append(((rank + 1) / len(group), item.id, item))
    return [item for _, _, item in sorted(scored, key=lambda s: (s[0], s[1]))]


def build_catalog(items: list[RawItem], model: str, dims: int | None = None, center: bool = True,
                  facets: dict[str, dict] | None = None, facet_dims: int | None = 96,
                  packed: bool = True, decimals: int = 4) -> tuple[list[dict], Vectors]:
    """Embeds the overall text and (if given) each facet, then writes catalog entries.
    `facets` maps item id -> {facet name: text}, from extract_facets.py."""
    facets = facets or {}

    def finish(vectors: np.ndarray, target_dims: int | None) -> np.ndarray:
        if center:
            vectors = center_vectors(vectors)
        if target_dims:
            vectors = reduce_dimensions(vectors, target_dims)
        return vectors

    log.info("Embedding %d items with %s", len(items), model)
    overall = finish(embed_texts([embedding_text(item) for item in items], model), dims)

    facet_vectors: dict[str, dict[int, np.ndarray]] = {}
    for facet in FACETS:
        rows = [n for n, item in enumerate(items) if (facets.get(item.id) or {}).get(facet)]
        if len(rows) < 2:
            continue
        log.info("Embedding facet %r for %d items", facet, len(rows))
        texts = [facets[items[n].id][facet] for n in rows]
        vectors = finish(embed_texts(texts, model), facet_dims)
        # A facet whose text is the same for every item carries no information (and
        # centering turns it into zeros), so such vectors are left out.
        kept = {n: v for n, v in zip(rows, vectors) if np.linalg.norm(v) > 1e-6}
        if kept:
            facet_vectors[facet] = kept

    def encode(vector: np.ndarray):
        return pack(vector) if packed else [round(float(x), decimals) for x in vector]

    catalog = []
    for n, item in enumerate(items):
        item_facets = {f: encode(v[n]) for f, v in facet_vectors.items() if n in v}
        facet_text = None
        if item.media_type == "book" and facets.get(item.id):
            facet_text = {f: t for f, t in facets[item.id].items() if f in FACETS and t}
        entry = {
            "id": item.id,
            "title": item.title,
            "mediaType": item.media_type,
            "genres": item.genres,
            "year": item.year,
            "creators": item.creators or None,
            "image": item.image,
            "embedding": encode(overall[n]),
            "facets": item_facets or None,
            "facetText": facet_text or None,
        }
        catalog.append({k: v for k, v in entry.items() if v is not None})
    return catalog, Vectors(overall, facet_vectors)


def write_catalog(catalog: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(catalog, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def validate_catalog(catalog: list[dict]) -> None:
    """The same checks the Swift Catalog runs when loading, so problems show up here first."""
    if not catalog:
        raise ValueError("Catalog is empty")
    ids = Counter(entry["id"] for entry in catalog)
    duplicates = [i for i, n in ids.items() if n > 1]
    if duplicates:
        raise ValueError(f"Duplicate ids: {duplicates[:5]}")
    dims = {_length(entry["embedding"]) for entry in catalog}
    if len(dims) != 1:
        raise ValueError(f"Mixed embedding sizes: {dims}")
    for facet in FACETS:
        facet_dims = {_length(e["facets"][facet]) for e in catalog if facet in e.get("facets", {})}
        if len(facet_dims) > 1:
            raise ValueError(f"Mixed sizes for facet {facet!r}: {facet_dims}")
    bad_types = {entry["mediaType"] for entry in catalog} - set(MEDIA_TYPES)
    if bad_types:
        raise ValueError(f"Unknown media types: {bad_types}")
    if not any(entry["mediaType"] == "book" for entry in catalog):
        raise ValueError("No books in the catalog, so there is nothing to recommend")


def write_report(items: list[RawItem], vectors: Vectors, catalog_path: Path, path: Path,
                 examples_per_type: int = 3, neighbours: int = 5) -> None:
    lines = ["# Catalog report", ""]
    size_mb = catalog_path.stat().st_size / 1_000_000
    with_facets = len(set().union(*[set(v) for v in vectors.facets.values()])) if vectors.facets else 0
    lines += [f"- File: `{catalog_path.name}`, {size_mb:.1f} MB, {len(items)} items, "
              f"{vectors.dimension} numbers per overall vector",
              f"- Facets: {with_facets} of {len(items)} items "
              f"({', '.join(vectors.facets) or 'none: run extract_facets.py for better matching'})", ""]

    lines += ["| Media type | Items | With synopsis | Avg. themes |", "|---|---|---|---|"]
    for media_type in MEDIA_TYPES:
        group = [i for i in items if i.media_type == media_type]
        if group:
            with_synopsis = sum(1 for i in group if i.synopsis) / len(group)
            avg_tags = sum(len(i.tags) for i in group) / len(group)
            lines.append(f"| {media_type} | {len(group)} | {with_synopsis:.0%} | {avg_tags:.1f} |")

    book_rows = [n for n, i in enumerate(items) if i.media_type == "book"]
    lines += ["", "## Spot check: nearest books to popular items", "",
              "Scored the way the app scores them. If these look wrong, the recommendations will too.", ""]
    for media_type in MEDIA_TYPES:
        if media_type == "book":
            continue
        rows = [n for n, i in enumerate(items) if i.media_type == media_type][:examples_per_type]
        for row in rows:
            scores = sorted(((vectors.similarity(row, b), b) for b in book_rows), reverse=True)[:neighbours]
            picks = ", ".join(f"{items[b].title} ({score:.2f})" for score, b in scores)
            lines.append(f"- **{items[row].title}** ({media_type}): {picks}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _length(embedding) -> int:
    """Number of values in a packed (base64) or plain embedding."""
    if isinstance(embedding, str):
        return len(base64.b64decode(embedding))
    return len(embedding)


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()
