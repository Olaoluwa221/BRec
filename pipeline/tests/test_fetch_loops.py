"""Exercises each source's download loop with a fake HTTP client (no network)."""
from catalog_pipeline.sources import anilist, igdb, openlibrary, tmdb


class FakeClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get_json(self, url, *, params=None, headers=None, cache=True):
        self.calls.append(("GET", url, params))
        return self.handler("GET", url, params or {}, None)

    def post_json(self, url, *, params=None, headers=None, data=None, json_body=None, cache=True):
        self.calls.append(("POST", url, params or json_body or data))
        return self.handler("POST", url, params or {}, json_body if json_body is not None else data)


def test_tmdb_stops_at_limit_and_filters_genres():
    def handler(method, url, params, body):
        if "/discover/movie" in url:
            page = params["page"]
            return {"results": [{"id": page * 10 + i, "genre_ids": [99] if i == 0 else [28]} for i in range(3)]}
        if "/discover/tv" in url:
            if params.get("with_genres") == "16":
                return {"results": [{"id": 900, "original_language": "ja"}, {"id": 901, "original_language": "en"}]}
            return {"results": [{"id": 500, "genre_ids": [18]}, {"id": 501, "genre_ids": [10764]}]}
        item_id = int(url.rsplit("/", 1)[-1])
        return {"id": item_id, "title": f"T{item_id}", "name": f"S{item_id}", "overview": "Some overview.",
                "genres": [], "keywords": {"keywords": [], "results": []}}

    items = tmdb.fetch(FakeClient(handler), "token", movies=4, tv=1, animated=1)
    movies = [i for i in items if i.media_type == "movie"]
    assert len(movies) == 4 and all(not i.id.endswith("0") for i in movies)  # documentaries (i == 0) skipped
    assert [i.id for i in items if i.media_type == "tvShow"] == ["tmdb-tv-500"]
    assert [i.id for i in items if i.media_type == "animatedShow"] == ["tmdb-tv-901"]


def test_anilist_pages_until_limit():
    def handler(method, url, params, body):
        page = body["variables"]["page"]
        media = [{"id": page * 100 + i, "title": {"english": f"A{page}-{i}"}, "description": "Story text.",
                  "genres": ["Action"], "tags": [], "startDate": {"year": 2020}} for i in range(50)]
        return {"data": {"Page": {"pageInfo": {"hasNextPage": page < 5}, "media": media}}}

    client = FakeClient(handler)
    items = anilist.fetch(client, limit=120)
    assert len(items) == 120 and len(client.calls) == 3


def test_anilist_stops_when_no_more_pages():
    def handler(method, url, params, body):
        return {"data": {"Page": {"pageInfo": {"hasNextPage": False},
                                  "media": [{"id": 1, "title": {"english": "Only"}, "description": "Text."}]}}}
    assert len(anilist.fetch(FakeClient(handler), limit=100)) == 1


def test_igdb_gets_token_then_pages():
    def handler(method, url, params, body):
        if "oauth2/token" in url:
            return {"access_token": "abc"}
        offset = int(body.split("offset ")[1].rstrip(";"))
        if offset >= 1000:
            return []
        return [{"id": offset + i, "name": f"G{offset + i}", "summary": "Game text."} for i in range(500)]

    client = FakeClient(handler)
    items = igdb.fetch(client, "id", "secret", limit=700)
    assert len(items) == 700
    assert client.calls[0][1].endswith("oauth2/token")


def test_openlibrary_dedupes_across_subjects_and_respects_limit():
    def handler(method, url, params, body):
        if url.endswith("search.json"):
            if params["page"] > 1:
                return {"docs": []}
            return {"docs": [{"key": f"/works/OL{n}W", "title": f"Book {n}", "readinglog_count": n,
                              "subject": ["Fantasy", "Dragons"]} for n in range(1, 41)]}
        return {"description": "A long description of the book's story."}

    client = FakeClient(handler)
    items = openlibrary.fetch(client, limit=25)
    assert len(items) == 25
    assert items[0].id == "ol-OL40W"  # most shelved first
    assert len({i.id for i in items}) == 25

    fast = openlibrary.fetch(FakeClient(handler), limit=5, with_descriptions=False)
    assert len(fast) == 5 and all(i.synopsis == "" for i in fast)
