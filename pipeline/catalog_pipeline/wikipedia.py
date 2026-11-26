"""Plot summaries from English Wikipedia, as the text facets are written from.

Finding the right article:
1. Wikidata: look up each item's source ID (TMDB, AniList or MyAnimeList, IGDB,
   Open Library) and follow it to its English Wikipedia article. Exact, no guessing.
2. Otherwise, by title: first an exact-name guess ("Title (novel)"), then a Wikipedia search
   (redirects count), then the bare title, also trying variants without a subtitle or a
   leading "The". A title match is only accepted if the article isn't a disambiguation page
   and its opening describes the right kind of work (a book's must mention a novel or book...).
3. Season and adaptation pages ("Demon Slayer season 1", "Death Note (2006 TV series)")
   usually have no plot section; then the plot comes from the parent article.

From the article we keep the opening paragraph, the plot section (Plot, Synopsis,
Premise, Story...) and any themes section. Everything is cached and saved as it goes.
Long-running TV shows often have no plot section at all (the story is told per season);
their opening paragraph is used instead.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote

from tqdm import tqdm

from .http import ApiClient
from .model import RawItem
from .text import truncate

log = logging.getLogger(__name__)

SPARQL_URL = "https://query.wikidata.org/sparql"
WIKI_API = "https://en.wikipedia.org/w/api.php"

# Bump when lookup rules change, so earlier results are looked up again.
WIKI_VERSION = 2

# Which Wikidata property holds each source's ID.
TMDB_MOVIE, TMDB_TV, ANILIST, MYANIMELIST, OPEN_LIBRARY = "P4947", "P4983", "P8729", "P4086", "P648"
IGDB_GAME, IGDB_NUMERIC = "P5794", "P9043"  # the numeric IGDB id is a qualifier on P5794

SEARCH_HINTS = {"movie": "film", "tvShow": "television series", "anime": "anime",
                "animatedShow": "animated series", "videoGame": "video game", "book": "novel"}
# Exact-name guesses tried before searching: "Title (novel)" and so on.
TITLE_SUFFIXES = {"movie": ("film",), "tvShow": ("TV series",), "anime": ("manga",),
                  "animatedShow": ("TV series",), "videoGame": ("video game",), "book": ("novel",)}
# A title-matched article must mention one of these early on to count as the right kind of work.
KIND_WORDS = {
    "movie": ("film", "movie"),
    "tvShow": ("television", "series", "sitcom", "show"),
    "animatedShow": ("animated", "television", "series", "cartoon"),
    "anime": ("anime", "manga", "light novel", "series"),
    "videoGame": ("video game", "game"),
    "book": ("novel", "book", "novella", "stories", "story", "series"),
}
_SEASON_PAGE = re.compile(r"^(.*?)\s+season\s+\d+$", re.IGNORECASE)
_ADAPTATION_PAGE = re.compile(r"^(.*?)\s+\((?:\d{4}\s+)?(?:TV series|television series|anime|anime series|film)\)$",
                              re.IGNORECASE)

PLOT_TITLES = ("plot", "plot summary", "synopsis", "premise", "story", "storyline", "summary",
               "plot overview", "narrative", "setting and plot", "premise and plot")
PLOT_WORDS = ("plot", "synopsis", "premise", "story")
THEME_WORDS = ("theme", "motif", "analysis")

_HEADING = re.compile(r"^(={2,6})\s*(.+?)\s*\1\s*$", re.MULTILINE)
_WS = re.compile(r"\s+")


@dataclass
class WikiText:
    id: str
    article: str | None = None   # Wikipedia article title, None if not found
    found_by: str | None = None  # "wikidata" or "title"
    lead: str = ""
    plot: str = ""
    themes: str = ""
    plot_from: str | None = None  # parent article the plot came from, if not `article`
    version: int = WIKI_VERSION

    def context(self, max_chars: int = 1800) -> str:
        """The text the LLM gets: plot first, with a little lead and themes around it."""
        if not (self.plot or self.lead):
            return ""
        lead_budget = 300 if self.plot else max_chars
        themes_budget = 300 if self.themes else 0
        lead = truncate(self.lead, lead_budget)
        themes = truncate(self.themes, themes_budget) if themes_budget else ""
        plot_budget = max(max_chars - len(lead) - len(themes), 0)
        parts = [lead]
        if self.plot and plot_budget:
            parts.append("Plot: " + truncate(self.plot, plot_budget))
        if themes:
            parts.append("Themes: " + themes)
        return "\n".join(p for p in parts if p)


# ---------- finding articles ----------

def wikidata_articles(client: ApiClient, items: list[RawItem], batch: int = 100) -> dict[str, str]:
    """{item id: English Wikipedia article title} for items Wikidata can map by ID."""
    groups: dict[tuple[str, bool], dict[str, str]] = {}  # (property, is_qualifier) -> {source id: item id}
    for item in items:
        for prop, qualifier, value in _wikidata_keys(item):
            groups.setdefault((prop, qualifier), {})[value] = item.id

    found: dict[str, str] = {}
    for (prop, qualifier), values in groups.items():  # first key per item wins (AniList before MyAnimeList)
        value_list = list(values)
        for start in tqdm(range(0, len(value_list), batch), desc=f"Wikidata {prop}", leave=False):
            chunk = value_list[start:start + batch]
            for value, article in _sparql(client, prop, qualifier, chunk).items():
                found.setdefault(values[value], article)
    return found


def _wikidata_keys(item: RawItem) -> list[tuple[str, bool, str]]:
    ids, kind = item.external_ids, item.media_type
    keys = []
    if kind == "movie" and ids.get("tmdb"):
        keys.append((TMDB_MOVIE, False, ids["tmdb"]))
    if kind in ("tvShow", "animatedShow") and ids.get("tmdb"):
        keys.append((TMDB_TV, False, ids["tmdb"]))
    if kind == "anime" and ids.get("anilist"):
        keys.append((ANILIST, False, ids["anilist"]))
    if kind == "anime" and ids.get("mal"):
        keys.append((MYANIMELIST, False, ids["mal"]))
    if kind == "videoGame" and ids.get("igdb"):
        keys.append((IGDB_NUMERIC, True, ids["igdb"]))
    if kind == "book" and ids.get("openlibrary"):
        keys.append((OPEN_LIBRARY, False, ids["openlibrary"]))
    return keys


def sparql_query(prop: str, qualifier: bool, values: list[str]) -> str:
    quoted = " ".join(json.dumps(v) for v in values)
    match = (f"?item p:{IGDB_GAME} ?statement . ?statement pq:{prop} ?value ." if qualifier
             else f"?item wdt:{prop} ?value .")
    return (f"SELECT ?value ?article WHERE {{ VALUES ?value {{ {quoted} }} {match} "
            "?article schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> . }")


def _sparql(client: ApiClient, prop: str, qualifier: bool, values: list[str]) -> dict[str, str]:
    data = client.get_json(SPARQL_URL, params={"query": sparql_query(prop, qualifier, values), "format": "json"},
                           headers={"Accept": "application/sparql-results+json"}) or {}
    result: dict[str, str] = {}
    for row in (data.get("results") or {}).get("bindings") or []:
        value = (row.get("value") or {}).get("value")
        url = (row.get("article") or {}).get("value", "")
        if value and "/wiki/" in url:
            result.setdefault(value, unquote(url.rsplit("/wiki/", 1)[1]).replace("_", " "))
    return result


def title_variants(title: str) -> list[str]:
    """The title plus versions without a subtitle, bracketed notes or a leading "The"."""
    base = title.replace("\u2019", "'").replace("\u2018", "'").strip()
    variants = [base]
    stripped = re.sub(r"\s*[\[(][^\])]*[\])]", "", base).strip()
    variants.append(stripped)
    for separator in (":", " - ", " -", " \u2013 "):
        if separator in stripped:
            head = stripped.split(separator, 1)[0].strip()
            if len(head) >= 3:
                variants.append(head)
    for variant in list(variants):
        if variant.lower().startswith("the "):
            variants.append(variant[4:])
    seen, result = set(), []
    for variant in variants:
        if variant and _norm(variant) not in seen:
            seen.add(_norm(variant))
            result.append(variant)
    return result


def search_candidates(client: ApiClient, item: RawItem, variants: list[str]) -> list[str]:
    """Search results whose title (or the redirect that led to them) matches a title variant."""
    hint = SEARCH_HINTS[item.media_type]
    query = f"{item.title} {hint}" + (f" {item.year}" if item.year else "")
    data = client.get_json(WIKI_API, params={"action": "query", "list": "search", "srsearch": query,
                                             "srlimit": 8, "srprop": "redirecttitle", "format": "json",
                                             "formatversion": 2}) or {}
    wanted = {_norm(v) for v in variants}
    matches = []
    for result in (data.get("query") or {}).get("search") or []:
        title = result.get("title") or ""
        redirect = result.get("redirecttitle") or ""
        if _norm(_base_title(title)) in wanted or (redirect and _norm(_base_title(redirect)) in wanted):
            matches.append(title)
    # Prefer pages whose "(...)" suffix names the right kind of work, or the year.
    hint_words = set(hint.split())

    def fits(title: str) -> bool:
        suffix = title[len(_base_title(title)):].casefold()
        return any(w in suffix for w in hint_words) or bool(item.year and str(item.year) in suffix)
    return sorted(matches, key=lambda t: not fits(t))


def lead_matches_kind(lead: str, media_type: str) -> bool:
    opening = lead[:600].casefold()
    return any(word in opening for word in KIND_WORDS[media_type])


def find_by_title(client: ApiClient, item: RawItem) -> tuple[str | None, tuple[str, str, str] | None]:
    """(article title, (lead, plot, themes)) for the first candidate that is the right kind of work."""
    variants = title_variants(item.title)
    guesses = [f"{variants[0]} ({suffix})" for suffix in TITLE_SUFFIXES[item.media_type]]
    guesses += search_candidates(client, item, variants)
    guesses += variants
    tried: set[str] = set()
    for title in guesses:
        if title in tried:
            continue
        tried.add(title)
        text = fetch_article(client, title)
        parsed = read_article(text) if text else None
        if parsed and (parsed[0] or parsed[1]) and lead_matches_kind(parsed[0], item.media_type):
            return title, parsed
    return None, None


def search_article(client: ApiClient, item: RawItem) -> str | None:
    """The article a title search finds for this item (see find_by_title)."""
    return find_by_title(client, item)[0]


def parent_article(title: str, media_type: str) -> str | None:
    """"X season 1" -> "X"; for anime also "X (2006 TV series)" -> "X" (usually the manga page)."""
    match = _SEASON_PAGE.match(title)
    if match:
        return match.group(1)
    if media_type == "anime":
        match = _ADAPTATION_PAGE.match(title)
        if match:
            return match.group(1)
    return None


def _base_title(title: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", title)


def _norm(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()


# ---------- reading articles ----------

def fetch_article(client: ApiClient, title: str) -> str:
    data = client.get_json(WIKI_API, params={"action": "query", "prop": "extracts", "explaintext": 1,
                                             "exsectionformat": "wiki", "redirects": 1, "titles": title,
                                             "format": "json", "formatversion": 2}) or {}
    pages = (data.get("query") or {}).get("pages") or []
    return (pages[0].get("extract") or "") if pages and not pages[0].get("missing") else ""


def split_sections(text: str) -> tuple[str, list[tuple[int, str, str]]]:
    """Plain-text article -> (lead, [(level, heading, body including subsections)])."""
    headings = list(_HEADING.finditer(text))
    lead = text[: headings[0].start()] if headings else text
    sections = []
    for n, match in enumerate(headings):
        level = len(match.group(1))
        end = len(text)
        for later in headings[n + 1:]:
            if len(later.group(1)) <= level:
                end = later.start()
                break
        body = _HEADING.sub(" ", text[match.end():end])
        sections.append((level, match.group(2).strip(), _clean(body)))
    return _clean(lead), sections


def read_article(text: str) -> tuple[str, str, str] | None:
    """(lead, plot, themes) from an article's text, or None for disambiguation pages."""
    lead, sections = split_sections(text)
    if re.search(r"\bmay (also )?refer to\b", lead[:400], re.IGNORECASE):
        return None
    plot = ""
    for wanted in PLOT_TITLES:  # exact names first, in priority order
        plot = next((body for _, heading, body in sections if heading.casefold() == wanted and body), "")
        if plot:
            break
    if not plot:
        plot = next((body for _, heading, body in sections
                     if any(w in heading.casefold() for w in PLOT_WORDS) and body), "")
    themes = next((body for _, heading, body in sections
                   if any(w in heading.casefold() for w in THEME_WORDS) and body), "")
    return lead, plot, themes


