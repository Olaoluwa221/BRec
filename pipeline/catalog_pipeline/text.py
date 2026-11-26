"""Cleaning source text and building the text that gets embedded."""
from __future__ import annotations

import html
import re

from .model import RawItem

_TAG = re.compile(r"<[^>]+>")
_SOURCE_NOTE = re.compile(r"\((?:source|sources)\s*:[^)]*\)", re.IGNORECASE)
_MAL_NOTE = re.compile(r"\[written by mal rewrite\]", re.IGNORECASE)
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_WHITESPACE = re.compile(r"\s+")


def clean_text(text: str | None) -> str:
    """Strips HTML, markdown links, source notes and extra whitespace."""
    if not text:
        return ""
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
    text = _TAG.sub(" ", text)
    text = html.unescape(text)
    text = _MARKDOWN_LINK.sub(r"\1", text)
    text = _SOURCE_NOTE.sub(" ", text)
    text = _MAL_NOTE.sub(" ", text)
    # Open Library descriptions often end with a "----------" block of links.
    text = re.split(r"\s-{5,}\s", text)[0]
    return _WHITESPACE.sub(" ", text).strip()


def truncate(text: str, max_chars: int = 1200) -> str:
    """Cuts at a sentence (or word) boundary near max_chars."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    sentence_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if sentence_end > max_chars * 0.5:
        return cut[: sentence_end + 1]
    return cut.rsplit(" ", 1)[0] + "…"


def unique(values, limit: int | None = None) -> list[str]:
    """Case-insensitive de-duplication that keeps the first spelling and order."""
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        value = (value or "").strip()
        key = value.casefold()
        if value and key not in seen:
            seen.add(key)
            result.append(value)
            if limit and len(result) >= limit:
                break
    return result


def embedding_text(item: RawItem) -> str:
    """The text the model reads for this item.

    The media type and year are left out on purpose: we want a fantasy game and a
    fantasy novel to land close together, not "all games" in one corner.
    Genres and themes go first so that, if the model truncates long text,
    it drops the end of the synopsis rather than the strongest signals.
    """
    parts = [item.title.rstrip(".") + "."]
    if item.genres:
        parts.append("Genres: " + ", ".join(item.genres) + ".")
    if item.tags:
        parts.append("Themes: " + ", ".join(item.tags[:15]) + ".")
    if item.synopsis:
        parts.append(truncate(item.synopsis))
    return " ".join(parts)
