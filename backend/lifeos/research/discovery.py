"""Steps 2–4: market discovery, source collection and structured extraction.

Generic over profiles: queries, entity kinds and verification rules all
come from profile['discovery']. The same function discovers designer stores
in Mehrauli or banquet halls in Noida.
"""
from __future__ import annotations

from datetime import date, datetime

from ..providers import LLM, ProviderError, Search, Usage
from ..store import Store, normalize_name, now

ENTITY_SCHEMA = (
    '{"entities": [{"name": str, "kind": str, "address": str|null, '
    '"at_location": "yes"|"adjacent"|"no"|"unclear", "source_url": str, '
    '"evidence": str (your own paraphrase, max 25 words), "official_url": str|null}]}'
)


def classify_source(url: str, official_hosts: set[str]) -> tuple[str, str]:
    host = url.split("/")[2].lower() if "://" in url else url
    host = host.removeprefix("www.")
    if host in official_hosts:
        return "official", "high"
    if any(h in host for h in ("magicpin", "wedmegood", "weddingwire", "google", "justdial", "wanderlog")):
        return "review_platform", "medium"
    if any(h in host for h in ("aninews", "business-standard", "theprint", "outlookindia", "harpersbazaar",
                               "fashionnetwork", "elledecor", "indianretailer", "vogue")):
        return "press", "high"
    if any(h in host for h in ("azafashions", "perniaspopupshop", "nykaa")):
        return "marketplace", "medium"
    return "blog", "low"


def upsert_entity(store: Store, project_id: str, cand: dict, source_id: str, stale_months: int,
                  published_at: str | None) -> tuple[dict, bool]:
    """Insert a candidate or attach it to the existing duplicate. Returns (entity, created)."""
    key = normalize_name(cand["name"])
    existing = find_duplicate(store, project_id, key)
    at = cand.get("at_location", "unclear")
    fresh = _is_fresh(published_at, stale_months)
    if existing:
        if at == "yes" and fresh and existing["discovery_status"] == "unverified":
            store.update("entities", existing["id"], {"discovery_status": "verified"})
        return existing, False
    status = "out_of_scope" if at == "no" else ("verified" if at == "yes" and fresh else "unverified")
    e = store.insert("entities", {
        "project_id": project_id, "name": cand["name"].strip(), "normalized_name": key,
        "kind": cand.get("kind") or "unknown", "discovery_status": status, "in_scope": int(at != "no"),
        "official_url": cand.get("official_url"), "attributes": {}, "first_seen_source_id": source_id,
        "discovered_at": now(),
    })
    if cand.get("address"):
        store.insert("entity_locations", {"entity_id": e["id"], "address": cand["address"],
                                          "relation": {"yes": "at", "adjacent": "adjacent"}.get(at, "elsewhere"),
                                          "source_id": source_id})
    return e, True


def find_duplicate(store: Store, project_id: str, key: str) -> dict | None:
    """Exact normalised match, else token-subset match ('rimple harpreet' ⊂
    'rimple harpreet narula') when the shorter name has at least two tokens."""
    exact = store.one("SELECT * FROM entities WHERE project_id=? AND normalized_name=?", [project_id, key])
    if exact:
        return exact
    toks = set(key.split())
    if len(toks) < 2:
        return None
    for e in store.all("SELECT * FROM entities WHERE project_id=?", [project_id]):
        other = set(e["normalized_name"].split())
        if len(other) >= 2 and (toks <= other or other <= toks):
            return e
    return None


def _is_fresh(published_at: str | None, months: int) -> bool:
    if not published_at:
        return False
    try:
        d = datetime.fromisoformat(published_at[:10]).date()
    except ValueError:
        return False
    return (date.today() - d).days <= months * 30.5


