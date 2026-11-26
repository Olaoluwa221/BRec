"""Movies, TV shows and (non-Japanese) animated shows from TMDB.

Needs a free TMDB account and its "API Read Access Token" (TMDB_READ_TOKEN).
Japanese animated TV is skipped here because anime comes from AniList.
"""
from __future__ import annotations

import logging
from typing import Callable, Iterator

from tqdm import tqdm

from ..http import ApiClient
from ..model import RawItem
from ..text import clean_text, unique

log = logging.getLogger(__name__)

BASE = "https://api.themoviedb.org/3"
IMAGE_BASE = "https://image.tmdb.org/t/p/w342"

DOCUMENTARY = 99
ANIMATION = 16
NEWS, REALITY, SOAP, TALK = 10763, 10764, 10766, 10767
SKIP_TV_GENRES = {NEWS, REALITY, SOAP, TALK}


def fetch(client: ApiClient, token: str, movies: int, tv: int, animated: int) -> list[RawItem]:
    headers = {"Authorization": f"Bearer {token}", "accept": "application/json"}
    items: list[RawItem] = []

    if movies:
        items += _collect(
            client, headers, "movie", {}, movies, "TMDB movies",
            keep=lambda r: DOCUMENTARY not in r.get("genre_ids", []),
            parse=parse_movie,
        )
    if tv:
        items += _collect(
            client, headers, "tv", {}, tv, "TMDB TV",
            keep=lambda r: not (set(r.get("genre_ids", [])) & (SKIP_TV_GENRES | {ANIMATION})),
            parse=lambda d: parse_tv(d, "tvShow"),
        )
    if animated:
        items += _collect(
            client, headers, "tv", {"with_genres": str(ANIMATION)}, animated, "TMDB animated",
            keep=lambda r: r.get("original_language") != "ja",
            parse=lambda d: parse_tv(d, "animatedShow"),
        )
    return items


def _collect(client: ApiClient, headers: dict, kind: str, extra: dict, limit: int, label: str,
             keep: Callable[[dict], bool], parse: Callable[[dict], RawItem | None]) -> list[RawItem]:
    """Walks /discover (most-voted first), fetches details for each kept result."""
    items: list[RawItem] = []
    progress = tqdm(total=limit, desc=label)
    for result in _discover(client, headers, kind, extra):
        if not keep(result):
            continue
        details = client.get_json(
            f"{BASE}/{kind}/{result['id']}",
            params={"language": "en-US", "append_to_response": "keywords"},
            headers=headers,
        )
        item = parse(details) if details else None
        if item:
            items.append(item)
            progress.update(1)
            if len(items) >= limit:
                break
    progress.close()
    return items


def _discover(client: ApiClient, headers: dict, kind: str, extra: dict) -> Iterator[dict]:
    for page in range(1, 501):  # TMDB serves at most 500 pages
        data = client.get_json(
            f"{BASE}/discover/{kind}",
            params={"sort_by": "vote_count.desc", "include_adult": "false",
                    "language": "en-US", "page": page, **extra},
            headers=headers,
        )
        results = (data or {}).get("results") or []
        if not results:
            return
        yield from results


def parse_movie(d: dict) -> RawItem | None:
    overview = clean_text(d.get("overview"))
    keywords = [k["name"] for k in (d.get("keywords") or {}).get("keywords", [])]
    if not overview and not keywords:
        return None
    return RawItem(
        id=f"tmdb-movie-{d['id']}",
        title=d.get("title") or d.get("original_title") or "",
        media_type="movie",
        year=_year(d.get("release_date")),
        genres=unique(g["name"] for g in d.get("genres", [])),
        tags=unique(keywords, limit=20),
        synopsis=overview,
        image=IMAGE_BASE + d["poster_path"] if d.get("poster_path") else None,
        popularity=float(d.get("vote_count") or 0),
        external_ids={k: str(v) for k, v in {"tmdb": d["id"], "imdb": d.get("imdb_id")}.items() if v},
    )


def parse_tv(d: dict, media_type: str) -> RawItem | None:
    overview = clean_text(d.get("overview"))
    keywords = [k["name"] for k in (d.get("keywords") or {}).get("results", [])]
    if not overview and not keywords:
        return None
    return RawItem(
        id=f"tmdb-tv-{d['id']}",
        title=d.get("name") or d.get("original_name") or "",
        media_type=media_type,
        year=_year(d.get("first_air_date")),
        genres=unique(g["name"] for g in d.get("genres", [])),
        tags=unique(keywords, limit=20),
        synopsis=overview,
        image=IMAGE_BASE + d["poster_path"] if d.get("poster_path") else None,
        popularity=float(d.get("vote_count") or 0),
        external_ids={"tmdb": str(d["id"])},
    )


def _year(date: str | None) -> int | None:
    try:
        return int(date[:4]) if date else None
    except ValueError:
        return None
