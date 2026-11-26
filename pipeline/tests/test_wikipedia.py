"""Wikipedia plot step, offline."""
import json

from catalog_pipeline.model import RawItem
from catalog_pipeline.wikipedia import (WikiText, fetch_all, load_wikipedia, read_article, search_article,
                                        sparql_query, split_sections)

ARTICLE = """Arcane is an American adult animated steampunk action-adventure television series.

== Premise ==
Set in the utopian city of Piltover and the oppressed underground of Zaun, the story follows sisters Vi and Jinx.

== Production ==
Development began in 2015.

=== Animation ===
Fortiche animated the series.

== Themes ==
Critics noted themes of class conflict and family.

== Reception ==
Acclaimed.
"""


def test_split_sections_keeps_subsections_inside_their_parent():
    lead, sections = split_sections(ARTICLE)
    assert lead.startswith("Arcane is an American adult animated")
    titles = [(level, title) for level, title, _ in sections]
    assert titles == [(2, "Premise"), (2, "Production"), (3, "Animation"), (2, "Themes"), (2, "Reception")]
    production = next(body for _, title, body in sections if title == "Production")
    assert "Fortiche" in production and "==" not in production


def test_read_article_finds_plot_and_themes():
    lead, plot, themes = read_article(ARTICLE)
    assert plot.startswith("Set in the utopian city of Piltover")
    assert themes == "Critics noted themes of class conflict and family."


def test_plot_heading_priority_and_fallback():
    text = "Lead.\n\n== Story ==\nThe story.\n\n== Plot ==\nThe plot.\n"
    assert read_article(text)[1] == "The plot."           # "Plot" beats "Story"
    text = "Lead.\n\n== Plot of the first season ==\nSeason plot.\n"
    assert read_article(text)[1] == "Season plot."        # contains "plot"


def test_disambiguation_pages_are_rejected():
    assert read_article("It may refer to:\n\nIt (novel), a 1986 novel\nIt (2017 film)") is None


def test_context_puts_plot_first_and_respects_the_budget():
    entry = WikiText("x", "X", "wikidata", lead="Intro. " * 100, plot="Plot sentence. " * 300, themes="Themes. " * 100)
    context = entry.context(1800)
    assert len(context) <= 1900
    assert "Plot: Plot sentence." in context and "Themes: Themes." in context
    assert WikiText("y").context() == ""
    assert WikiText("z", lead="Only an intro.").context() == "Only an intro."


def test_sparql_queries():
    direct = sparql_query("P4947", False, ["603", "27205"])
    assert 'VALUES ?value { "603" "27205" }' in direct and "?item wdt:P4947 ?value ." in direct
    assert "<https://en.wikipedia.org/>" in direct
    igdb = sparql_query("P9043", True, ["1942"])
    assert "?item p:P5794 ?statement . ?statement pq:P9043 ?value ." in igdb


class FakeWiki:
    """Answers Wikidata, Wikipedia search and Wikipedia extract requests from dictionaries."""

    def __init__(self, sparql=None, search=None, articles=None):
        self.sparql, self.search, self.articles = sparql or {}, search or {}, articles or {}
        self.calls = []

    def get_json(self, url, *, params=None, headers=None, **_):
        self.calls.append((url, params))
        if "wikidata" in url:
            rows = [{"value": {"value": v}, "article": {"value": f"https://en.wikipedia.org/wiki/{a.replace(' ', '_')}"}}
                    for v, a in self.sparql.items() if f'"{v}"' in params["query"]]
            return {"results": {"bindings": rows}}
        if params.get("list") == "search":
            results = []
            for hit in self.search.get(params["srsearch"], []):
                results.append(hit if isinstance(hit, dict) else {"title": hit})
            return {"query": {"search": results}}
        title = params["titles"]
        if title in self.articles:
            return {"query": {"pages": [{"title": title, "extract": self.articles[title]}]}}
        return {"query": {"pages": [{"title": title, "missing": True}]}}


def raw(id, media_type, title, year=None, **ids):
    return RawItem(id=id, title=title, media_type=media_type, year=year, external_ids=ids)


def article(lead, plot=None, heading="Plot"):
    return lead + (f"\n\n== {heading} ==\n{plot}\n" if plot else "\n\n== Production ==\nMade.\n")


# ---------- cases taken from a real trial run ----------

def test_anime_season_page_takes_the_plot_from_the_parent_article(tmp_path):
    item = raw("anilist-101922", "anime", "Demon Slayer: Kimetsu no Yaiba", anilist="101922")
    wiki = FakeWiki(sparql={"101922": "Demon Slayer: Kimetsu no Yaiba season 1"}, articles={
        "Demon Slayer: Kimetsu no Yaiba season 1": article("The first season of the anime television series."),
        "Demon Slayer: Kimetsu no Yaiba": article("Demon Slayer is a Japanese manga series.",
                                                  "Tanjiro becomes a demon slayer after his family is slaughtered."),
    })
    entry = fetch_all(wiki, [item], tmp_path / "w.jsonl")[item.id]
    assert entry.article == "Demon Slayer: Kimetsu no Yaiba season 1" and entry.found_by == "wikidata"
    assert entry.lead == "The first season of the anime television series."
    assert entry.plot.startswith("Tanjiro") and entry.plot_from == "Demon Slayer: Kimetsu no Yaiba"


