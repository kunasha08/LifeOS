"""Extraction from fetched pages: text, links, JSON-LD products, Shopify
catalogues, price mentions and vocabulary tags. Standard library only."""
from __future__ import annotations

import html as htmllib
import json
import re
import urllib.parse
from html.parser import HTMLParser

SKIP_TAGS = {"script", "style", "noscript", "svg", "template", "iframe"}
BLOCK_TAGS = {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article", "header", "footer", "td", "span"}


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.links: list[tuple[str, str]] = []
        self.jsonld: list[str] = []
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._in_jsonld = False
        self._buf: list[str] = []
        self._a_href: str | None = None
        self._a_text: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self._in_jsonld = True
            self._buf = []
            return
        if tag in SKIP_TAGS:
            self._skip += 1
        if tag == "title":
            self._in_title = True
        if tag == "a" and a.get("href"):
            self._a_href = a["href"]
            self._a_text = []
        if tag in BLOCK_TAGS:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag == "script" and self._in_jsonld:
            self.jsonld.append("".join(self._buf))
            self._in_jsonld = False
            return
        if tag in SKIP_TAGS and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False
        if tag == "a" and self._a_href is not None:
            self.links.append((self._a_href, " ".join("".join(self._a_text).split())))
            self._a_href = None
        if tag in BLOCK_TAGS:
            self.text.append("\n")

    def handle_data(self, data):
        if self._in_jsonld:
            self._buf.append(data)
            return
        if self._skip:
            return
        if self._in_title:
            self.title += data
        if self._a_href is not None:
            self._a_text.append(data)
        self.text.append(data)


def parse(html: str) -> _Parser:
    p = _Parser()
    try:
        p.feed(html)
        p.close()
    except Exception:  # noqa: BLE001 — malformed HTML: keep what was parsed
        pass
    return p


def visible_text(html: str) -> str:
    raw = "".join(parse(html).text)
    lines = [" ".join(l.split()) for l in raw.splitlines()]
    return "\n".join(l for l in lines if l)


def links(html: str, base_url: str, same_site: bool = True) -> list[tuple[str, str]]:
    host = _site(base_url)
    out, seen = [], set()
    for href, text in parse(html).links:
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        u = urllib.parse.urljoin(base_url, href).split("#")[0]
        if same_site and _site(u) != host:
            continue
        if u not in seen:
            seen.add(u)
            out.append((u, text))
    return out


def _site(url: str) -> str:
    return urllib.parse.urlsplit(url).netloc.lower().removeprefix("www.")


# -- structured data -------------------------------------------------------------
def jsonld_products(html: str) -> list[dict]:
    """schema.org Product/Offer blocks → [{title, price, currency, description, url}]."""
    out = []
    for blob in parse(html).jsonld:
        try:
            data = json.loads(blob.strip())
        except json.JSONDecodeError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack.extend(d)
                continue
            if not isinstance(d, dict):
                continue
            if "@graph" in d:
                stack.extend(d["@graph"] if isinstance(d["@graph"], list) else [d["@graph"]])
            if "itemListElement" in d:
                stack.extend(x.get("item", x) if isinstance(x, dict) else x for x in d["itemListElement"])
            t = d.get("@type")
            if t == "Product" or (isinstance(t, list) and "Product" in t):
                offers = d.get("offers") or {}
                offers = offers if isinstance(offers, list) else [offers]
                prices = []
                cur = None
                for o in offers:
                    if not isinstance(o, dict):
                        continue
                    cur = o.get("priceCurrency") or cur
                    for k in ("price", "lowPrice"):
                        if o.get(k) not in (None, ""):
                            try:
                                prices.append(float(str(o[k]).replace(",", "")))
                            except ValueError:
                                pass
                if prices:
                    out.append({"title": htmllib.unescape(str(d.get("name", ""))), "price": min(prices),
                                "currency": cur, "description": htmllib.unescape(str(d.get("description", "")))[:2000],
                                "url": d.get("url"), "tags": [], "source": "json-ld"})
    return out


SHOPIFY_CURRENCY = re.compile(r'Shopify\.currency\s*=\s*\{\s*"active"\s*:\s*"([A-Z]{3})"')


def is_shopify(html: str) -> bool:
    return "cdn.shopify.com" in html or "Shopify.shop" in html or "shopify-section" in html


def shopify_currency(html: str) -> str | None:
    m = SHOPIFY_CURRENCY.search(html)
    return m.group(1) if m else None


def shopify_products(payload: str, base_url: str, currency: str | None) -> list[dict]:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError:
        return []
    out = []
    for p in data.get("products", []):
        prices = []
        for v in p.get("variants", []):
            try:
                prices.append(float(v.get("price")))
            except (TypeError, ValueError):
                pass
        if not prices:
            continue
        tags = p.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",")]
        out.append({"title": p.get("title", ""), "price": min(prices), "currency": currency,
                    "description": visible_text(p.get("body_html") or "")[:2000],
                    "product_type": p.get("product_type") or "", "tags": tags,
                    "url": urllib.parse.urljoin(base_url, f"/products/{p.get('handle')}"), "source": "shopify"})
    return out


# -- prices in free text -----------------------------------------------------------
PRICE = re.compile(r"(?:₹|rs\.?|inr)\s*([\d,]+(?:\.\d+)?)\s*(lakh|lakhs|lac|l\b|k\b)?|([\d,]+(?:\.\d+)?)\s*(lakh|lakhs|lac)\b", re.I)

GENERIC_WORDS = {"starting", "starts", "start", "from", "at", "price", "prices", "mrp", "only", "onwards", "approx",
                 "rs", "inr", "per", "the", "a", "an", "is", "for", "upto", "up", "to", "lakh", "lakhs", "lac", "l", "k", "range"}


def price_mentions(text: str, terms: list[str]) -> list[dict]:
    """Prices with their label. The label is the price's own line; when that line
    carries no words of its own ("Starting at ₹2.5 lakh") the previous line is the
    label. Only prices whose label contains one of `terms` are returned."""
    lines = text.splitlines()
    out = []
    for i, line in enumerate(lines):
        for m in PRICE.finditer(line):
            num, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            try:
                v = float(num.replace(",", ""))
            except ValueError:
                continue
            u = (unit or "").lower()
            if u.startswith(("lakh", "lac")) or u == "l":
                v *= 100_000
            elif u == "k":
                v *= 1_000
            own = [w for w in re.findall(r"[a-z]+", PRICE.sub(" ", line).lower()) if w not in GENERIC_WORDS]
            label = line if (len(own) >= 2 or i == 0) else lines[i - 1] + " " + line
            if not terms or any(t in label.lower() for t in terms):
                out.append({"price": v, "context": label[:240], "match": m.group(0)})
    return out


# -- vocabulary tagging ---------------------------------------------------------------
def tag_text(text: str, vocabulary: dict[str, list[str]], synonyms: dict[str, list[str]] | None = None) -> dict[str, list[str]]:
    """Map free text onto the profile's attribute vocabulary using whole-word matches."""
    t = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
    synonyms = synonyms or {}
    out: dict[str, list[str]] = {}
    for attr, values in vocabulary.items():
        for v in values:
            terms = [v.replace("_", " ")] + synonyms.get(v, [])
            if any(f" {term.lower()} " in t for term in terms if term):
                out.setdefault(attr, []).append(v)
    return out
