"""Polite web fetcher (standard library only, optional headless browser).

Behaviour:
* robots.txt is honoured per host (cached); disallowed URLs are not fetched.
* At most one request per host every `min_interval` seconds.
* Retries with backoff on 429/5xx and network errors.
* Responses are cached in the `http_cache` table for `ttl_days`.
* Bodies over `max_bytes` are truncated; only text-like content types are kept.
* If a page looks JavaScript-rendered (little text, many scripts) and
  Playwright is installed and LIFEOS_BROWSER=1, it is rendered headless.

The transport is injectable so tests run on recorded pages with no network.
"""
from __future__ import annotations

import gzip
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

USER_AGENT = "LifeOS-Research/0.2 (personal research assistant; respects robots.txt)"
TEXT_TYPES = ("text/", "application/json", "application/ld+json", "application/xhtml", "application/xml")


@dataclass
class Response:
    url: str
    status: int
    content_type: str
    text: str
    from_cache: bool = False
    rendered: bool = False

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class FetchBlocked(Exception):
    """robots.txt disallows this URL."""


def _http_transport(url: str, timeout: float) -> tuple[int, str, bytes, str]:
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.5",
        "Accept-Encoding": "gzip, deflate",
        "Accept-Language": "en-IN,en;q=0.9",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(6_000_000)
            enc = (r.headers.get("Content-Encoding") or "").lower()
            if enc == "gzip":
                raw = gzip.decompress(raw)
            elif enc == "deflate":
                raw = zlib.decompress(raw)
            return r.status, r.headers.get("Content-Type", ""), raw, r.geturl()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", "") if e.headers else "", b"", url


Transport = Callable[[str, float], tuple[int, str, bytes, str]]


class Fetcher:
    def __init__(self, store=None, transport: Transport | None = None, *, min_interval: float = 1.0,
                 ttl_days: float = 7, max_bytes: int = 3_000_000, retries: int = 2, timeout: float = 25,
                 respect_robots: bool = True, browser: bool | None = None):
        self.store = store
        self.transport = transport or _http_transport
        self.min_interval = min_interval
        self.ttl = timedelta(days=ttl_days)
        self.max_bytes = max_bytes
        self.retries = retries
        self.timeout = timeout
        self.respect_robots = respect_robots
        self.browser = (os.environ.get("LIFEOS_BROWSER") == "1") if browser is None else browser
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()
        self.stats = {"requests": 0, "cache_hits": 0, "blocked": 0, "errors": 0, "rendered": 0}

    # -- robots ---------------------------------------------------------------
    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        p = urllib.parse.urlsplit(url)
        host = f"{p.scheme}://{p.netloc}"
        if host not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                status, _, body, _ = self._raw(host + "/robots.txt")
                if status == 200:
                    rp.parse(body.decode("utf-8", "replace").splitlines())
                elif status in (401, 403):
                    rp.disallow_all = True
                else:
                    rp.allow_all = True
            except Exception:  # noqa: BLE001 — unreachable robots means no rules
                rp.allow_all = True
            self._robots[host] = rp
        rp = self._robots[host]
        return rp.can_fetch(USER_AGENT, url)

    # -- core ---------------------------------------------------------------------
    def _throttle(self, url: str):
        host = urllib.parse.urlsplit(url).netloc
        with self._lock:
            wait = self._last.get(host, 0) + self.min_interval - time.monotonic()
            self._last[host] = time.monotonic() + max(0, wait)
        if wait > 0:
            time.sleep(wait)

    def _raw(self, url: str) -> tuple[int, str, bytes, str]:
        self._throttle(url)
        self.stats["requests"] += 1
        return self.transport(url, self.timeout)

    def get(self, url: str, *, use_cache: bool = True) -> Response:
        cached = self._cache_get(url) if use_cache else None
        if cached:
            self.stats["cache_hits"] += 1
            return cached
        if not self.allowed(url):
            self.stats["blocked"] += 1
            raise FetchBlocked(url)
        last_err = None
        for attempt in range(self.retries + 1):
            try:
                status, ctype, body, final = self._raw(url)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_err = e
                time.sleep(min(8, 1.5 * (attempt + 1)) if self.transport is _http_transport else 0)
                continue
            if status in (429, 500, 502, 503, 504) and attempt < self.retries:
                time.sleep(min(8, 2 * (attempt + 1)) if self.transport is _http_transport else 0)
                continue
            if ctype and not ctype.lower().startswith(TEXT_TYPES):
                body = b""
            text = body[: self.max_bytes].decode(_charset(ctype), "replace")
            resp = Response(final or url, status, ctype, text)
            if resp.ok and self.browser and looks_js_rendered(text):
                resp = self._render(resp) or resp
            self._cache_put(url, resp)
            return resp
        self.stats["errors"] += 1
        raise ConnectionError(f"{url}: {last_err}")

    def _render(self, resp: Response) -> Response | None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return None
        try:
            with sync_playwright() as p:
                b = p.chromium.launch()
                page = b.new_page(user_agent=USER_AGENT)
                page.goto(resp.url, wait_until="networkidle", timeout=int(self.timeout * 1000))
                html = page.content()
                b.close()
            self.stats["rendered"] += 1
            return Response(resp.url, resp.status, resp.content_type, html, rendered=True)
        except Exception:  # noqa: BLE001 — fall back to the static HTML
            return None

    # -- cache ---------------------------------------------------------------------
    def _cache_get(self, url: str) -> Response | None:
        if not self.store:
            return None
        r = self.store.one("SELECT * FROM http_cache WHERE url=?", [url])
        if not r:
            return None
        if datetime.now(timezone.utc) - datetime.fromisoformat(r["fetched_at"]) > self.ttl:
            return None
        return Response(r["final_url"] or url, r["status"], r["content_type"] or "", r["body"] or "", from_cache=True)

    def _cache_put(self, url: str, resp: Response):
        if not self.store:
            return
        self.store.execute(
            "INSERT OR REPLACE INTO http_cache (url, status, content_type, body, final_url, fetched_at) VALUES (?,?,?,?,?,?)",
            [url, resp.status, resp.content_type, resp.text, resp.url, datetime.now(timezone.utc).isoformat(timespec="seconds")])


def _charset(ctype: str) -> str:
    for part in (ctype or "").split(";"):
        part = part.strip().lower()
        if part.startswith("charset="):
            return part.split("=", 1)[1].strip() or "utf-8"
    return "utf-8"


def looks_js_rendered(html: str) -> bool:
    from .extract import visible_text
    return len(visible_text(html)) < 400 and html.count("<script") >= 3
