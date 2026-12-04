"""Automatic vendor research: find the official site, read its catalogue,
extract prices and collection attributes, and record everything as findings.

Profile-driven (profile["enrichment"]):
  price_field      entity attribute the price range is written to
  item_terms       words marking the item we price (e.g. "bridal")
  category_terms   words marking the product category (e.g. "lehenga")
  exclude_terms    items to ignore (e.g. "blouse only")
  page_hints       words that make a page worth visiting
  currency, min_plausible, max_plausible, max_pages
  attribute_synonyms   extra words for vocabulary tagging

Order of extraction, most to least reliable: Shopify catalogue JSON →
schema.org Product data → prices printed next to item words → (optional)
LLM reading of page text, accepted only for numbers that appear verbatim.
Light/festive items never stand in for the item price: if nothing matches
item_terms, the category range is recorded as a separate finding only.
"""
from __future__ import annotations

import re
import urllib.parse
from datetime import date

from ..providers import LLM, ProviderError, Search, Usage
from ..store import Store, normalize_name
from ..web import Fetcher, FetchBlocked
from ..web import extract as X
from .presence import _finding

NOT_OFFICIAL = ("azafashions", "perniaspopupshop", "wedmegood", "weddingwire", "instagram", "facebook", "pinterest",
                "justdial", "magicpin", "lbb.in", "youtube", "amazon", "myntra", "nykaa", "ajio", "google", "wikipedia",
                "linkedin", "x.com", "twitter", "zomato", "tripadvisor", "wanderlog", "weddingz", "shaadisaga")


def _site_root(url: str) -> str:
    p = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
    return f"{p.scheme or 'https'}://{p.netloc}"


def find_official_site(entity: dict, search: Search, usage: Usage, log: list) -> str | None:
    if entity.get("official_url"):
        return _site_root(entity["official_url"])
    if search.name == "none":
        return None
    try:
        results = search.search(f"{entity['name']} official website", usage, max_results=8)
    except ProviderError as e:
        log.append({"step": "find_site", "entity": entity["name"], "status": "failed", "detail": str(e)})
        return None
    tokens = [t for t in normalize_name(entity["name"]).split() if len(t) >= 4]
    for r in results:
        host = urllib.parse.urlsplit(r["url"]).netloc.lower().removeprefix("www.")
        if any(b in host for b in NOT_OFFICIAL):
            continue
        squashed = host.replace("-", "")
        if tokens and any(t in squashed for t in tokens):
            return _site_root(r["url"])
    return None


def _classify(item: dict, cfg: dict) -> str | None:
    text = " ".join([item.get("title", ""), item.get("product_type", ""), " ".join(item.get("tags", []))]).lower()
    if any(t in text for t in cfg.get("exclude_terms", [])):
        return None
    cat = not cfg.get("category_terms") or any(t in text for t in cfg["category_terms"])
    if not cat:
        return None
    return "item" if any(t in text for t in cfg.get("item_terms", [])) else "category"


def _candidate_pages(home_html: str, base: str, hints: list[str], limit: int) -> list[str]:
    scored = []
    for url, text in X.links(home_html, base):
        hay = (urllib.parse.urlsplit(url).path + " " + text).lower()
        score = sum(hay.count(h) for h in hints)
        if score:
            scored.append((score, -len(url), url))
    return [u for _, _, u in sorted(scored, reverse=True)[:limit]]


def gather_items(fetcher: Fetcher, base: str, cfg: dict, log: list, entity_name: str) -> tuple[list[dict], list[str], str | None]:
    """Returns (items, pages_used, currency)."""
    pages: list[str] = []
    home = fetcher.get(base + "/")
    if not home.ok:
        raise ConnectionError(f"home page returned HTTP {home.status}")
    pages.append(home.url)
    hints = cfg.get("page_hints", [])
    items: list[dict] = []
    currency = None

    if X.is_shopify(home.text):
        currency = X.shopify_currency(home.text)
        handles = []
        for url, _ in X.links(home.text, base):
            m = re.search(r"/collections/([^/?#]+)", url)
            if m and any(h in m.group(1).lower() for h in hints) and m.group(1) not in handles:
                handles.append(m.group(1))
        endpoints = [f"{base}/collections/{h}/products.json?limit=250" for h in handles[:4]]
        endpoints += [f"{base}/products.json?limit=250&page={n}" for n in (1, 2, 3)]
        for ep in endpoints:
            try:
                r = fetcher.get(ep)
            except (FetchBlocked, ConnectionError) as e:
                log.append({"step": "fetch", "entity": entity_name, "url": ep, "status": "skipped", "detail": type(e).__name__})
                continue
            if not r.ok:
                continue
            got = X.shopify_products(r.text, base, currency)
            if not got:
                if "page=" in ep:
                    break
                continue
            pages.append(ep)
            items += got
    if not items:
        items += X.jsonld_products(home.text)
        for url in _candidate_pages(home.text, base, hints, cfg.get("max_pages", 6)):
            try:
                r = fetcher.get(url)
            except (FetchBlocked, ConnectionError) as e:
                log.append({"step": "fetch", "entity": entity_name, "url": url, "status": "skipped", "detail": type(e).__name__})
                continue
            if not r.ok:
                continue
            pages.append(url)
            found = X.jsonld_products(r.text)
            if not found:
                text = X.visible_text(r.text)
                for pm in X.price_mentions(text, cfg.get("category_terms", []) + cfg.get("item_terms", [])):
                    found.append({"title": pm["context"], "price": pm["price"], "currency": cfg.get("currency"),
                                  "description": "", "tags": [], "url": url, "source": "page-text"})
            for f in found:
                f.setdefault("url", url)
            items += found
    # de-duplicate
    seen, uniq = set(), []
    for it in items:
        k = (it.get("url"), it.get("title"), it.get("price"))
        if k not in seen:
            seen.add(k)
            uniq.append(it)
    return uniq, pages, currency


