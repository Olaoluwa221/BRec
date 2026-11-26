"""Anime from AniList's public GraphQL API (no key needed).

Only series formats (TV, TV short, ONA, OVA); anime films come from TMDB as movies.
Sequels (anything with an anime prequel) are skipped so a series appears once.
AniList is currently limited to 30 requests a minute, hence the slow pace.
"""
from __future__ import annotations

import logging

from tqdm import tqdm

from ..http import ApiClient
from ..model import RawItem
from ..text import clean_text, unique

log = logging.getLogger(__name__)

URL = "https://graphql.anilist.co"
PER_PAGE = 50

QUERY = """
query ($page: Int, $perPage: Int) {
  Page(page: $page, perPage: $perPage) {
    pageInfo { hasNextPage }
    media(type: ANIME, sort: POPULARITY_DESC, isAdult: false, format_in: [TV, TV_SHORT, ONA, OVA]) {
      id
      idMal
      title { english romaji }
      description(asHtml: false)
      genres
      tags { name rank isGeneralSpoiler isMediaSpoiler isAdult }
      startDate { year }
      coverImage { large }
      popularity
      relations { edges { relationType(version: 2) node { type } } }
    }
  }
}
"""


def fetch(client: ApiClient, limit: int) -> list[RawItem]:
    items: list[RawItem] = []
    page = 1
    progress = tqdm(total=limit, desc="AniList anime")
    while len(items) < limit:
        data = client.post_json(
            URL,
            json_body={"query": QUERY, "variables": {"page": page, "perPage": PER_PAGE}},
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        page_data = ((data or {}).get("data") or {}).get("Page") or {}
        for media in page_data.get("media") or []:
            item = parse_media(media)
            if item:
                items.append(item)
                progress.update(1)
                if len(items) >= limit:
                    break
        if not (page_data.get("pageInfo") or {}).get("hasNextPage"):
            break
        page += 1
    progress.close()
    return items


def is_sequel(media: dict) -> bool:
    for edge in ((media.get("relations") or {}).get("edges") or []):
        if edge.get("relationType") == "PREQUEL" and (edge.get("node") or {}).get("type") == "ANIME":
            return True
    return False


def parse_media(media: dict) -> RawItem | None:
    if is_sequel(media):
        return None
    title = (media.get("title") or {}).get("english") or (media.get("title") or {}).get("romaji")
    synopsis = clean_text(media.get("description"))
    if not title or not synopsis:
        return None
    tags = [
        t["name"] for t in sorted(media.get("tags") or [], key=lambda t: -(t.get("rank") or 0))
        if (t.get("rank") or 0) >= 60 and not t.get("isGeneralSpoiler")
        and not t.get("isMediaSpoiler") and not t.get("isAdult")
    ]
    external = {"anilist": str(media["id"])}
    if media.get("idMal"):
        external["mal"] = str(media["idMal"])
    return RawItem(
        id=f"anilist-{media['id']}",
        title=title,
        media_type="anime",
        year=(media.get("startDate") or {}).get("year"),
        genres=unique(media.get("genres") or []),
        tags=unique(tags, limit=15),
        synopsis=synopsis,
        image=(media.get("coverImage") or {}).get("large"),
        popularity=float(media.get("popularity") or 0),
        external_ids=external,
    )
