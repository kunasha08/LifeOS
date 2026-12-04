"""Presence verification, local discovery and review signals via a Places provider.

Generic over profiles: the location centre, radii, discovery queries and
review themes come from the profile. Verification is distance-based: a
listing within `radius_m` of the centre counts as *at* the location, within
`adjacent_radius_m` as *adjacent*, anything further as *elsewhere*.
"""
from __future__ import annotations

import math
from datetime import date

from ..providers import Places, ProviderError, Usage
from ..store import Store, normalize_name


def distance_m(lat1, lng1, lat2, lng2) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def name_match(a: str, b: str) -> float:
    ta, tb = set(normalize_name(a).split()), set(normalize_name(b).split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def scope_of(profile: dict) -> dict:
    g = profile.get("geographic_scope", {})
    c = g.get("center")
    return {"center": c, "radius": g.get("radius_m", 150), "adjacent": g.get("adjacent_radius_m", g.get("radius_m", 150) * 2.5),
            "place": g.get("default_place", "")}


def relation(place: dict, scope: dict) -> tuple[str, float | None]:
    c = scope["center"]
    if not c or place.get("lat") is None:
        return "unknown", None
    d = distance_m(c["lat"], c["lng"], place["lat"], place["lng"])
    return ("at" if d <= scope["radius"] else "adjacent" if d <= scope["adjacent"] else "elsewhere"), d


def _source(store: Store, project_id: str, place: dict) -> str:
    url = place["maps_url"]
    store.insert("sources", {"project_id": project_id, "url": url, "title": f"Google Maps — {place['name']}",
                             "source_type": "review_platform", "publisher": "Google Maps",
                             "accessed_at": date.today().isoformat(), "reliability": "medium"}, or_ignore=True)
    return store.one("SELECT id FROM sources WHERE project_id=? AND url=?", [project_id, url])["id"]


def _finding(store, project_id, entity_id, category, field, content, source_id, etype, conf, ver, value=None):
    return store.insert("research_findings", {
        "project_id": project_id, "entity_id": entity_id, "category": category, "field": field, "content": content,
        "value": value, "source_id": source_id, "evidence_type": etype, "confidence": conf, "verification_status": ver})["id"]


def upsert_assessment(store: Store, entity_id: str, criterion_id: str, rating, basis: str, rationale: str, finding_ids: list):
    """Research may refresh its own ratings but never overwrites one the user set."""
    cur = store.one("SELECT * FROM evaluation_criteria WHERE entity_id=? AND criterion_id=?", [entity_id, criterion_id])
    row = {"entity_id": entity_id, "criterion_id": criterion_id, "rating": rating, "basis": basis,
           "rationale": rationale, "finding_ids": finding_ids, "assessed_by": "research"}
    if cur and cur["assessed_by"] == "user":
        return cur
    return store.update("evaluation_criteria", cur["id"], row) if cur else store.insert("evaluation_criteria", row)


# -- reviews --------------------------------------------------------------------------
def review_themes(reviews: list[dict], lexicon: dict[str, list[str]]) -> list[dict]:
    counts: dict[tuple[str, str], int] = {}
    for rv in reviews:
        text = (rv.get("text") or "").lower()
        r = rv.get("rating") or 3
        pol = "positive" if r >= 4 else "negative" if r <= 2 else "neutral"
        if pol == "neutral":
            continue
        for theme, words in lexicon.items():
            if any(w in text for w in words):
                counts[(theme, pol)] = counts.get((theme, pol), 0) + 1
    return [{"theme": t, "polarity": p, "mentions": n} for (t, p), n in sorted(counts.items(), key=lambda x: -x[1])]


def rating_to_scale(rating: float | None, count: int | None, themes: list[dict], min_count: int = 10) -> float | None:
    """Map a public rating to the 1–5 criterion scale. Volume only gates reliability; it never adds points."""
    if rating is None or (count or 0) < min_count:
        return None
    r = 4.5 if rating >= 4.7 else 4.0 if rating >= 4.4 else 3.5 if rating >= 4.0 else 3.0 if rating >= 3.5 else 2.0
    neg = sum(t["mentions"] for t in themes if t["polarity"] == "negative")
    pos = sum(t["mentions"] for t in themes if t["polarity"] == "positive")
    if neg and neg >= pos:
        r -= 0.5
    return max(1.0, r)


def record_place(store: Store, project_id: str, profile: dict, entity: dict, place: dict, rel: str, dist: float | None) -> dict:
    sid = _source(store, project_id, place)
    where = {"at": f"inside {scope_of(profile)['place']}", "adjacent": f"next to {scope_of(profile)['place']}",
             "elsewhere": "away from the target location", "unknown": "at an unknown distance"}[rel]
    dtxt = f" ({dist:.0f} m from the centre)" if dist is not None else ""
    pf = _finding(store, project_id, entity["id"], "presence", "address",
                  f"Google Places lists '{place['name']}' at {place['address']}{dtxt}, {where}; status {place.get('status') or 'unknown'}.",
                  sid, "third_party", "medium", "verified",
                  {"place_id": place["place_id"], "lat": place["lat"], "lng": place["lng"], "relation": rel, "distance_m": dist})
    if rel in ("at", "adjacent") and not store.one(
            "SELECT id FROM entity_locations WHERE entity_id=? AND address=?", [entity["id"], place["address"]]):
        store.insert("entity_locations", {"entity_id": entity["id"], "address": place["address"], "relation": rel, "source_id": sid})

    out = {"presence_finding": pf}
    enr = profile.get("enrichment", {})
    if place.get("rating") is not None and rel in ("at", "adjacent"):
        themes = review_themes(place.get("reviews", []), enr.get("review_themes", {}))
        pos = [t["theme"] for t in themes if t["polarity"] == "positive"][:3]
        neg = [t["theme"] for t in themes if t["polarity"] == "negative"][:3]
        n_rev = len(place.get("reviews", []))
        summary = f"Google rating {place['rating']} from {place['rating_count']} ratings."
        if n_rev:
            summary += f" In the {n_rev} most relevant reviews: " + (
                "; ".join(x for x in [f"praise for {', '.join(pos)}" if pos else "", f"complaints about {', '.join(neg)}" if neg else ""] if x)
                or "no recurring themes") + "."
        rf = _finding(store, project_id, entity["id"], "customer_experience", "reviews", summary, sid,
                      "customer_reported", "medium", "verified", {"rating": place["rating"], "count": place["rating_count"]})
        store.execute("DELETE FROM reviews WHERE entity_id=? AND platform='Google Maps'", [entity["id"]])
        store.insert("reviews", {"entity_id": entity["id"], "source_id": sid, "platform": "Google Maps",
                                 "rating": place["rating"], "rating_count": place["rating_count"],
                                 "summary": summary, "themes": themes})
        crit = enr.get("review_criterion", "customer_experience")
        scaled = rating_to_scale(place["rating"], place["rating_count"], themes, enr.get("min_review_count", 10))
        if scaled is not None and any(c["id"] == crit for c in profile["evaluation"]["criteria"]):
            upsert_assessment(store, entity["id"], crit, scaled, "evidence",
                              f"Google {place['rating']} from {place['rating_count']} ratings"
                              + (f"; complaints about {', '.join(neg)}" if neg else "") + ".", [rf])
        out["review_finding"] = rf
    if place.get("website") and not entity.get("official_url"):
        store.update("entities", entity["id"], {"official_url": place["website"]})
    return out


# -- verify ---------------------------------------------------------------------------
def verify_entity(store: Store, project: dict, profile: dict, entity: dict, places: Places, usage: Usage, log: list) -> dict:
    sc = scope_of(profile)
    if not sc["center"]:
        log.append({"step": "verify", "entity": entity["name"], "status": "skipped", "detail": "profile has no geographic centre"})
        return {"skipped": True}
    results = places.search(f"{entity['name']} {sc['place']}", sc["center"], sc["adjacent"], usage)
    matches = [p for p in results if name_match(entity["name"], p["name"]) >= 0.6]
    if not matches:
        _finding(store, project["id"], entity["id"], "presence", "verified_current",
                 "No Google Places listing with a matching name was found near the location.", None,
                 "unavailable", "low", "unverified")
        if entity["discovery_status"] in ("verified",):
            store.update("entities", entity["id"], {"discovery_status": "likely",
                                                   "notes": _note(entity, "Not found on Google Places near the location; confirm.")})
        log.append({"step": "verify", "entity": entity["name"], "status": "no_match"})
        return {"relation": None}
    ranked = sorted(((relation(p, sc), p) for p in matches), key=lambda x: (x[0][1] is None, x[0][1] or 0))
    (rel, dist), best = ranked[0]
    rec = record_place(store, project["id"], profile, entity, best, rel, dist)
    changes: dict = {}
    if best.get("status") == "CLOSED_PERMANENTLY" and rel in ("at", "adjacent"):
        changes = {"discovery_status": "out_of_scope", "in_scope": 0,
                   "notes": _note(entity, "Google lists this store as permanently closed.")}
    elif rel == "at":
        changes = {"discovery_status": "verified", "in_scope": 1}
    elif rel == "adjacent":
        changes = {"discovery_status": "verified", "in_scope": 1,
                   "notes": _note(entity, f"In the connected/adjacent block (~{dist:.0f} m from the centre).")}
    elif rel == "elsewhere":
        km = dist / 1000
        changes = {"notes": _note(entity, f"Nearest Google listing is {km:.1f} km from the location; no store found in the complex.")}
        if entity["discovery_status"] in ("likely", "unverified", "verified"):
            changes["discovery_status"] = "unverified"
    if changes:
        store.update("entities", entity["id"], changes)
    log.append({"step": "verify", "entity": entity["name"], "status": "ok", "relation": rel,
                "distance_m": round(dist) if dist is not None else None})
    return {"relation": rel, "distance_m": dist, **rec}


def _note(entity: dict, text: str) -> str:
    cur = entity.get("notes") or ""
    return text if not cur else (cur if text in cur else f"{cur} {text}")


# -- discover ---------------------------------------------------------------------------
def discover_places(store: Store, project: dict, profile: dict, places: Places, usage: Usage, log: list) -> dict:
    from .discovery import upsert_entity
    sc = scope_of(profile)
    d = profile["discovery"]
    queries = d.get("places_queries") or []
    if not sc["center"] or not queries:
        log.append({"step": "places_discovery", "status": "skipped", "detail": "profile has no centre or places queries"})
        return {"skipped": True}
    exclude_types = set(d.get("places_exclude_types", []))
    include_types = set(d.get("places_include_types", []))
    seen, created, considered = set(), 0, 0
    for q in queries:
        try:
            results = places.search(f"{q} {sc['place']}", sc["center"], sc["adjacent"], usage, max_pages=2)
        except ProviderError as e:
            log.append({"step": "places_search", "query": q, "status": "failed", "detail": str(e)})
            continue
        log.append({"step": "places_search", "query": q, "status": "ok", "results": len(results)})
        for p in results:
            if p["place_id"] in seen:
                continue
            seen.add(p["place_id"])
            types = set(p.get("types", []))
            if types & exclude_types or (include_types and not types & include_types):
                continue
            rel, dist = relation(p, sc)
            if rel not in ("at", "adjacent"):
                continue
            considered += 1
            ent, new = upsert_entity(store, project["id"],
                                     {"name": _clean_place_name(p["name"], sc["place"]), "kind": d.get("places_default_kind", "unknown"),
                                      "at_location": "yes" if rel == "at" else "adjacent", "address": p["address"]},
                                     None, d.get("stale_after_months", 24), date.today().isoformat())
            created += new
            if new and rel == "adjacent":
                store.update("entities", ent["id"], {"discovery_status": "verified"})
            record_place(store, project["id"], profile, store.get("entities", ent["id"]), p, rel, dist)
    log.append({"step": "places_discovery", "status": "done", "places_in_scope": considered, "new_entities": created})
    return {"considered": considered, "created": created}


def _clean_place_name(name: str, place: str) -> str:
    """'Falguni Shane Peacock - Ambawatta' → 'Falguni Shane Peacock'."""
    first = place.split(",")[0].strip().lower()
    out = name
    for sep in (" - ", " – ", ", ", " | ", " ("):
        if sep in out:
            head, tail = out.split(sep, 1)
            tl = tail.lower()
            if first.split()[0] in tl or any(w in tl for w in ("flagship", "store", "mehrauli", "delhi", "new delhi")):
                out = head
    return out.strip(" .").strip() or name