def llm_items(llm: LLM, fetcher: Fetcher, pages: list[str], cfg: dict, usage: Usage) -> list[dict]:
    """Ask the LLM to list priced items from page text; keep only prices printed verbatim on the page."""
    out = []
    for url in pages[:3]:
        try:
            r = fetcher.get(url)
        except (FetchBlocked, ConnectionError):
            continue
        text = X.visible_text(r.text)[:12000]
        if not text:
            continue
        try:
            res = llm.json("List every product on this page that has a printed price. Copy titles and prices exactly; "
                           "do not estimate. Mark is_item=true only if the title says it is " + "/".join(cfg.get("item_terms", [])) + ".",
                           text, '{"items": [{"title": str, "price_text": str, "is_item": bool}]}', usage)
        except (ProviderError, ValueError):
            continue
        for it in res.get("items", []):
            pt = str(it.get("price_text", ""))
            if not pt or pt not in text:
                continue  # hallucination guard
            pm = X.price_mentions(pt if any(s in pt.lower() for s in ("₹", "rs", "inr", "lakh")) else "₹" + pt, [])
            if pm:
                out.append({"title": it.get("title", ""), "price": pm[0]["price"], "currency": cfg.get("currency"),
                            "tags": [], "url": url, "source": "llm-verified"})
    return out


