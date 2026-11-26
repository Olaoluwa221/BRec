"""Video games from IGDB.

Needs a Twitch application (TWITCH_CLIENT_ID + TWITCH_CLIENT_SECRET). The script
exchanges them for an app access token, then queries IGDB at most 4 times a second.
DLC, expansions, editions and adult-themed games are left out.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from tqdm import tqdm

from ..http import ApiClient
from ..model import RawItem
from ..text import clean_text, unique

log = logging.getLogger(__name__)

TOKEN_URL = "https://id.twitch.tv/oauth2/token"
GAMES_URL = "https://api.igdb.com/v4/games"
IMAGE_URL = "https://images.igdb.com/igdb/image/upload/t_cover_big/{}.jpg"
EROTIC_THEME = 42
PAGE = 500

FIELDS = ("name,summary,storyline,first_release_date,total_rating_count,"
          "genres.name,themes.name,keywords.name,cover.image_id")


def fetch(client: ApiClient, client_id: str, client_secret: str, limit: int) -> list[RawItem]:
    token = client.post_json(
        TOKEN_URL,
        params={"client_id": client_id, "client_secret": client_secret,
                "grant_type": "client_credentials"},
        cache=False,
    )["access_token"]
    headers = {"Client-ID": client_id, "Authorization": f"Bearer {token}", "Accept": "application/json"}

    items: list[RawItem] = []
    offset = 0
    progress = tqdm(total=limit, desc="IGDB games")
    while len(items) < limit:
        body = (f"fields {FIELDS}; "
                "where total_rating_count > 10 & parent_game = null & version_parent = null; "
                f"sort total_rating_count desc; limit {PAGE}; offset {offset};")
        results = client.post_json(GAMES_URL, data=body, headers=headers) or []
        if not results:
            break
        for game in results:
            item = parse_game(game)
            if item:
                items.append(item)
                progress.update(1)
                if len(items) >= limit:
                    break
        offset += PAGE
    progress.close()
    return items


def parse_game(game: dict) -> RawItem | None:
    themes = game.get("themes") or []
    if any(t.get("id") == EROTIC_THEME for t in themes):
        return None
    summary = clean_text(game.get("summary"))
    storyline = clean_text(game.get("storyline"))
    synopsis = " ".join(s for s in (summary, storyline) if s)
    if not game.get("name") or not synopsis:
        return None
    year = None
    if game.get("first_release_date"):
        year = datetime.fromtimestamp(game["first_release_date"], tz=timezone.utc).year
    cover = (game.get("cover") or {}).get("image_id")
    return RawItem(
        id=f"igdb-{game['id']}",
        title=game["name"],
        media_type="videoGame",
        year=year,
        genres=unique(g.get("name") for g in game.get("genres") or []),
        tags=unique([t.get("name") for t in themes] + [k.get("name") for k in game.get("keywords") or []],
                    limit=15),
        synopsis=synopsis,
        image=IMAGE_URL.format(cover) if cover else None,
        popularity=float(game.get("total_rating_count") or 0),
        # Steam IDs for v3 imports can be looked up later through IGDB's /external_games.
        external_ids={"igdb": str(game["id"])},
    )
