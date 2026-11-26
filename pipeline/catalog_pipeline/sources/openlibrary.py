"""Books from Open Library (no key; please identify yourself with OPENLIBRARY_CONTACT).

1. For each fiction subject, take the most-shelved English works (sort=readinglog).
2. Optionally fetch each work's page for its description (slow: about 1 request
   a second, cached, so only the first run is slow).
3. Keep fiction only (no manuals, treatises or other non-fiction).
4. Works stored under a non-English title ("Преступление и наказание", "L'étranger")
   get the title of their English editions; non-Latin-script works without one are dropped.
"""
from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter

from tqdm import tqdm

from ..http import ApiClient
from ..model import RawItem
from ..text import clean_text, unique

log = logging.getLogger(__name__)

SEARCH_URL = "https://openlibrary.org/search.json"
WORK_URL = "https://openlibrary.org{key}.json"
EDITIONS_URL = "https://openlibrary.org{key}/editions.json"
COVER_URL = "https://covers.openlibrary.org/b/id/{}-M.jpg"

SUBJECTS = [
    "fantasy", "science_fiction", "romance", "mystery_and_detective_stories", "thrillers",
    "horror", "historical_fiction", "young_adult_fiction", "adventure_stories",
    "humorous_stories", "dystopias", "graphic_novels", "fiction",
]
FIELDS = "key,title,author_name,first_publish_year,subject,cover_i,readinglog_count,language"

# Open Library subjects include shelving and format labels that say nothing about the story.
_NOISE = re.compile(
    r"^(fiction|general|accessible book|protected daisy|in library|large type books|lending library|"
    r"open library staff picks|new york times (reviewed|bestseller)|nyt:.*|reading level.*|"
    r"juvenile (fiction|literature)|english (fiction|literature)|american (fiction|literature)|"
    r"translations into .*|.*\d{4}.*|long now manual for civilization|"
    r"fiction, general|literature|novel|novels|roman|ficción|spanish language materials|"
    r"textbooks|study guides|criticism and interpretation|readers|audiobooks?)$",
    re.IGNORECASE,
)

# A book must carry at least one of these in its subjects to count as fiction.
FICTION_MARKERS = ("fiction", "novel", "stories", "fantasy", "romance", "mystery", "thriller", "horror",
                   "comic", "graphic novel", "manga", "fairy tale", "fables", "legends", "suspense")
# Subjects that mark a work as non-fiction (or not something to recommend), whatever else it says.
EXCLUDE_MARKERS = ("nonfiction", "non-fiction", "sex instruction", "sex manual", "erotic literature",
                   "erotic art", "military art and science", "military strategy", "self-help",
                   "self-actualization", "personal finance", "quotations", "dictionaries", "encyclopedias")


def is_recommendable(subjects: list[str]) -> bool:
    """Fiction only: at least one fiction subject and no non-fiction or manual subjects."""
    text = " | ".join(s.casefold() for s in subjects)
    if any(marker in text for marker in EXCLUDE_MARKERS):
        return False
    return any(marker in text for marker in FICTION_MARKERS)


def is_latin_script(title: str) -> bool:
    """True if every letter is Latin (accents allowed): "L'étranger" yes, "Преступление" no."""
    return all(unicodedata.name(ch, "").startswith("LATIN") for ch in title if ch.isalpha())


def needs_english_title(title: str) -> bool:
    """Titles with letters outside plain English are often the original-language title."""
    return any(ch.isalpha() and ord(ch) > 127 for ch in title)


def english_title(client: ApiClient, work_key: str) -> str | None:
    """The most common title among the work's English editions, if it has any."""
    data = client.get_json(EDITIONS_URL.format(key=work_key), params={"limit": 100}) or {}
    titles = [
        (entry.get("title") or "").strip()
        for entry in data.get("entries") or []
        if any((lang or {}).get("key") == "/languages/eng" for lang in entry.get("languages") or [])
    ]
    titles = [t for t in titles if t and is_latin_script(t)]
    return Counter(titles).most_common(1)[0][0] if titles else None