def _clean(text: str) -> str:
    return _WS.sub(" ", text).strip()


# ---------- running it ----------

def fetch_all(client: ApiClient, items: list[RawItem], out_path: Path, use_search: bool = True) -> dict[str, WikiText]:
    """Finds and reads an article for every item not already in out_path (appending as it goes)."""
    done = load_wikipedia(out_path)
    todo = [item for item in items if item.id not in done]
    log.info("%d items already looked up, %d to go", len(done), len(todo))
    if not todo:
        return done
    by_wikidata = wikidata_articles(client, todo)
    log.info("Wikidata matched %d of %d items to an article", len(by_wikidata), len(todo))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("a", encoding="utf-8") as out:
        for item in tqdm(todo, desc="Wikipedia"):
            entry = lookup(client, item, by_wikidata.get(item.id), use_search)
            done[item.id] = entry
            out.write(json.dumps(asdict(entry), ensure_ascii=False) + "\n")
            out.flush()
    return done


def lookup(client: ApiClient, item: RawItem, wikidata_title: str | None, use_search: bool = True) -> WikiText:
    title, parsed, found_by = None, None, None
    if wikidata_title:
        text = fetch_article(client, wikidata_title)
        parsed = read_article(text) if text else None
        if parsed and (parsed[0] or parsed[1]):
            title, found_by = wikidata_title, "wikidata"
    if not title and use_search:
        title, parsed = find_by_title(client, item)
        found_by = "title" if title else None
    if not title or not parsed:
        return WikiText(id=item.id)
    lead, plot, themes = parsed
    plot_from = None
    if not plot:
        parent = parent_article(title, item.media_type)
        if parent:
            parent_text = fetch_article(client, parent)
            parent_parsed = read_article(parent_text) if parent_text else None
            if parent_parsed and parent_parsed[1]:
                plot, plot_from = parent_parsed[1], parent
                themes = themes or parent_parsed[2]
    return WikiText(item.id, title, found_by, lead, plot, themes, plot_from)


def load_wikipedia(path: Path) -> dict[str, WikiText]:
    """Lookups from the current rules only; older lines are ignored (and looked up again)."""
    entries: dict[str, WikiText] = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    if row.get("version") == WIKI_VERSION:
                        entries[row["id"]] = WikiText(**row)
    return entries
