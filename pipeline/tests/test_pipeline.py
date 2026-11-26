"""Offline tests: run with `python -m pytest` from the pipeline folder."""
import json

import numpy as np
import pytest

from catalog_pipeline.build import (build_catalog, clean_items, order_by_popularity,
                                    validate_catalog, write_catalog, write_report)
from catalog_pipeline.embed import fake_embeddings, pack, reduce_dimensions, unpack
from catalog_pipeline.model import RawItem
from catalog_pipeline.sources import anilist, igdb, openlibrary, tmdb
from catalog_pipeline.text import clean_text, embedding_text, truncate


# ---------- text ----------

def test_clean_text_strips_html_entities_and_source_notes():
    raw = "A <i>young</i> wizard&#039;s tale.<br><br>(Source: Crunchyroll) [Written by MAL Rewrite]"
    assert clean_text(raw) == "A young wizard's tale."


def test_clean_text_drops_open_library_link_block():
    raw = "A heist in Ketterdam.\r\n\r\n----------\r\nAlso contained in: [Six of Crows](https://x)"
    assert clean_text(raw) == "A heist in Ketterdam."


def test_truncate_prefers_sentence_boundary():
    text = "First sentence here. " * 100
    cut = truncate(text, 100)
    assert len(cut) <= 100 and cut.endswith(".")


def test_embedding_text_leaves_out_media_type_and_year():
    item = RawItem(id="x", title="Dune", media_type="book", year=1965,
                   genres=["Science Fiction"], tags=["desert", "politics"], synopsis="Spice.")
    text = embedding_text(item)
    assert text == "Dune. Genres: Science Fiction. Themes: desert, politics. Spice."
    assert "book" not in text.lower() and "1965" not in text


def test_unknown_media_type_is_rejected():
    with pytest.raises(ValueError):
        RawItem(id="x", title="X", media_type="podcast")


# ---------- source parsers (fixtures shaped like real API responses) ----------

def test_tmdb_movie():
    item = tmdb.parse_movie({
        "id": 603, "title": "The Matrix", "release_date": "1999-03-31", "imdb_id": "tt0133093",
        "overview": "A hacker learns the truth.", "vote_count": 26000, "poster_path": "/p.jpg",
        "genres": [{"id": 28, "name": "Action"}, {"id": 878, "name": "Science Fiction"}],
        "keywords": {"keywords": [{"name": "simulated reality"}, {"name": "dystopia"}]},
    })
    assert item.id == "tmdb-movie-603" and item.year == 1999 and item.media_type == "movie"
    assert item.tags == ["simulated reality", "dystopia"]
    assert item.image == "https://image.tmdb.org/t/p/w342/p.jpg"
    assert item.external_ids == {"tmdb": "603", "imdb": "tt0133093"}


def test_tmdb_tv_uses_results_key_for_keywords():
    item = tmdb.parse_tv({
        "id": 94605, "name": "Arcane", "first_air_date": "2021-11-06", "overview": "Two sisters.",
        "genres": [{"name": "Animation"}], "keywords": {"results": [{"name": "steampunk"}]},
    }, "animatedShow")
    assert item.id == "tmdb-tv-94605" and item.media_type == "animatedShow" and item.tags == ["steampunk"]


def test_tmdb_item_without_any_text_is_skipped():
    assert tmdb.parse_movie({"id": 1, "title": "X", "overview": "", "keywords": {"keywords": []}}) is None


def anilist_media(**overrides):
    media = {
        "id": 154587, "idMal": 52991,
        "title": {"english": "Frieren: Beyond Journey's End", "romaji": "Sousou no Frieren"},
        "description": "An elf mage outlives her party.<br>(Source: Crunchyroll)",
        "genres": ["Adventure", "Drama", "Fantasy"],
        "tags": [{"name": "Elf", "rank": 95}, {"name": "Twist", "rank": 90, "isMediaSpoiler": True},
                 {"name": "Minor", "rank": 20}],
        "startDate": {"year": 2023}, "coverImage": {"large": "https://img/f.jpg"}, "popularity": 500000,
        "relations": {"edges": [{"relationType": "SEQUEL", "node": {"type": "ANIME"}}]},
    }
    media.update(overrides)
    return media


def test_anilist_media():
    item = anilist.parse_media(anilist_media())
    assert item.id == "anilist-154587" and item.title == "Frieren: Beyond Journey's End"
    assert item.tags == ["Elf"]  # spoiler and low-rank tags dropped
    assert item.synopsis == "An elf mage outlives her party."
    assert item.external_ids == {"anilist": "154587", "mal": "52991"}


