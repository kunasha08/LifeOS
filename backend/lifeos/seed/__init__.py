"""Loads recorded research into the store through the same tables a live run writes."""
from __future__ import annotations

from ..store import normalize_name, now


def load_ambawatta(app, user_id: str = "u_default") -> str:
    from . import ambawatta as A

    for scope, key, value, kind, conf, prov in A.PREFERENCES:
        app.prefs.set(user_id, scope, key, value, kind=kind, confidence=conf, provenance=prov)

    proj = app.s.insert("research_projects", {
        "user_id": user_id, "profile_id": A.PROJECT["profile_id"], "name": A.PROJECT["name"],
        "request_text": A.PROJECT["request_text"], "requirements": A.PROJECT["requirements"],
        "requirements_confirmed": 1, "status": "active"})
    pid = proj["id"]

    src_ids = {}
    for key, (url, title, stype, pub, published, rel) in A.S.items():
        r = app.s.insert("sources", {"project_id": pid, "url": url, "title": title, "source_type": stype,
                                     "publisher": pub, "published_at": published, "accessed_at": A.ACCESSED,
                                     "reliability": rel})
        src_ids[key] = r["id"]

    run_log = [{"step": "seed", "status": "done",
                "detail": f"Loaded {len(A.ENTITIES)} entities and {len(A.S)} sources researched on {A.ACCESSED}."}]

    specs = [dict(x) for x in A.ENTITIES]
    for spec in specs:
        _apply_revision(spec, getattr(A, "REVISIONS", {}).get(spec["name"]))
    for spec in specs:
        addr, relation, addr_src = spec["address"]
        attrs = {"tags": spec.get("tags", {}), "tag_basis": "inference"}
        e = app.s.insert("entities", {
            "project_id": pid, "name": spec["name"], "normalized_name": normalize_name(spec["name"]),
            "kind": spec["kind"], "discovery_status": spec["status"],
            "in_scope": 0 if spec["status"] == "out_of_scope" else 1,
            "official_url": spec.get("official_url"), "summary": spec.get("summary"), "notes": spec.get("notes"),
            "first_seen_source_id": src_ids.get(addr_src), "discovered_at": A.ACCESSED, "attributes": attrs})
        app.s.insert("entity_locations", {"entity_id": e["id"], "address": addr, "relation": relation,
                                          "source_id": src_ids.get(addr_src)})
        fids = []
        for cat, field, content, skey, etype, conf, ver in spec.get("findings", []):
            f = app.s.insert("research_findings", {
                "project_id": pid, "entity_id": e["id"], "category": cat, "field": field, "content": content,
                "source_id": src_ids.get(skey) if skey else None, "evidence_type": etype, "confidence": conf,
                "verification_status": ver})
            fids.append(f["id"])
        price = spec.get("price")
        if price:
            attrs["bridal_price_inr"] = {"min": price["min"], "max": price["max"], "confidence": price["confidence"],
                                         "basis": "evidence", "finding_ids": [fids[i] for i in price["findings"]]}
        attrs["tag_finding_ids"] = [fids[i] for i, f in enumerate(spec.get("findings", []))
                                    if f[0] in ("brand_identity", "collection")]
        app.s.update("entities", e["id"], {"attributes": attrs})
        for platform, rating, count, summary, skey, themes in spec.get("reviews", []):
            app.s.insert("reviews", {"entity_id": e["id"], "source_id": src_ids.get(skey), "platform": platform,
                                     "rating": rating, "rating_count": count, "summary": summary, "themes": themes})
        for crit, (rating, basis, why, idx) in spec.get("assess", {}).items():
            app.s.insert("evaluation_criteria", {"entity_id": e["id"], "criterion_id": crit, "rating": rating,
                                                 "basis": basis, "rationale": why,
                                                 "finding_ids": [fids[i] for i in idx], "assessed_by": "research"})
        for title, desc, tags, price_inr, note, skey in spec.get("items", []):
            app.s.insert("collection_items", {"entity_id": e["id"], "title": title, "description": desc,
                                              "attributes": tags, "price_inr": price_inr, "price_note": note,
                                              "source_id": src_ids.get(skey), "image_permitted": 0})

    app.s.insert("research_runs", {"project_id": pid, "kind": "seed", "status": "done", "log": run_log,
                                   "usage": {"note": "Researched interactively by Claude with web search; not billed to LifeOS."},
                                   "attempts": 1})
    app.rescore(pid)
    return pid


def _apply_revision(spec: dict, rev: dict | None) -> None:
    """Apply a later research pass to an entity spec. 'new:k' refers to the k-th added finding."""
    if not rev:
        return
    base = len(spec.get("findings", []))
    spec["findings"] = list(spec.get("findings", [])) + list(rev.get("add_findings", []))
    resolve = lambda i: base + int(i.split(":")[1]) if isinstance(i, str) else i
    for k in ("status", "notes", "summary", "kind", "address", "tags", "official_url"):
        if k in rev:
            spec[k] = rev[k]
    if "price" in rev:
        pf = rev.get("price_findings")
        spec["price"] = {**rev["price"], "findings": [resolve(pf)] if pf is not None else []}
    if "g" in rev:
        rating, count = rev["g"][:2]
        spec["findings"].append(("customer_experience", "reviews", f"Google Maps rating {rating} from {count} ratings.",
                                 "gmaps", "customer_reported", "medium", "verified"))
        spec["reviews"] = [r for r in spec.get("reviews", []) if not r[0].startswith("Google")] + \
                          [("Google Maps", rating, count, "Aggregate rating at the Ambawatta store.", "gmaps", [])]
    if "assess" in rev:
        a = dict(spec.get("assess", {}))
        for crit, (r, basis, why, idx) in rev["assess"].items():
            a[crit] = (r, basis, why, [resolve(i) for i in idx])
        spec["assess"] = a
