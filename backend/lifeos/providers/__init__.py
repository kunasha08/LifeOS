"""Pluggable LLM and web-search providers (stdlib HTTP only).

Selected by environment variables:
  LIFEOS_LLM      = openai | anthropic | none     (default: first key found)
  LIFEOS_SEARCH   = tavily | brave | none         (default: first key found)
  OPENAI_API_KEY, OPENAI_MODEL (default gpt-4.1-mini)
  ANTHROPIC_API_KEY, ANTHROPIC_MODEL (default claude-haiku-4-5)
  TAVILY_API_KEY, BRAVE_API_KEY

Every call records usage (calls, tokens, rough cost) so research runs can
show cost visibility. With no keys configured, the engine still works on
seeded/recorded data and runs report 'skipped: no provider configured'.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

# Rough list prices (USD per 1M tokens / per search call) for cost visibility.
# Approximate; override with LIFEOS_PRICE_<PROVIDER>_IN / _OUT / _CALL.
PRICES = {
    "openai": {"in": 0.40, "out": 1.60},
    "anthropic": {"in": 1.00, "out": 5.00},
    "tavily": {"call": 0.008},
    "brave": {"call": 0.005},
}


class ProviderError(RuntimeError):
    pass


@dataclass
class Usage:
    calls: dict = field(default_factory=dict)
    tokens_in: int = 0
    tokens_out: int = 0
    est_cost_usd: float = 0.0

    def add(self, provider: str, tin: int = 0, tout: int = 0):
        self.calls[provider] = self.calls.get(provider, 0) + 1
        self.tokens_in += tin
        self.tokens_out += tout
        p = PRICES.get(provider, {})
        self.est_cost_usd += tin / 1e6 * p.get("in", 0) + tout / 1e6 * p.get("out", 0) + p.get("call", 0)

    def as_dict(self):
        return {"calls": self.calls, "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                "est_cost_usd": round(self.est_cost_usd, 4)}


def _post(url: str, headers: dict, body: dict, timeout=60, retries=2) -> dict:
    data = json.dumps(body).encode()
    last = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            last = ProviderError(f"{url} -> HTTP {e.code}: {e.read()[:300]!r}")
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError) as e:
            last = ProviderError(f"{url} -> {e}")
        time.sleep(1.5 * (attempt + 1))
    raise last


# -- LLM ----------------------------------------------------------------------
class LLM:
    name = "none"

    def json(self, system: str, user: str, schema_hint: str, usage: Usage) -> dict:
        raise ProviderError("no LLM provider configured")

    def vision_json(self, system: str, user: str, image_urls: list[str], schema_hint: str, usage: Usage) -> dict:
        """Same as json() but the model also sees the images (by URL)."""
        raise ProviderError("no vision-capable LLM provider configured")


class OpenAILLM(LLM):
    name = "openai"

    def __init__(self):
        self.key = os.environ["OPENAI_API_KEY"]
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini")

    def json(self, system, user, schema_hint, usage):
        r = _post("https://api.openai.com/v1/chat/completions",
                  {"Authorization": f"Bearer {self.key}"},
                  {"model": self.model, "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": f"{system}\nReturn JSON only. Shape: {schema_hint}"},
                                {"role": "user", "content": user}]})
        u = r.get("usage", {})
        usage.add("openai", u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
        return json.loads(r["choices"][0]["message"]["content"])

    def vision_json(self, system, user, image_urls, schema_hint, usage):
        content = [{"type": "text", "text": user}] + [
            {"type": "image_url", "image_url": {"url": u, "detail": "low"}} for u in image_urls]
        r = _post("https://api.openai.com/v1/chat/completions",
                  {"Authorization": f"Bearer {self.key}"},
                  {"model": self.model, "response_format": {"type": "json_object"},
                   "messages": [{"role": "system", "content": f"{system}\nReturn JSON only. Shape: {schema_hint}"},
                                {"role": "user", "content": content}]})
        u = r.get("usage", {})
        usage.add("openai", u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
        return json.loads(r["choices"][0]["message"]["content"])


class AnthropicLLM(LLM):
    name = "anthropic"

    def __init__(self):
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self.model = os.environ.get("ANTHROPIC_MODEL", "claude-haiku-4-5")

    def json(self, system, user, schema_hint, usage):
        r = _post("https://api.anthropic.com/v1/messages",
                  {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                  {"model": self.model, "max_tokens": 4000,
                   "system": f"{system}\nReturn a single JSON object only, no prose. Shape: {schema_hint}",
                   "messages": [{"role": "user", "content": user}]})
        u = r.get("usage", {})
        usage.add("anthropic", u.get("input_tokens", 0), u.get("output_tokens", 0))
        text = "".join(b.get("text", "") for b in r.get("content", []))
        start, end = text.find("{"), text.rfind("}")
        return json.loads(text[start:end + 1])

    def vision_json(self, system, user, image_urls, schema_hint, usage):
        content = [{"type": "image", "source": {"type": "url", "url": u}} for u in image_urls]
        content.append({"type": "text", "text": user})
        r = _post("https://api.anthropic.com/v1/messages",
                  {"x-api-key": self.key, "anthropic-version": "2023-06-01"},
                  {"model": self.model, "max_tokens": 1500,
                   "system": f"{system}\nReturn a single JSON object only, no prose. Shape: {schema_hint}",
                   "messages": [{"role": "user", "content": content}]})
        u = r.get("usage", {})
        usage.add("anthropic", u.get("input_tokens", 0), u.get("output_tokens", 0))
        text = "".join(b.get("text", "") for b in r.get("content", []))
        start, end = text.find("{"), text.rfind("}")
        return json.loads(text[start:end + 1])


# -- Search ---------------------------------------------------------------------
class Search:
    name = "none"

    def search(self, query: str, usage: Usage, max_results: int = 8) -> list[dict]:
        raise ProviderError("no search provider configured")


class TavilySearch(Search):
    name = "tavily"

    def __init__(self):
        self.key = os.environ["TAVILY_API_KEY"]

    def search(self, query, usage, max_results=8):
        r = _post("https://api.tavily.com/search", {"Authorization": f"Bearer {self.key}"},
                  {"query": query, "max_results": max_results, "search_depth": "advanced"})
        usage.add("tavily")
        return [{"url": x["url"], "title": x.get("title", ""), "snippet": x.get("content", ""),
                 "published_at": x.get("published_date")} for x in r.get("results", [])]


class BraveSearch(Search):
    name = "brave"

    def __init__(self):
        self.key = os.environ["BRAVE_API_KEY"]

    def search(self, query, usage, max_results=8):
        url = "https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": max_results})
        req = urllib.request.Request(url, headers={"X-Subscription-Token": self.key, "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            r = json.loads(resp.read())
        usage.add("brave")
        return [{"url": x["url"], "title": x.get("title", ""), "snippet": x.get("description", ""),
                 "published_at": x.get("page_age")} for x in r.get("web", {}).get("results", [])]


import urllib.parse  # noqa: E402  (used by BraveSearch)


def get_llm() -> LLM:
    choice = os.environ.get("LIFEOS_LLM")
    if choice == "none":
        return LLM()
    if choice == "openai" or (not choice and os.environ.get("OPENAI_API_KEY")):
        return OpenAILLM()
    if choice == "anthropic" or (not choice and os.environ.get("ANTHROPIC_API_KEY")):
        return AnthropicLLM()
    return LLM()


def get_search() -> Search:
    choice = os.environ.get("LIFEOS_SEARCH")
    if choice == "none":
        return Search()
    if choice == "tavily" or (not choice and os.environ.get("TAVILY_API_KEY")):
        return TavilySearch()
    if choice == "brave" or (not choice and os.environ.get("BRAVE_API_KEY")):
        return BraveSearch()
    return Search()


# -- Places (presence verification, local discovery, ratings) ------------------------
PRICES["google_places"] = {"call": 0.04}  # Text Search with reviews field (Enterprise + Atmosphere SKU), approx.
PLACES_FIELDS = ",".join([
    "places.id", "places.displayName", "places.formattedAddress", "places.location", "places.types",
    "places.rating", "places.userRatingCount", "places.businessStatus", "places.websiteUri",
    "places.googleMapsUri", "places.reviews", "nextPageToken"])


class Places:
    name = "none"

    def search(self, query: str, center: dict | None, radius_m: float, usage: Usage, max_pages: int = 1) -> list[dict]:
        raise ProviderError("no places provider configured (set GOOGLE_PLACES_API_KEY)")


class GooglePlaces(Places):
    """Google Places API (New) Text Search. Uses the official API, never scrapes Maps."""
    name = "google_places"

    def __init__(self, key: str | None = None, post=None):
        self.key = key or os.environ["GOOGLE_PLACES_API_KEY"]
        self._post = post or _post

    def search(self, query, center, radius_m, usage, max_pages=1):
        body = {"textQuery": query, "pageSize": 20, "languageCode": "en", "regionCode": "IN"}
        if center:
            body["locationBias"] = {"circle": {"center": {"latitude": center["lat"], "longitude": center["lng"]},
                                               "radius": float(min(max(radius_m, 50), 50000))}}
        out = []
        for _ in range(max_pages):
            r = self._post("https://places.googleapis.com/v1/places:searchText",
                           {"X-Goog-Api-Key": self.key, "X-Goog-FieldMask": PLACES_FIELDS}, body)
            usage.add("google_places")
            for p in r.get("places", []):
                loc = p.get("location") or {}
                out.append({
                    "place_id": p.get("id"), "name": (p.get("displayName") or {}).get("text", ""),
                    "address": p.get("formattedAddress", ""), "lat": loc.get("latitude"), "lng": loc.get("longitude"),
                    "types": p.get("types", []), "rating": p.get("rating"), "rating_count": p.get("userRatingCount"),
                    "status": p.get("businessStatus"), "website": p.get("websiteUri"),
                    "maps_url": p.get("googleMapsUri") or f"https://www.google.com/maps/place/?q=place_id:{p.get('id')}",
                    "reviews": [{"rating": rv.get("rating"), "text": (rv.get("text") or rv.get("originalText") or {}).get("text", ""),
                                 "time": rv.get("publishTime")} for rv in p.get("reviews", [])],
                })
            token = r.get("nextPageToken")
            if not token:
                break
            body = {**body, "pageToken": token}
        return out


def get_places() -> Places:
    if os.environ.get("LIFEOS_PLACES") == "none":
        return Places()
    if os.environ.get("GOOGLE_PLACES_API_KEY"):
        return GooglePlaces()
    return Places()
