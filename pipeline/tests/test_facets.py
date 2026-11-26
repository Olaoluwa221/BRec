"""Facet extraction and facet-aware catalogs, offline."""
import base64
import json

import numpy as np
import pytest

from catalog_pipeline.build import build_catalog, validate_catalog, write_catalog, write_report
from catalog_pipeline.embed import pack, unpack
from catalog_pipeline.facets import (FACETS, SCHEMA, AllModelsExhausted, ClaudeExtractor, GroqExtractor,
                                     OllamaExtractor, batch_prompt, extract_all, fake_extractor,
                                     load_facets, parse_items)
from catalog_pipeline.http import ApiClient, ApiError, RateLimited
from catalog_pipeline.model import RawItem


def item(id, media_type="book", **kw):
    defaults = dict(title=id.title(), genres=["Fantasy"], tags=["magic"], synopsis="A long enough synopsis here.")
    defaults.update(kw)
    return RawItem(id=id, media_type=media_type, **defaults)


def answer(items, **overrides):
    """A model's JSON answer for these items."""
    return json.dumps({"items": [{"id": i.id, **{f: f"{f} of {i.id}" for f in FACETS}, **overrides}
                                 for i in items]})


class FakeClient:
    """Records requests; replies with `reply(url, body)` or raises what it returns if it's an exception."""

    def __init__(self, reply):
        self.reply = reply
        self.requests = []

    def post_json(self, url, *, json_body=None, headers=None, **_):
        self.requests.append({"url": url, "body": json_body, "headers": headers})
        result = self.reply(url, json_body)
        if isinstance(result, Exception):
            raise result
        return result


def groq_reply(content, finish="stop"):
    return {"choices": [{"finish_reason": finish, "message": {"content": content}}]}


# ---------- schema, prompt, parsing ----------

def test_schema_requires_exactly_the_swift_facets_and_is_strict_compatible():
    entry = SCHEMA["properties"]["items"]["items"]
    assert tuple(entry["required"]) == ("id", *FACETS)
    assert FACETS == ("tone", "themes", "setting", "characters", "story", "audience")
    # Groq's strict mode needs every property required and additionalProperties false everywhere.
    assert SCHEMA["additionalProperties"] is False and entry["additionalProperties"] is False
    assert set(entry["required"]) == set(entry["properties"])


def test_batch_prompt_uses_only_wikipedia_text_when_available():
    dune = item("ol-1", title="Dune", year=1965, creators=["Frank Herbert"], genres=["Science Fiction"])
    game = item("igdb-2", "videoGame", genres=["RPG"], tags=["open world"], synopsis="Source blurb.")
    prompt = batch_prompt([dune, game], {"ol-1": "Paul Atreides moves to the desert planet Arrakis."})
    assert "Describe these 2 works using only the text given" in prompt
    assert ("[1]\nid: ol-1\nTitle: Dune\nKind: book (1965)\n"
            "Text (from Wikipedia): Paul Atreides moves to the desert planet Arrakis.") in prompt
    first = prompt.split("[2]")[0]
    assert "Science Fiction" not in first and "Herbert" not in first  # nothing but the Wikipedia text
    # No Wikipedia text: fall back to the source's own description, genres and tags.
    assert "Genres: RPG\nTags: open world\nText (from the catalog source): Source blurb." in prompt


def test_system_prompt_forbids_outside_knowledge():
    from catalog_pipeline.facets import SYSTEM_PROMPT
    assert "ONLY on the text given" in SYSTEM_PROMPT and "Do not use your own knowledge" in SYSTEM_PROMPT


def test_no_information_answers_become_missing_facets():
    from catalog_pipeline.facets import plain
    assert plain("Unspecified.") == "" and plain("unknown") == "" and plain("dark, tense") == "dark, tense"


def test_load_facets_ignores_older_prompt_versions(tmp_path):
    path = tmp_path / "facets.jsonl"
    path.write_text(json.dumps({"id": "old", "facets": {"tone": "x"}}) + "\n" +
                    json.dumps({"id": "new", "version": 2, "facets": {"tone": "y"}}) + "\n", encoding="utf-8")
    assert set(load_facets(path)) == {"new"}


def test_groq_request_includes_wikipedia_context():
    items = [item("a")]
    client = FakeClient(lambda url, body: groq_reply(answer(items)))
    extractor = GroqExtractor(client, "k")
    extractor.contexts = {"a": "A detailed plot summary."}
    extractor(items)
    assert "Text (from Wikipedia): A detailed plot summary." in client.requests[0]["body"]["messages"][1]["content"]