def test_anilist_skips_sequels_and_falls_back_to_romaji():
    sequel = anilist_media(relations={"edges": [{"relationType": "PREQUEL", "node": {"type": "ANIME"}}]})
    assert anilist.parse_media(sequel) is None
    romaji = anilist.parse_media(anilist_media(title={"english": None, "romaji": "Sousou no Frieren"}))
    assert romaji.title == "Sousou no Frieren"


def test_igdb_game():
    item = igdb.parse_game({
        "id": 1942, "name": "The Witcher 3: Wild Hunt", "summary": "Geralt hunts monsters.",
        "first_release_date": 1431993600, "total_rating_count": 3000,
        "genres": [{"id": 12, "name": "Role-playing (RPG)"}],
        "themes": [{"id": 1, "name": "Action"}, {"id": 17, "name": "Fantasy"}],
        "keywords": [{"id": 5, "name": "monster hunting"}], "cover": {"image_id": "co1wyy"},
    })
    assert item.id == "igdb-1942" and item.year == 2015 and item.media_type == "videoGame"
    assert item.tags == ["Action", "Fantasy", "monster hunting"]
    assert item.image.endswith("/co1wyy.jpg")


def test_igdb_skips_erotic_theme():
    assert igdb.parse_game({"id": 1, "name": "X", "summary": "Y", "themes": [{"id": 42, "name": "Erotic"}]}) is None


def test_openlibrary_book_cleans_subjects_and_maps_genres():
    doc = {"key": "/works/OL27448W", "title": "The Lord of the Rings", "author_name": ["J.R.R. Tolkien"],
           "first_publish_year": 1954, "cover_i": 14625765, "readinglog_count": 9000,
           "subject": ["Fiction", "Accessible book", "Fiction, fantasy, epic", "Middle Earth (Imaginary place)",
                       "Protected DAISY", "Wizards", "nyt:paperback-books=2001-12-30"]}
    item = openlibrary.parse_book(doc, description={"type": "/type/text", "value": "Frodo's quest."}["value"])
    assert item.id == "ol-OL27448W" and item.creators == ["J.R.R. Tolkien"]
    assert item.tags == ["fantasy, epic", "Middle Earth (Imaginary place)", "Wizards"]
    assert item.genres == ["Fantasy"]
    assert item.synopsis == "Frodo's quest."


def test_openlibrary_description_can_be_string_or_object():
    assert openlibrary._description({"description": "Plain"}) == "Plain"
    assert openlibrary._description({"description": {"value": "Typed"}}) == "Typed"
    assert openlibrary._description({}) == ""


# ---------- build ----------

def sample_items():
    return [
        RawItem(id="m1", title="Space War", media_type="movie", genres=["Science Fiction"],
                tags=["spaceship", "galaxy", "empire"], synopsis="Rebels fight an empire across the galaxy.",
                popularity=100),
        RawItem(id="m2", title="Haunted Manor", media_type="movie", genres=["Horror"],
                tags=["ghost", "mansion"], synopsis="A family moves into a haunted mansion with a ghost.",
                popularity=50),
        RawItem(id="b1", title="Galaxy Empire", media_type="book", genres=["Science Fiction"],
                tags=["galaxy", "empire", "spaceship"], synopsis="An empire spans the galaxy and rebels rise.",
                creators=["A. Author"], popularity=10),
        RawItem(id="b2", title="The Ghost House", media_type="book", genres=["Horror"],
                tags=["ghost", "mansion"], synopsis="A ghost haunts an old mansion and its family.",
                popularity=20),
        RawItem(id="b2-dup", title="The Ghost House", media_type="book", genres=["Horror"],
                tags=["ghost"], synopsis="Duplicate edition of the same book, with a ghost and a mansion.",
                popularity=1),
        RawItem(id="tiny", title="X", media_type="book", synopsis="Too short."),
    ]


def test_clean_items_removes_duplicates_and_thin_items():
    ids = {i.id for i in clean_items(sample_items())}
    assert ids == {"m1", "m2", "b1", "b2"}


def test_order_interleaves_media_types_by_popularity():
    ordered = order_by_popularity(clean_items(sample_items()))
    assert [i.id for i in ordered][:2] == ["b2", "m1"]  # most popular book and most popular movie first


