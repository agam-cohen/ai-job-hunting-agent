"""HTTP helper with retries + politeness delay. Swappable for a fixture fetcher in tests."""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

log = logging.getLogger(__name__)


class Fetcher:
    def __init__(self, user_agent: str, timeout: float = 25, delay: float = 1.0):
        self.timeout = timeout
        self.delay = delay
        self._last = 0.0
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept-Language": "en-US,en;q=0.9,he;q=0.8",
        })
        retry = Retry(total=3, backoff_factor=1.5, status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=frozenset(["GET", "POST"]))
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))

    def _wait(self):
        gap = time.monotonic() - self._last
        if gap < self.delay:
            time.sleep(self.delay - gap)
        self._last = time.monotonic()

    def get_text(self, url: str, **kw) -> str:
        self._wait()
        r = self.session.get(url, timeout=self.timeout, **kw)
        r.raise_for_status()
        r.encoding = r.encoding or "utf-8"
        return r.text

    def get_json(self, url: str, **kw):
        self._wait()
        r = self.session.get(url, timeout=self.timeout, headers={"Accept": "application/json"}, **kw)
        r.raise_for_status()
        return r.json()

    def post_json(self, url: str, payload: dict, **kw):
        self._wait()
        r = self.session.post(url, json=payload, timeout=self.timeout,
                              headers={"Accept": "application/json", "Content-Type": "application/json"}, **kw)
        r.raise_for_status()
        return r.json()


class FixtureFetcher:
    """Serves canned responses from a dict {url_substring: path_or_obj}. Used by tests / offline demo."""

    def __init__(self, routes: dict[str, object], base: Path | None = None):
        self.routes = routes
        self.base = base
        self.calls: list[str] = []

    def _resolve(self, url: str):
        self.calls.append(url)
        # longest matching key wins
        for key in sorted(self.routes, key=len, reverse=True):
            if key in url:
                val = self.routes[key]
                if isinstance(val, (str, Path)) and self.base and (self.base / str(val)).exists():
                    return (self.base / str(val)).read_text(encoding="utf-8")
                return val
        raise requests.HTTPError(f"404 (fixture) {url}")

    def get_text(self, url, **kw):
        v = self._resolve(url)
        return v if isinstance(v, str) else json.dumps(v)

    def get_json(self, url, **kw):
        v = self._resolve(url)
        return json.loads(v) if isinstance(v, str) else v

    def post_json(self, url, payload, **kw):
        return self.get_json(url)