def test_parse_items_keeps_requested_usable_entries():
    items = [item("a"), item("b"), item("c")]
    text = json.dumps({"items": [
        {"id": "a", **{f: "x" for f in FACETS}},
        {"id": "zzz", **{f: "y" for f in FACETS}},       # garbled id: matched by position (b)
        {"id": "c", **{f: "" for f in FACETS}},          # empty: dropped
        {"id": "not-asked", **{f: "z" for f in FACETS}},  # extra: ignored
    ]})
    result = parse_items(text, items)
    assert set(result) == {"a", "b"} and result["b"]["tone"] == "y"


@pytest.mark.parametrize("text", [None, "", "not json", "[]", json.dumps({"other": 1})])
def test_parse_items_handles_bad_answers(text):
    assert parse_items(text, [item("a")]) == {}


# ---------- providers ----------

def test_groq_request_shape():
    items = [item("a"), item("b")]
    client = FakeClient(lambda url, body: groq_reply(answer(items)))
    result = GroqExtractor(client, "gsk-key")(items)
    assert set(result) == {"a", "b"}
    request = client.requests[0]
    assert request["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert request["headers"]["Authorization"] == "Bearer gsk-key"
    body = request["body"]
    assert body["model"] == "openai/gpt-oss-120b" and body["reasoning_effort"] == "low"
    assert body["response_format"] == {"type": "json_schema",
                                       "json_schema": {"name": "facets", "strict": True, "schema": SCHEMA}}


def test_groq_rotates_models_when_daily_quota_runs_out():
    items = [item("a")]

    def reply(url, body):
        if body["model"] == "openai/gpt-oss-120b":
            return RateLimited("groq", 3600)
        return groq_reply(answer(items))

    client = FakeClient(reply)
    extractor = GroqExtractor(client, "k")
    assert set(extractor(items)) == {"a"}
    assert set(extractor(items)) == {"a"}
    models = [r["body"]["model"] for r in client.requests]
    assert models == ["openai/gpt-oss-120b", "qwen/qwen3.8-27b", "qwen/qwen3.8-27b"]  # exhausted model skipped after
    assert "reasoning_effort" not in client.requests[1]["body"]                       # only for gpt-oss


def test_groq_raises_when_every_model_is_out_of_quota():
    extractor = GroqExtractor(FakeClient(lambda url, body: RateLimited("groq", 3600)), "k")
    with pytest.raises(AllModelsExhausted):
        extractor([item("a")])


def test_groq_truncated_answer_counts_as_no_answer():
    items = [item("a")]
    client = FakeClient(lambda url, body: groq_reply(answer(items)[:20], finish="length"))
    assert GroqExtractor(client, "k")(items) == {}


def test_ollama_request_shape():
    items = [item("a")]
    client = FakeClient(lambda url, body: {"message": {"content": answer(items)}})
    assert set(OllamaExtractor(client)(items)) == {"a"}
    body = client.requests[0]["body"]
    assert client.requests[0]["url"] == "http://localhost:11434/api/chat"
    assert body["format"] == SCHEMA and body["stream"] is False and body["model"] == "qwen3:8b"


def test_claude_request_shape():
    items = [item("a")]
    client = FakeClient(lambda url, body: {"stop_reason": "end_turn", "content": [
        {"type": "thinking", "thinking": "..."}, {"type": "text", "text": answer(items)}]})
    assert set(ClaudeExtractor(client, "key")(items)) == {"a"}
    body = client.requests[0]["body"]
    assert body["model"] == "claude-haiku-5-5"
    assert body["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert "temperature" not in body


# ---------- running it ----------

def test_extract_all_batches_resumes_and_retries_misses(tmp_path):
    out = tmp_path / "facets.jsonl"
    items = [item(f"i{n}") for n in range(7)]
    seen_batches = []

    def drops_i3(batch):
        seen_batches.append([i.id for i in batch])
        return {i.id: f for i, f in zip(batch, fake_extractor(batch).values()) if i.id != "i3"}

    first = extract_all(items, drops_i3, out, batch_size=3)
    assert [len(b) for b in seen_batches] == [3, 3, 1]
    assert set(first) == {f"i{n}" for n in range(7)} - {"i3"}

    seen_batches.clear()
    second = extract_all(items, fake_extractor, out, batch_size=3)
    assert len(second) == 7 and len(load_facets(out)) == 7


def test_extract_all_stops_cleanly_when_quota_is_gone(tmp_path):
    out = tmp_path / "facets.jsonl"
    items = [item(f"i{n}") for n in range(6)]
    calls = []

    def runs_out(batch):
        calls.append(batch)
        if len(calls) > 1:
            raise AllModelsExhausted("out")
        return fake_extractor(batch)

    done = extract_all(items, runs_out, out, batch_size=2)  # no exception
    assert set(done) == {"i0", "i1"}
    assert set(extract_all(items, fake_extractor, out, batch_size=2)) == {f"i{n}" for n in range(6)}


def test_extract_all_stops_on_bad_key(tmp_path):
    def unauthorized(batch):
        raise ApiError("groq: HTTP 401: invalid api key")

    with pytest.raises(ApiError):
        extract_all([item("a"), item("b")], unauthorized, tmp_path / "f.jsonl", batch_size=1)


def test_http_client_signals_daily_quota_instead_of_sleeping(tmp_path, monkeypatch):
    class Response:
        status_code = 429
        headers = {"Retry-After": "7"}
        text = "Rate limit reached for model on tokens per day (TPD): Limit 200000"

    client = ApiClient("groq", tmp_path, min_interval=0, user_agent="test", max_wait=90)
    monkeypatch.setattr(client.session, "request", lambda *a, **k: Response())
    with pytest.raises(RateLimited):
        client.post_json("https://example.test", json_body={"x": 1})


# ---------- packing ----------

def test_pack_round_trip_matches_swift_format():
    vector = np.array([0.6, -0.8], dtype=np.float32)
    packed = pack(vector)
    assert list(np.frombuffer(base64.b64decode(packed), dtype=np.int8)) == [76, -102]
    assert np.allclose(unpack(packed), vector, atol=0.01)
    assert pack(np.array([1.0, 0.0])) == "fwA="  # the same bytes the Swift test decodes


# ---------- facet-aware build ----------

def test_build_with_facets_writes_packed_facets_and_book_facet_text(tmp_path):
    items = [
        item("show", "tvShow", title="Dark Court", genres=["Drama"], tags=["politics"]),
        item("book-a", title="Sunny Farm Days", genres=["Drama"], tags=["politics"]),
        item("book-b", title="Knives at Court", genres=["Fantasy"], tags=["kingdom"]),
    ]
    facets = {
        "show": {"tone": "dark, tense, ruthless", "themes": "power, betrayal, ambition"},
        "book-a": {"tone": "cozy, gentle, warm", "themes": "friendship, farming, seasons"},
        "book-b": {"tone": "dark, tense, ruthless", "themes": "power, betrayal, ambition"},
    }
    catalog, vectors = build_catalog(items, "fake", facets=facets, facet_dims=None)
    validate_catalog(catalog)
    entries = {e["id"]: e for e in catalog}

    assert isinstance(entries["book-b"]["embedding"], str)        # packed overall vector
    assert set(entries["book-b"]["facets"]) == {"tone", "themes"}  # packed facet vectors
    assert entries["book-b"]["facetText"]["themes"] == "power, betrayal, ambition"
    assert "facetText" not in entries["show"]                     # only books carry text

    # Same tone and themes beats an unrelated book, whatever the overall text says.
    assert vectors.similarity(0, 2) > vectors.similarity(0, 1)

    path = tmp_path / "Catalog.json"
    write_catalog(catalog, path)
    write_report(items, vectors, path, tmp_path / "report.md")
    assert "Facets: 3 of 3 items (tone, themes)" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_validate_rejects_mixed_facet_sizes():
    with pytest.raises(ValueError):
        validate_catalog([
            {"id": "a", "mediaType": "book", "embedding": "fwA=", "facets": {"tone": "fwA="}},
            {"id": "b", "mediaType": "book", "embedding": "fwA=", "facets": {"tone": "fwAA"}},
        ])


def test_facet_with_identical_text_everywhere_is_left_out():
    items = [item("a", title="Alpha"), item("b", title="Beta")]
    facets = {"a": {"tone": "dark", "audience": "general"}, "b": {"tone": "cozy", "audience": "general"}}
    catalog, vectors = build_catalog(items, "fake", facets=facets, facet_dims=None)
    assert "audience" not in vectors.facets
    assert all(set(e["facets"]) == {"tone"} for e in catalog)


# ---------- Groq json_validate_failed recovery (seen in a real trial run) ----------

def groq_json_failure(generated):
    body = json.dumps({"error": {"message": "Failed to generate JSON. Please adjust your prompt.",
                                 "type": "invalid_request_error", "code": "json_validate_failed",
                                 "failed_generation": generated}})
    return ApiError("groq: HTTP 400: " + body[:300], status=400, body=body)


def entry_json(id, **values):
    return json.dumps({"id": id, **{f: values.get(f, f"{f} of {id}") for f in FACETS}}, ensure_ascii=False)


def test_salvage_keeps_complete_entries_from_cut_off_json():
    from catalog_pipeline.facets import salvage_entries
    text = ('{\n  "items": [\n    ' + entry_json("a") + ',\n    ' + entry_json("b") +
            ',\n    {\n      "id": "c",\n      "tone": "gritty, chaotic",\n      "setting": "modern urban landsc')
    assert [e["id"] for e in salvage_entries(text)] == ["a", "b"]
    assert salvage_entries("") == [] and salvage_entries("nonsense") == []


def test_unicode_hyphens_and_spaces_become_plain():
    from catalog_pipeline.facets import plain
    assert plain("mid‑20th‑century  United States – Vietnam") == "mid-20th-century United States - Vietnam"


def test_groq_recovers_rejected_batch_then_retries_the_rest_one_by_one():
    items = [item("a"), item("b"), item("c")]
    cut_off = '{"items": [' + entry_json("a", tone="steamy, tension‑filled") + ", " + entry_json("b") + ', {"id": "c", "tone": "dark'

    def reply(url, body):
        prompt = body["messages"][1]["content"]
        if "Describe these 3 works" in prompt:
            return groq_json_failure(cut_off)
        return groq_reply(answer([items[2]]))  # the single-item retry for "c" works

    client = FakeClient(reply)
    result = GroqExtractor(client, "k")(items)
    assert set(result) == {"a", "b", "c"}
    assert result["a"]["tone"] == "steamy, tension-filled"
    assert len(client.requests) == 2  # one batch + one retry for the item that was cut off


def test_groq_empty_failed_generation_retries_each_item():
    items = [item("a"), item("b")]

    def reply(url, body):
        if "Describe these 2 works" in body["messages"][1]["content"]:
            return groq_json_failure("")
        wanted = [i for i in items if f"id: {i.id}\n" in body["messages"][1]["content"]]
        return groq_reply(answer(wanted))

    client = FakeClient(reply)
    assert set(GroqExtractor(client, "k")(items)) == {"a", "b"}
    assert len(client.requests) == 3


def test_other_bad_requests_still_surface():
    items = [item("a")]
    error = ApiError("groq: HTTP 400: model not found", status=400,
                     body=json.dumps({"error": {"code": "model_not_found"}}))
    with pytest.raises(ApiError):
        GroqExtractor(FakeClient(lambda url, body: error), "k")(items)


def test_prompt_asks_for_plain_punctuation():
    from catalog_pipeline.facets import SYSTEM_PROMPT
    assert "plain ASCII punctuation" in SYSTEM_PROMPT


def test_recovered_items_survive_when_retries_run_out_of_quota():
    items = [item("a"), item("b")]
    cut_off = '{"items": [' + entry_json("a") + ', {"id": "b", "tone": "da'

    def reply(url, body):
        if "Describe these 2 works" in body["messages"][1]["content"]:
            return groq_json_failure(cut_off)
        return RateLimited("groq", 3600)

    result = GroqExtractor(FakeClient(reply), "k", models=("only-model",))(items)
    assert set(result) == {"a"}


def test_facets_are_redone_when_the_wikipedia_text_changes(tmp_path):
    out = tmp_path / "facets.jsonl"
    items = [item("a"), item("b")]
    calls = []

    def counting(batch):
        calls.extend(i.id for i in batch)
        return fake_extractor(batch)

    extract_all(items, counting, out, contexts={"a": "Intro only."})
    assert sorted(calls) == ["a", "b"]
    calls.clear()
    extract_all(items, counting, out, contexts={"a": "Intro only."})
    assert calls == []                                  # nothing changed
    extract_all(items, counting, out, contexts={"a": "Intro. Plot: a real plot now."})
    assert calls == ["a"]                               # only the item whose text changed
    assert set(load_facets(out)) == {"a", "b"}


def test_groq_pacing_scales_with_items_per_request():
    sent = []

    class Client:
        def post_json(self, url, *, json_body=None, headers=None, min_interval=None, **_):
            sent.append(min_interval)
            items = [i for i in (item("a"), item("b")) if f"id: {i.id}\n" in json_body["messages"][1]["content"]]
            return groq_reply(answer(items))

    extractor = GroqExtractor(Client(), "k", seconds_per_item=7.0)
    extractor([item("a"), item("b")])
    extractor([item("a")])
    assert sent == [14.0, 7.0]