def run_discovery(store: Store, project: dict, profile: dict, llm: LLM, search: Search,
                  usage: Usage, log: list) -> dict:
    if search.name == "none":
        log.append({"step": "discovery", "status": "skipped", "detail": "No search provider configured (set TAVILY_API_KEY or BRAVE_API_KEY)."})
        return {"skipped": True}
    place = project["requirements"].get("location") or profile["geographic_scope"].get("default_place")
    official = {normalize_host(e["official_url"]) for e in store.all(
        "SELECT official_url FROM entities WHERE project_id=? AND official_url IS NOT NULL", [project["id"]])}
    created = seen = 0
    for tmpl in profile["discovery"]["queries"]:
        q = tmpl.format(place=place)
        try:
            results = search.search(q, usage)
        except ProviderError as e:
            log.append({"step": "search", "query": q, "status": "failed", "detail": str(e)})
            continue
        log.append({"step": "search", "query": q, "status": "ok", "results": len(results)})
        for r in results:
            stype, rel = classify_source(r["url"], official)
            store.insert("sources", {"project_id": project["id"], "url": r["url"], "title": r["title"][:300],
                                     "source_type": stype, "published_at": r.get("published_at"),
                                     "accessed_at": date.today().isoformat(), "reliability": rel}, or_ignore=True)
        if llm.name == "none":
            log.append({"step": "extract", "status": "skipped", "detail": "No LLM configured; sources saved for later extraction."})
            continue
        snippets = "\n\n".join(f"URL: {r['url']}\nTITLE: {r['title']}\nTEXT: {r['snippet'][:800]}" for r in results)
        try:
            out = llm.json(
                f"From these search results, list every {profile['entity_label']} that the text places at or near "
                f"'{place}'. Allowed kinds: {profile['discovery']['include_entity_kinds']}. Skip kinds: "
                f"{profile['discovery']['exclude_entity_kinds']}. Do not invent entities. Paraphrase; never copy sentences.",
                snippets, ENTITY_SCHEMA, usage)
        except (ProviderError, ValueError) as e:
            log.append({"step": "extract", "query": q, "status": "failed", "detail": str(e)})
            continue
        for cand in out.get("entities", []):
            if not cand.get("name") or cand.get("kind") in profile["discovery"]["exclude_entity_kinds"]:
                continue
            src = store.one("SELECT * FROM sources WHERE project_id=? AND url=?", [project["id"], cand.get("source_url", "")])
            ent, new = upsert_entity(store, project["id"], cand, src["id"] if src else None,
                                     profile["discovery"].get("stale_after_months", 24),
                                     src["published_at"] if src else None)
            seen += 1
            created += new
            store.insert("research_findings", {
                "project_id": project["id"], "entity_id": ent["id"], "category": "presence", "field": "address",
                "content": cand.get("evidence") or f"Listed in search result for '{q}'",
                "value": {"address": cand.get("address"), "at_location": cand.get("at_location")},
                "source_id": src["id"] if src else None,
                "evidence_type": "official_claim" if src and src["source_type"] == "official" else "third_party",
                "confidence": "medium" if src and src["reliability"] != "low" else "low",
                "verification_status": "unverified"})
    log.append({"step": "discovery", "status": "done", "candidates_seen": seen, "new_entities": created})
    return {"seen": seen, "created": created}


def normalize_host(url: str | None) -> str:
    if not url or "://" not in url:
        return ""
    return url.split("/")[2].lower().removeprefix("www.")


def ledger(store: Store, project_id: str, profile: dict) -> dict:
    ents = store.all("SELECT * FROM entities WHERE project_id=? ORDER BY name", [project_id])
    sources = store.all("SELECT * FROM sources WHERE project_id=? ORDER BY source_type, title", [project_id])
    counts = {}
    for e in ents:
        counts[e["discovery_status"]] = counts.get(e["discovery_status"], 0) + 1
    src_per = {r["entity_id"]: r["n"] for r in store.all(
        "SELECT entity_id, COUNT(DISTINCT source_id) n FROM research_findings WHERE project_id=? GROUP BY entity_id", [project_id])}
    min_src = profile["completeness"]["min_sources_per_entity"]
    required = profile["completeness"]["required_dimensions"]
    dims = {}
    for r in store.all("SELECT entity_id, category FROM research_findings WHERE project_id=? AND evidence_type!='unavailable'", [project_id]):
        dims.setdefault(r["entity_id"], set()).add(r["category"])
    gaps = []
    for e in ents:
        if e["discovery_status"] in ("out_of_scope", "duplicate"):
            continue
        missing = [d for d in required if d not in dims.get(e["id"], set())]
        if src_per.get(e["id"], 0) < min_src or missing or e["discovery_status"] != "verified":
            gaps.append({"entity_id": e["id"], "name": e["name"], "status": e["discovery_status"],
                         "sources": src_per.get(e["id"], 0), "missing_dimensions": missing})
    return {
        "counts": counts,
        "total": len(ents),
        "entities": [{"id": e["id"], "name": e["name"], "kind": e["kind"], "status": e["discovery_status"],
                      "duplicate_of": e["duplicate_of"], "notes": e["notes"], "sources": src_per.get(e["id"], 0)} for e in ents],
        "sources_checked": len(sources),
        "sources_by_type": _count(sources, "source_type"),
        "coverage_gaps": gaps,
        "coverage_statement": (
            "Coverage is not claimed to be complete. No public, current, official tenant directory for the "
            "location was found; the list is assembled from brand pages, press and directories, and every "
            "entity shows how it was verified."),
    }


def _count(rows, key):
    out = {}
    for r in rows:
        out[r[key]] = out.get(r[key], 0) + 1
    return out
