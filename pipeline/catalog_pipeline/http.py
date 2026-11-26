"""A small HTTP client with a disk cache, polite rate limiting and retries.

Every successful response is cached under .cache/<source>/, so if a run stops
halfway (or you rerun it later) nothing is downloaded twice.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """A request the server rejected (bad key, bad request...). Not retried, not cached."""

    def __init__(self, message: str, status: int = 0, body: str = ""):
        super().__init__(message)
        self.status = status
        self.body = body  # the full response text, e.g. Groq's failed_generation


class RateLimited(RuntimeError):
    """The server asked us to wait longer than we're willing to (e.g. a daily quota is used up)."""

    def __init__(self, name: str, wait: float):
        super().__init__(f"{name}: rate limited for {wait:.0f}s")
        self.wait = wait


class ApiClient:
    """Safe to share between threads (each thread gets its own HTTP session)."""

    def __init__(self, name: str, cache_dir: Path, min_interval: float, user_agent: str,
                 timeout: float = 30, max_wait: float = 600):
        self.name = name
        self.timeout = timeout
        self.max_wait = max_wait  # longer Retry-After waits raise RateLimited instead of sleeping
        self.cache_dir = cache_dir / name
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval
        self.user_agent = user_agent
        self._local = threading.local()
        self._lock = threading.Lock()
        self._last_request = 0.0

    @property
    def session(self) -> requests.Session:
        session = getattr(self._local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = self.user_agent
            self._local.session = session
        return session

    def get_json(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                 cache: bool = True) -> Any:
        return self.request_json("GET", url, params=params, headers=headers, cache=cache)

    def post_json(self, url: str, *, params: dict | None = None, headers: dict | None = None,
                  data: str | None = None, json_body: Any = None, cache: bool = True,
                  min_interval: float | None = None) -> Any:
        return self.request_json("POST", url, params=params, headers=headers, data=data,
                                 json_body=json_body, cache=cache, min_interval=min_interval)

    def request_json(self, method: str, url: str, *, params: dict | None = None,
                     headers: dict | None = None, data: str | None = None, json_body: Any = None,
                     cache: bool = True, max_retries: int = 6, min_interval: float | None = None) -> Any:
        # Headers (which hold tokens) are deliberately not part of the cache key.
        key_source = json.dumps([method, url, params, data, json_body], sort_keys=True, default=str)
        path = self.cache_dir / (hashlib.sha256(key_source.encode()).hexdigest() + ".json")
        if cache and path.exists():
            return json.loads(path.read_text(encoding="utf-8"))

        for attempt in range(max_retries):
            self._throttle(self.min_interval if min_interval is None else min_interval)
            try:
                response = self.session.request(method, url, params=params, headers=headers,
                                                data=data, json=json_body, timeout=self.timeout)
            except requests.RequestException as error:
                wait = 2 ** attempt
                log.warning("%s: %s (retrying in %ss)", self.name, error, wait)
                time.sleep(wait)
                continue

            if response.status_code == 429 or response.status_code >= 500:
                wait = _retry_after(response, default=2 ** attempt + 1)
                daily = response.status_code == 429 and "per day" in response.text.lower()
                if response.status_code == 429 and (daily or wait > self.max_wait):
                    raise RateLimited(self.name, wait)
                log.warning("%s: HTTP %s, waiting %.0fs", self.name, response.status_code, wait)
                time.sleep(wait)
                continue

            if response.status_code == 404:
                result = None
            elif response.status_code >= 400:
                raise ApiError(f"{self.name}: HTTP {response.status_code}: {response.text[:300]}",
                               status=response.status_code, body=response.text)
            else:
                result = response.json()

            if cache:
                tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
                tmp.write_text(json.dumps(result), encoding="utf-8")
                tmp.replace(path)
            return result

        raise RuntimeError(f"{self.name}: gave up on {url} after {max_retries} attempts")

    def _throttle(self, interval: float) -> None:
        if interval <= 0:
            return
        with self._lock:
            wait = interval - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()


def _retry_after(response: requests.Response, default: float) -> float:
    try:
        return max(float(response.headers.get("Retry-After", default)), 1.0)
    except ValueError:
        return default