# Maps subject keywords to the genre names shown in the app.
GENRE_KEYWORDS = {
    "Fantasy": ("fantasy", "magic", "wizards", "dragons"),
    "Science Fiction": ("science fiction", "space", "dystopia", "time travel", "robots"),
    "Romance": ("romance", "love stories"),
    "Mystery": ("mystery", "detective", "crime"),
    "Thriller": ("thriller", "suspense", "spy"),
    "Horror": ("horror", "ghost", "vampire", "supernatural"),
    "Historical Fiction": ("historical fiction", "history"),
    "Young Adult": ("young adult",),
    "Adventure": ("adventure",),
    "Humor": ("humor", "humorous", "comedy"),
    "Graphic Novel": ("graphic novel", "comic", "manga"),
    "Literary Fiction": ("literary", "domestic fiction", "psychological fiction"),
}


def fetch(client: ApiClient, limit: int, with_descriptions: bool = True) -> list[RawItem]:
    per_subject = math.ceil(limit / len(SUBJECTS) * 1.5)  # overfetch; subjects overlap
    docs: dict[str, dict] = {}
    for subject in tqdm(SUBJECTS, desc="Open Library subjects"):
        fetched = 0
        page = 1
        while fetched < per_subject:
            data = client.get_json(SEARCH_URL, params={
                "q": f"subject_key:{subject} language:eng",
                "sort": "readinglog", "fields": FIELDS, "limit": 100, "page": page,
            })
            batch = (data or {}).get("docs") or []
            if not batch:
                break
            for doc in batch:
                if doc.get("key") and doc.get("title"):
                    docs.setdefault(doc["key"], doc)
            fetched += len(batch)
            page += 1

    ranked = sorted(docs.values(), key=lambda d: -(d.get("readinglog_count") or 0))
    items: list[RawItem] = []
    progress = tqdm(total=limit, desc="Open Library books")
    for doc in ranked:
        description = ""
        work_subjects: list[str] = []
        if with_descriptions:
            work = client.get_json(WORK_URL.format(key=doc["key"])) or {}
            description = _description(work)
            work_subjects = work.get("subjects") or []
        if needs_english_title(doc["title"]):
            doc = {**doc, "title": english_title(client, doc["key"]) or doc["title"]}
        item = parse_book(doc, description, work_subjects)
        if item:
            items.append(item)
            progress.update(1)
            if len(items) >= limit:
                break
    progress.close()
    return items


def parse_book(doc: dict, description: str = "", extra_subjects: list[str] | None = None) -> RawItem | None:
    raw_subjects = (doc.get("subject") or []) + (extra_subjects or [])
    if not is_recommendable(raw_subjects):
        return None  # non-fiction, manuals and the like
    if not is_latin_script(doc["title"]):
        return None  # no English title found for a non-Latin-script work
    subjects = clean_subjects(raw_subjects)
    synopsis = clean_text(description)
    if not subjects and not synopsis:
        return None
    work_id = doc["key"].rsplit("/", 1)[-1]
    return RawItem(
        id=f"ol-{work_id}",
        title=doc["title"],
        media_type="book",
        year=doc.get("first_publish_year"),
        genres=book_genres(subjects),
        tags=subjects[:15],
        synopsis=synopsis,
        creators=unique(doc.get("author_name") or [], limit=3),
        image=COVER_URL.format(doc["cover_i"]) if doc.get("cover_i") else None,
        popularity=float(doc.get("readinglog_count") or 0),
        external_ids={"openlibrary": work_id},
    )


def clean_subjects(subjects: list[str]) -> list[str]:
    cleaned = []
    for subject in subjects:
        subject = (subject or "").strip().strip(".")
        # "Fiction, fantasy, epic" -> "fantasy, epic"
        subject = re.sub(r"^fiction,\s*", "", subject, flags=re.IGNORECASE)
        if subject and len(subject) <= 60 and not _NOISE.match(subject):
            cleaned.append(subject)
    return unique(cleaned)


def book_genres(subjects: list[str]) -> list[str]:
    text = " | ".join(subjects).casefold()
    return [genre for genre, keywords in GENRE_KEYWORDS.items() if any(k in text for k in keywords)]


def _description(work: dict) -> str:
    description = work.get("description")
    if isinstance(description, dict):
        description = description.get("value")
    return description or ""