def enrich_entity(store: Store, project: dict, profile: dict, entity: dict, fetcher: Fetcher, llm: LLM,
                  search: Search, usage: Usage, log: list) -> dict:
    cfg = profile.get("enrichment") or {}
    if not cfg:
        log.append({"step": "enrich", "entity": entity["name"], "status": "skipped", "detail": "profile has no enrichment config"})
        return {"skipped": True}
    site = find_official_site(entity, search, usage, log)
    if not site:
        log.append({"step": "enrich", "entity": entity["name"], "status": "no_site"})
        return {"site": None}
    try:
        items, pages, currency = gather_items(fetcher, site, cfg, log, entity["name"])
    except FetchBlocked:
        log.append({"step": "enrich", "entity": entity["name"], "status": "blocked", "detail": f"robots.txt disallows {site}"})
        return {"site": site, "blocked": True}
    except ConnectionError as e:
        log.append({"step": "enrich", "entity": entity["name"], "status": "failed", "detail": str(e)})
        return {"site": site, "error": str(e)}
    if not items and llm.name != "none":
        items = llm_items(llm, fetcher, pages, cfg, usage)

    want_cur = cfg.get("currency", "INR")
    lo_ok, hi_ok = cfg.get("min_plausible", 0), cfg.get("max_plausible", 10**12)
    usable, skipped_currency = [], 0
    for it in items:
        if it.get("currency") and it["currency"] != want_cur:
            skipped_currency += 1
            continue
        if lo_ok <= it["price"] <= hi_ok:
            it["class"] = _classify(it, cfg)
            if it["class"]:
                usable.append(it)

    if not store.get("entities", entity["id"]).get("official_url"):
        store.update("entities", entity["id"], {"official_url": site})
    store.insert("sources", {"project_id": project["id"], "url": site + "/", "title": f"{entity['name']} — official site",
                             "source_type": "official", "publisher": entity["name"],
                             "accessed_at": date.today().isoformat(), "reliability": "high"}, or_ignore=True)
    sid = store.one("SELECT id FROM sources WHERE project_id=? AND url=?", [project["id"], site + "/"])["id"]

    main = [i for i in usable if i["class"] == "item"]
    cat = [i for i in usable if i["class"] == "category"]
    item_word = (cfg.get("item_terms") or ["item"])[0]
    cat_word = (cfg.get("category_terms") or ["items"])[0]
    cur_note = "" if currency or all(i.get("currency") for i in usable) else " Currency not stated on the site; assumed " + want_cur + "."
    fmt = _fmt(want_cur)
    result = {"site": site, "pages": len(pages), "items": len(usable), "main_items": len(main)}

    if main:
        prices = sorted(i["price"] for i in main)
        conf = "high" if len(main) >= 3 and not cur_note else "medium"
        fid = _finding(store, project["id"], entity["id"], "commercial", cfg.get("price_field", "price"),
                       f"Official site lists {len(main)} {item_word} {cat_word}{'s' if len(main) != 1 else ''} from {fmt(prices[0])} to {fmt(prices[-1])}.{cur_note}",
                       sid, "verified_fact", conf, "verified",
                       {"min": prices[0], "max": prices[-1], "n": len(main), "examples": [i["url"] for i in main[:5]]})
        ent = store.get("entities", entity["id"])
        attrs = dict(ent["attributes"] or {})
        attrs[cfg["price_field"]] = {"min": int(prices[0]), "max": int(prices[-1]), "confidence": conf, "basis": "evidence",
                                     "finding_ids": [fid], "source": "official site", "n": len(main)}
        store.update("entities", entity["id"], {"attributes": attrs})
        result["price"] = attrs[cfg["price_field"]]
    elif cat:
        prices = sorted(i["price"] for i in cat)
        _finding(store, project["id"], entity["id"], "commercial", cfg.get("price_field", "price"),
                 f"Official site shows no items labelled '{item_word}'. Other {cat_word}s run {fmt(prices[0])}–{fmt(prices[-1])}; "
                 f"these may be lighter pieces, so they are not used as the {item_word} price.",
                 sid, "official_claim", "medium", "verified", {"min": prices[0], "max": prices[-1], "n": len(cat)})
    else:
        _finding(store, project["id"], entity["id"], "commercial", cfg.get("price_field", "price"),
                 f"No {cat_word} prices are published on the official site ({len(pages)} page(s) checked).",
                 sid, "unavailable", "low", "unverified")
    if skipped_currency:
        log.append({"step": "enrich", "entity": entity["name"], "detail": f"{skipped_currency} item(s) skipped: not priced in {want_cur}"})

    # Collection items and attribute tags from the brand's own product text
    vocab = profile.get("attribute_vocabulary", {})
    syn = cfg.get("attribute_synonyms", {})
    chosen = (main or cat)[:12]
    merged: dict[str, set] = {}
    store.execute("DELETE FROM collection_items WHERE entity_id=? AND price_note='official site'", [entity["id"]])
    for it in chosen:
        tags = X.tag_text(" ".join([it.get("title", ""), it.get("description", ""), " ".join(it.get("tags", []))]), vocab, syn)
        for k, vs in tags.items():
            merged.setdefault(k, set()).update(vs)
        store.insert("collection_items", {"entity_id": entity["id"], "title": it["title"][:200],
                                          "description": (it.get("description") or "")[:400], "attributes": tags,
                                          "price_inr": int(it["price"]), "price_note": "official site", "source_id": sid,
                                          "image_permitted": 0})
    if merged:
        tf = _finding(store, project["id"], entity["id"], "collection", "attributes",
                      "Brand's product descriptions mention: " + "; ".join(f"{k.replace('_', ' ')}: {', '.join(sorted(v)).replace('_', ' ')}" for k, v in sorted(merged.items())) + ".",
                      sid, "official_claim", "medium", "verified", {k: sorted(v) for k, v in merged.items()})
        ent = store.get("entities", entity["id"])
        attrs = dict(ent["attributes"] or {})
        tags = {k: list(v) for k, v in (attrs.get("tags") or {}).items()}
        for k, vs in merged.items():
            tags[k] = sorted(set(tags.get(k, [])) | vs)
        attrs["tags"] = tags
        attrs["tag_basis"] = "evidence"
        attrs["tag_finding_ids"] = list(dict.fromkeys((attrs.get("tag_finding_ids") or []) + [tf]))
        store.update("entities", entity["id"], {"attributes": attrs})
        result["tags"] = {k: sorted(v) for k, v in merged.items()}
    log.append({"step": "enrich", "entity": entity["name"], "status": "ok", **{k: v for k, v in result.items() if k in ("site", "pages", "items", "main_items")}})
    return result


def _fmt(currency: str):
    def f(v: float) -> str:
        if currency == "INR":
            return f"₹{v / 100000:.2f}".rstrip("0").rstrip(".") + "L" if v >= 100000 else f"₹{int(v):,}"
        return f"{currency} {v:,.0f}"
    return f