def test_build_writes_a_catalog_the_swift_app_can_load(tmp_path):
    items = order_by_popularity(clean_items(sample_items()))
    catalog, vectors = build_catalog(items, "fake", packed=False)
    validate_catalog(catalog)
    path = tmp_path / "Catalog.json"
    write_catalog(catalog, path)
    loaded = json.loads(path.read_text(encoding="utf-8"))

    entry = next(e for e in loaded if e["id"] == "b1")
    assert entry["mediaType"] == "book" and entry["creators"] == ["A. Author"]
    assert "year" not in entry and "facets" not in entry  # empty values are left out
    assert len(entry["embedding"]) == vectors.dimension

    # Similar content ends up close: the sci-fi movie's nearest book is the sci-fi book.
    index = {item.id: n for n, item in enumerate(items)}
    assert vectors.similarity(index["m1"], index["b1"]) > vectors.similarity(index["m1"], index["b2"])

    write_report(items, vectors, path, tmp_path / "report.md")
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Space War" in report and "run extract_facets.py" in report


def test_validate_rejects_mixed_dimensions():
    with pytest.raises(ValueError):
        validate_catalog([{"id": "a", "mediaType": "book", "embedding": [1, 0]},
                          {"id": "b", "mediaType": "book", "embedding": [1, 0, 0]}])


def test_reduce_dimensions_keeps_unit_length():
    vectors = fake_embeddings([f"word{i} other{i % 3} thing" for i in range(50)])
    reduced = reduce_dimensions(vectors, 8)
    assert reduced.shape == (50, 8)
    assert np.allclose(np.linalg.norm(reduced, axis=1), 1, atol=1e-5)


# ---------- Open Library: fiction only, English titles (from a real spot-check report) ----------

def ol_doc(title, subjects, key="/works/OL1W"):
    return {"key": key, "title": title, "subject": subjects, "readinglog_count": 10}


def test_openlibrary_drops_non_fiction_and_manuals():
    kama_sutra = ol_doc("Kamasutra", ["Sex instruction", "Love", "Early works to 1800", "Fiction"])
    art_of_war = ol_doc("The Art of War", ["Military art and science", "Strategy", "Early works to 1800"])
    no_fiction_subject = ol_doc("Some Essays", ["Philosophy", "Ethics"])
    assert openlibrary.parse_book(kama_sutra, "An ancient text.") is None
    assert openlibrary.parse_book(art_of_war, "Strategy.") is None
    assert openlibrary.parse_book(no_fiction_subject, "Essays.") is None


def test_openlibrary_keeps_novels_that_mention_war_or_cooking():
    war_novel = ol_doc("All Quiet on the Western Front", ["Fiction, war & military", "World War, 1914-1918"])
    food_novel = ol_doc("Like Water for Chocolate", ["Cookery, Mexican", "Fiction", "Love stories"])
    assert openlibrary.parse_book(war_novel, "Soldiers.") is not None
    assert openlibrary.parse_book(food_novel, "Recipes and love.") is not None


def test_openlibrary_script_checks():
    assert openlibrary.is_latin_script("L'étranger") and openlibrary.is_latin_script("Pokémon")
    assert not openlibrary.is_latin_script("Преступление и наказание")
    assert not openlibrary.is_latin_script("कामसूत्र")
    assert openlibrary.needs_english_title("L’étranger") and not openlibrary.needs_english_title("Dune")


def test_openlibrary_uses_english_edition_titles():
    editions = {
        "/works/OL1W": {"entries": [
            {"title": "Crime and Punishment", "languages": [{"key": "/languages/eng"}]},
            {"title": "Crime and Punishment", "languages": [{"key": "/languages/eng"}]},
            {"title": "Crime & Punishment", "languages": [{"key": "/languages/eng"}]},
            {"title": "Schuld und Sühne", "languages": [{"key": "/languages/ger"}]},
        ]},
        "/works/OL2W": {"entries": [{"title": "Война и мир", "languages": [{"key": "/languages/rus"}]}]},
    }

    def handler(url, params):
        if url.endswith("search.json"):
            if params["page"] > 1:
                return {"docs": []}
            return {"docs": [
                ol_doc("Преступление и наказание", ["Fiction", "Psychological fiction"], "/works/OL1W"),
                ol_doc("Война и мир", ["Fiction", "Historical fiction"], "/works/OL2W"),
            ]}
        if url.endswith("/editions.json"):
            return editions[url.split("openlibrary.org")[1].replace("/editions.json", "")]
        return {"description": "A long description of the story."}

    class Client:
        def get_json(self, url, *, params=None, **_):
            return handler(url, params or {})

    items = openlibrary.fetch(Client(), limit=10)
    assert [i.title for i in items] == ["Crime and Punishment"]  # War and Peace had no English edition listed