def test_anime_adaptation_page_falls_back_to_the_manga_article(tmp_path):
    item = raw("anilist-1535", "anime", "Death Note", anilist="1535")
    wiki = FakeWiki(sparql={"1535": "Death Note (2006 TV series)"}, articles={
        "Death Note (2006 TV series)": article("Death Note is a Japanese anime television series."),
        "Death Note": article("Death Note is a Japanese manga series.", "Light Yagami finds a notebook."),
    })
    assert fetch_all(wiki, [item], tmp_path / "w.jsonl")[item.id].plot == "Light Yagami finds a notebook."


def test_tv_show_without_plot_section_keeps_its_intro_and_does_not_guess_a_parent(tmp_path):
    item = raw("tmdb-tv-66732", "tvShow", "Stranger Things", tmdb="66732")
    wiki = FakeWiki(sparql={"66732": "Stranger Things"},
                    articles={"Stranger Things": article("Stranger Things is an American television series.")})
    entry = fetch_all(wiki, [item], tmp_path / "w.jsonl")[item.id]
    assert entry.lead.startswith("Stranger Things is") and entry.plot == "" and entry.plot_from is None
    assert entry.context() == "Stranger Things is an American television series."


def test_subtitle_variant_finds_the_article(tmp_path):
    item = raw("anilist-154587", "anime", "Frieren: Beyond Journey\u2019s End", 2023)
    wiki = FakeWiki(search={"Frieren: Beyond Journey\u2019s End anime 2023": ["Frieren", "List of Frieren episodes"]},
                    articles={"Frieren": article("Frieren: Beyond Journey's End is a Japanese manga series.",
                                                 "An elf mage outlives her party.")})
    entry = fetch_all(wiki, [item], tmp_path / "w.jsonl")[item.id]
    assert entry.article == "Frieren" and entry.found_by == "title"


def test_redirect_titles_count_as_matches():
    from catalog_pipeline.wikipedia import search_article
    item = raw("ol-OL1W", "book", "The Cruel Prince", 2018)
    wiki = FakeWiki(search={"The Cruel Prince novel 2018": [{"title": "The Folk of the Air", "redirecttitle": "The Cruel Prince"}]},
                    articles={"The Folk of the Air": article("The Folk of the Air is a young adult fantasy book series.",
                                                             "Jude lives in Faerie.")})
    assert search_article(wiki, item) == "The Folk of the Air"


def test_right_kind_of_work_is_required():
    from catalog_pipeline.wikipedia import search_article
    # The book "November 9" must not pick up the article about the date.
    wiki = FakeWiki(articles={"November 9": "November 9 is the 313th day of the year in the Gregorian calendar."})
    assert search_article(wiki, raw("ol-2", "book", "November 9", 2015)) is None
    # The book "It" gets the novel, found by the exact-name guess before any search.
    wiki = FakeWiki(articles={"It (novel)": article("It is a 1986 horror novel by Stephen King.", "Seven children.")})
    assert search_article(wiki, raw("ol-3", "book", "It", 1986)) == "It (novel)"


def test_title_variants():
    from catalog_pipeline.wikipedia import title_variants
    assert title_variants("Parasyte -the maxim-")[-1] == "Parasyte"
    assert "Future Diary" in title_variants("The Future Diary")
    assert "The Adventures of Sherlock Holmes" in title_variants("The Adventures of Sherlock Holmes [12 stories]")
    assert title_variants("Dune") == ["Dune"]


def test_anime_is_looked_up_by_anilist_then_myanimelist():
    from catalog_pipeline.wikipedia import _wikidata_keys
    keys = _wikidata_keys(raw("anilist-1", "anime", "X", anilist="1", mal="2"))
    assert [k[0] for k in keys] == ["P8729", "P4086"]


def test_fetch_all_resumes_and_redoes_older_versions(tmp_path):
    out = tmp_path / "w.jsonl"
    out.write_text(json.dumps({"id": "old", "article": "Old", "found_by": "search", "lead": "x", "plot": "",
                               "themes": ""}) + "\n", encoding="utf-8")
    assert load_wikipedia(out) == {}  # written by the earlier rules: looked up again
    item = raw("tmdb-movie-1", "movie", "A Film", tmdb="1")
    wiki = FakeWiki(sparql={"1": "A Film"}, articles={"A Film": article("A Film is a 2001 film.", "Things happen.")})
    fetch_all(wiki, [item], out)
    calls = len(wiki.calls)
    fetch_all(wiki, [item], out)
    assert len(wiki.calls) == calls
