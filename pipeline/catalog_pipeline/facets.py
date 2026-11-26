"""Facet extraction: an LLM describes every item, books included, along the same
six facets in medium-neutral words, so a game, a show and a novel with the same
feel get similar descriptions. Each facet is embedded separately later.

Providers (all ask for strict JSON matching the same schema):
- groq   (default, free tier): OpenAI-compatible API, rotates between free models
          when one runs out of its daily quota.
- ollama (free, local): a model running on your own PC, no limits.
- claude (paid): the Claude API.

Several items are described per request, which saves a lot of tokens on Groq's
free tier. Every response is cached and results are appended as they arrive,
so a stopped run simply carries on next time.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

from tqdm import tqdm

from .http import ApiClient, ApiError, RateLimited
from .model import RawItem
from .text import truncate

log = logging.getLogger(__name__)

# Must match the Swift Facet raw values in BookCore.
FACETS = ("tone", "themes", "setting", "characters", "story", "audience")

FACET_GUIDE = {
    "tone": "mood and emotional feel (e.g. dark, whimsical, bittersweet, tense, cozy)",
    "themes": "central ideas and questions (e.g. found family, cost of ambition, grief, identity)",
    "setting": "world, era and place (e.g. medieval fantasy kingdom, near-future megacity, small-town present day)",
    "characters": "protagonist types and key relationships (e.g. reluctant chosen one, rival siblings, morally grey mercenary)",
    "story": "premise, plot shape and pacing (e.g. slow-burn mystery, episodic road trip, heist, coming-of-age journey)",
    "audience": "intended audience and content intensity (e.g. adult with graphic violence, all ages and gentle, young adult)",
}

# Bump when the prompt or inputs change, so older facets are redone instead of mixed in.
FACETS_VERSION = 2

SYSTEM_PROMPT = (
    "You describe stories for a cross-media recommendation engine that matches people's favorite "
    "movies, shows, anime and games to books. Base every facet ONLY on the text given for each work. "
    "Do not use your own knowledge of the work, even if you recognize the title. Describe each work in "
    "medium-neutral language, so that a video game, a TV show and a novel with the same feel get similar "
    "descriptions. Never mention the medium, gameplay mechanics, platforms, actors, animation or art "
    "style, authors, studios or release details. Avoid spoilers. Each facet is a comma-separated list of "
    "short phrases, at most 20 words, not full sentences. If the text gives no clue for a facet, write "
    "\"unspecified\". Use plain ASCII punctuation only: ordinary hyphens, apostrophes and quotes."
    "\n\nFacets:\n"
    + "\n".join(f"- {facet}: {guide}" for facet, guide in FACET_GUIDE.items())
)

_ENTRY = {
    "type": "object",
    "properties": {"id": {"type": "string"}, **{facet: {"type": "string"} for facet in FACETS}},
    "required": ["id", *FACETS],
    "additionalProperties": False,
}
SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": _ENTRY}},
    "required": ["items"],
    "additionalProperties": False,
}

KIND_NAMES = {"movie": "movie", "tvShow": "TV series", "anime": "anime series",
              "animatedShow": "animated series", "videoGame": "video game", "book": "book"}

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELS = ("openai/gpt-oss-120b", "qwen/qwen3.8-27b", "openai/gpt-oss-20b")  # strict JSON on the free tier
OLLAMA_URL = "http://localhost:11434/api/chat"
OLLAMA_MODEL = "qwen3:8b"
CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE_MODEL = "claude-haiku-5-5"


class AllModelsExhausted(RuntimeError):
    """Every model hit its daily quota. Rerun later; finished items are kept."""


# ---------- prompt and parsing ----------

def describe_item(item: RawItem, context: str | None = None, synopsis_chars: int = 900) -> str:
    """One work as shown to the model: Wikipedia text when we have it, otherwise the
    description, genres and tags from the source."""
    lines = [f"id: {item.id}",
             f"Title: {item.title}",
             f"Kind: {KIND_NAMES[item.media_type]}" + (f" ({item.year})" if item.year else "")]
    if context:
        lines.append("Text (from Wikipedia): " + context)
        return "\n".join(lines)
    if item.genres:
        lines.append("Genres: " + ", ".join(item.genres))
    if item.tags:
        lines.append("Tags: " + ", ".join(item.tags[:12]))
    if item.synopsis:
        lines.append("Text (from the catalog source): " + truncate(item.synopsis, synopsis_chars))
    return "\n".join(lines)


def batch_prompt(items: list[RawItem], contexts: dict[str, str] | None = None) -> str:
    contexts = contexts or {}
    works = "\n\n".join(f"[{n}]\n{describe_item(item, contexts.get(item.id))}" for n, item in enumerate(items, 1))
    return (f"Describe these {len(items)} works using only the text given for each. Return an object whose "
            f"\"items\" array has one entry per work, in the same order, each with the work's id and all six "
            f"facets.\n\n{works}")


# Unicode punctuation some models love (gpt-oss writes U+2011 non-breaking hyphens) -> plain ASCII.
_PLAIN = str.maketrans({
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
    "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u2018": "'", "\u2019": "'",
    "\u201c": '"', "\u201d": '"',
})
_NO_INFO = {"unspecified", "unknown", "none", "n/a", "na", "not specified", "not mentioned", "-"}


def plain(text: str) -> str:
    """ASCII punctuation, single spaces, and "" for answers like "unspecified"."""
    text = " ".join(text.translate(_PLAIN).split())
    return "" if text.casefold().strip(" .") in _NO_INFO else text


def parse_items(text: str | None, items: list[RawItem]) -> dict[str, dict]:
    """JSON text -> {item id: facets} for the requested items that came back usable."""
    if not text:
        return {}
    try:
        entries = json.loads(text).get("items") or []
    except (json.JSONDecodeError, AttributeError):
        entries = salvage_entries(text)  # broken or cut-off JSON: keep the complete entries
    return entries_to_facets(entries, items)


def salvage_entries(text: str) -> list[dict]:
    """Pulls every complete {...} entry out of an "items" array, even if the JSON
    around them is broken or cut off (as in Groq's failed_generation)."""
    start = text.find("[", text.find('"items"'))
    if start < 0:
        return []
    decoder = json.JSONDecoder()
    entries: list[dict] = []
    position = start + 1
    while position < len(text):
        while position < len(text) and text[position] in " \t\r\n,":
            position += 1
        if position >= len(text) or text[position] != "{":
            break
        try:
            entry, position = decoder.raw_decode(text, position)
        except json.JSONDecodeError:
            break
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def entries_to_facets(entries: list, items: list[RawItem]) -> dict[str, dict]:
    wanted = {item.id for item in items}
    results: dict[str, dict] = {}
    for position, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        item_id = entry.get("id")
        if item_id not in wanted and position < len(items):
            item_id = items[position].id  # model garbled the id; trust the order
        facets = {f: plain(str(entry.get(f) or "")) for f in FACETS}
        if item_id in wanted and any(facets.values()):
            results[item_id] = facets
    return results


def failed_generation(error: ApiError) -> str | None:
    """Groq's json_validate_failed errors include what the model wrote."""
    try:
        details = json.loads(error.body).get("error") or {}
    except (json.JSONDecodeError, AttributeError):
        return None
    if details.get("code") != "json_validate_failed":
        return None
    return details.get("failed_generation") or ""


# ---------- providers ----------

class Extractor:
    """Describes a batch of items. Subclasses send the request for one provider/model."""

    def __init__(self, models: tuple[str, ...]):
        self.models = list(models)
        self.contexts: dict[str, str] = {}  # item id -> Wikipedia text, set by the caller
        self._exhausted: set[str] = set()
        self._lock = threading.Lock()

    def __call__(self, items: list[RawItem]) -> dict[str, dict]:
        results = self._attempt(items)
        missing = [item for item in items if item.id not in results]
        if missing and len(items) > 1:
            # Whatever a batch didn't deliver gets one more chance, one item per request.
            log.info("Batch starting %s: %d of %d usable, retrying the rest one by one",
                     items[0].id, len(results), len(items))
            for number, item in enumerate(missing, 1):
                log.info("  retry %d of %d: %s", number, len(missing), item.title)
                try:
                    results.update(self._attempt([item]))
                except AllModelsExhausted:
                    break  # keep what we have; the run stops at the next batch
                except ApiError as error:
                    if error.status in (401, 403):
                        raise
                    log.warning("%s: %s", item.id, error)
        return results

    def _attempt(self, items: list[RawItem]) -> dict[str, dict]:
        while True:
            model = self._current_model()
            try:
                return parse_items(self.request(model, items), items)
            except RateLimited as limit:
                with self._lock:
                    if model not in self._exhausted:
                        self._exhausted.add(model)
                        log.warning("%s is out of quota for now (%s)", model, limit)
            except ApiError as error:
                generated = failed_generation(error)
                if generated is None:
                    raise
                # The provider rejected the answer as invalid JSON, but most of it is usually fine.
                return parse_items(generated, items)

    def _current_model(self) -> str:
        with self._lock:
            for model in self.models:
                if model not in self._exhausted:
                    return model
        raise AllModelsExhausted("All models are out of quota for today")

    def request(self, model: str, items: list[RawItem]) -> str | None:
        raise NotImplementedError


class GroqExtractor(Extractor):
    def __init__(self, client: ApiClient, api_key: str, models: tuple[str, ...] = GROQ_MODELS,
                 seconds_per_item: float = 7.0):
        super().__init__(models)
        self.client = client
        # Pacing scales with request size: 5 items wait 35 s, a single-item retry only 7 s.
        # That keeps token use under the free tier's 8,000 tokens a minute either way.
        self.seconds_per_item = seconds_per_item
        self.headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    def request(self, model: str, items: list[RawItem]) -> str | None:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": batch_prompt(items, self.contexts)}],
            "max_completion_tokens": 600 * len(items) + 800,
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": "facets", "strict": True, "schema": SCHEMA}},
        }
        if model.startswith("openai/gpt-oss"):
            body["reasoning_effort"] = "low"  # fewer thinking tokens, which count against the quota
        response = self.client.post_json(GROQ_URL, json_body=body, headers=self.headers,
                                         min_interval=self.seconds_per_item * len(items)) or {}
        choice = (response.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            return None
        return (choice.get("message") or {}).get("content")


class OllamaExtractor(Extractor):
    def __init__(self, client: ApiClient, model: str = OLLAMA_MODEL, url: str = OLLAMA_URL):
        super().__init__((model,))
        self.client = client
        self.url = url

    def request(self, model: str, items: list[RawItem]) -> str | None:
        body = {
            "model": model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": batch_prompt(items, self.contexts)}],
            "format": SCHEMA,
            "stream": False,
            "options": {"temperature": 0},
        }
        response = self.client.post_json(self.url, json_body=body) or {}
        return (response.get("message") or {}).get("content")


class ClaudeExtractor(Extractor):
    def __init__(self, client: ApiClient, api_key: str, model: str = CLAUDE_MODEL):
        super().__init__((model,))
        self.client = client
        self.headers = {"x-api-key": api_key, "anthropic-version": "2023-06-01",
                        "content-type": "application/json"}

    def request(self, model: str, items: list[RawItem]) -> str | None:
        body = {
            "model": model,
            "max_tokens": 600 * len(items) + 800,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": batch_prompt(items, self.contexts)}],
            "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        }
        response = self.client.post_json(CLAUDE_URL, json_body=body, headers=self.headers) or {}
        if response.get("stop_reason") in ("refusal", "max_tokens"):
            return None
        for block in response.get("content") or []:  # select by type: a thinking block may come first
            if block.get("type") == "text":
                return block.get("text")
        return None


def fake_extractor(items: list[RawItem]) -> dict[str, dict]:
    """Offline stand-in for tests and dry runs: builds facets from genres and tags."""
    results = {}
    for item in items:
        words = item.genres + item.tags
        results[item.id] = {
            "tone": ", ".join(words[:2]) or item.title,
            "themes": ", ".join(item.tags[:4]) or item.title,
            "setting": ", ".join(item.tags[4:6]) or "unspecified",
            "characters": "protagonist of " + item.title,
            "story": ", ".join(item.genres) or item.title,
            "audience": "general",
        }
    return results


# ---------- running it ----------

def context_key(text: str | None) -> str:
    """Short fingerprint of the text an item's facets were written from."""
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]


def extract_all(items: list[RawItem], extract: Callable[[list[RawItem]], dict[str, dict]], out_path: Path,
                batch_size: int = 5, workers: int = 1, contexts: dict[str, str] | None = None) -> dict[str, dict]:
    """Describes every item that has no facets yet, or whose input text has changed since
    (most popular first), appending results as they arrive. Stops cleanly when every
    model is out of quota; rerun later to continue."""
    contexts = contexts or {}
    rows = _load_rows(out_path)
    done = {item_id: row["facets"] for item_id, row in rows.items()
            if row.get("context") == context_key(contexts.get(item_id))}
    todo = [item for item in items if item.id not in done]
    log.info("%d items already have facets, %d to go", len(done), len(todo))
    if not todo:
        return done
    batches = [todo[i:i + batch_size] for i in range(0, len(todo), batch_size)]
    out_path.parent.mkdir(parents=True, exist_ok=True)
    missed = 0
    stopped = False
    with out_path.open("a", encoding="utf-8") as out, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(extract, batch): batch for batch in batches}
        progress = tqdm(total=len(todo), desc="Facets")
        for future in as_completed(futures):
            batch = futures[future]
            try:
                results = future.result()
            except CancelledError:
                continue
            except AllModelsExhausted:
                if not stopped:
                    stopped = True
                    pool.shutdown(cancel_futures=True)
                continue
            except ApiError as error:
                if "HTTP 401" in str(error) or "HTTP 403" in str(error):  # bad key: stop now
                    pool.shutdown(cancel_futures=True)
                    raise
                log.warning("Batch starting %s failed: %s", batch[0].id, error)
                results = {}
            for item in batch:
                if item.id in results:
                    done[item.id] = results[item.id]
                    out.write(json.dumps({"id": item.id, "version": FACETS_VERSION,
                                          "context": context_key(contexts.get(item.id)),
                                          "facets": results[item.id]}, ensure_ascii=False) + "\n")
                else:
                    missed += 1
            out.flush()
            progress.update(len(batch))
        progress.close()
    remaining = sum(1 for item in items if item.id not in done)
    if stopped:
        log.warning("Daily free quota used up. %d items done, %d to go: run the same command "
                    "again tomorrow and it continues where it stopped.", len(done), remaining)
    elif missed:
        log.warning("%d items got no facets this time; rerun to retry them (or leave them: they're "
                    "matched on their overall embedding).", missed)
    return done


def load_facets(path: Path, version: int = FACETS_VERSION) -> dict[str, dict]:
    """Facets from the current prompt version only (the latest line per item wins);
    older lines are ignored (and redone)."""
    return {item_id: row["facets"] for item_id, row in _load_rows(path, version).items()}


def _load_rows(path: Path, version: int = FACETS_VERSION) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    if path.exists():
        with path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    if row.get("version", 1) == version:
                        rows[row["id"]] = row
    return rows
