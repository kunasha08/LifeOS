"""Step 7: decision-ready outputs, all derived from stored data (no free text invented here)."""
from __future__ import annotations

import re

from ..store import Store


def fmt_inr(n: int | float | None) -> str:
    if n is None:
        return "?"
    if n >= 100_000:
        v = n / 100_000
        return f"₹{v:.2f}".rstrip("0").rstrip(".") + "L"
    return f"₹{int(n):,}"


def generate_shortlist(profile: dict, scored: list[dict], entities: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    """Returns (shortlist, excluded) with reasons. Pure function for testability."""
    lo, hi = profile["output"]["shortlist_size"]
    min_known = profile["completeness"]["min_known_criteria_for_shortlist"]
    budget_ids = {c["id"] for c in profile["evaluation"]["criteria"]
                  if c["method"] == "range_fit" and c["preference_key"].startswith("budget")}
    eligible, excluded = [], []
    for s in scored:
        e = entities[s["entity_id"]]
        if not e["in_scope"] or e["discovery_status"] in ("out_of_scope", "duplicate"):
            excluded.append({**_ref(e, s), "reason": "Outside research scope (" + (e.get("notes") or e["discovery_status"]) + ")."})
            continue
        if e["discovery_status"] == "unverified":
            excluded.append({**_ref(e, s), "reason": "Current presence at the location is not verified; confirm before considering."})
            continue
        budget_row = next((c for c in s["criteria"] if c["criterion_id"] in budget_ids), None)
        crit = next((c for c in profile["evaluation"]["criteria"] if c["id"] in budget_ids), None)
        price_conf = ((e.get("attributes") or {}).get(crit["entity_field"]) or {}).get("confidence") if crit else None
        # A single low-confidence price point never excludes on its own.
        if budget_row and budget_row["rating"] is not None and budget_row["rating"] <= 2 and price_conf != "low":
            excluded.append({**_ref(e, s), "reason": "Price evidence puts it well above budget. " + budget_row["rationale"]})
            continue
        if s["known_criteria"] < min_known:
            excluded.append({**_ref(e, s), "reason": f"Too little evidence to rank (only {s['known_criteria']} criteria known)."})
            continue
        eligible.append(s)
    eligible.sort(key=lambda s: (s["score_mid"] or 0, s["score_low"]), reverse=True)
    picks = eligible[:hi]
    for s in eligible[hi:]:
        excluded.append({**_ref(entities[s["entity_id"]], s), "reason": "Ranked below the shortlist cut-off."})
    shortlist = []
    for i, s in enumerate(picks, 1):
        e = entities[s["entity_id"]]
        strengths = sorted([c for c in s["criteria"] if c["rating"] is not None and c["rating"] >= 4],
                           key=lambda c: -c["weight"] * c["rating"])
        reason = " ".join(f"{c['label']}: {c['rationale'].rstrip('.')}." for c in strengths[:2]) or "Best available evidence among eligible options."
        caveats = [f"{m} unknown" for m in s["missing"]]
        if e["discovery_status"] == "conflicting":
            caveats.append("sources disagree on presence or address")
        if e["discovery_status"] == "likely":
            caveats.append("presence based on a listing or undated report — call to confirm")
        shortlist.append({**_ref(e, s), "position": i, "reason": reason, "caveats": caveats})
    note = None
    if len(shortlist) < lo:
        note = f"Only {len(shortlist)} options met the evidence and budget bar (target {lo}–{hi})."
    if note and shortlist:
        shortlist[-1]["note"] = note
    return shortlist, excluded


def _ref(e, s):
    return {"entity_id": e["id"], "name": e["name"], "kind": e["kind"], "band": s["band"],
            "score_mid": s["score_mid"], "score_low": s["score_low"], "score_high": s["score_high"]}


def vendor_questions(profile: dict, requirements: dict, prefs: dict, score: dict, entity: dict, review_themes: list) -> list[str]:
    b = requirements.get("budget") or {}
    budget = f"{fmt_inr(b.get('min'))}–{fmt_inr(b.get('max'))}" if b.get("max") else "my budget"
    aest = ", ".join(list(prefs["likes"].get("aesthetic", {}))[:3]).replace("_", " ") or "my preferred"
    qs = [q.format(budget=budget, aesthetic=aest) for q in profile["output"]["vendor_questions"]]
    specific = []
    for m in score["missing"]:
        specific.append(f"We couldn't find public information on {m.lower()} — can you share specifics?")
    for t in review_themes:
        if t.get("polarity") == "negative":
            specific.append(f"Some customers mention {t['theme']}. How do you handle that now?")
    return specific + qs


def _unit_key(address: str) -> tuple:
    m = re.search(r"H[\s-]?(\d+)\s*/\s*(\d+)", address or "", re.I)
    return (int(m.group(1)), int(m.group(2))) if m else (999, 999)


def visit_sequence(store: Store, shortlist: list[dict]) -> list[dict]:
    seq = []
    for s in shortlist:
        loc = store.one("SELECT * FROM entity_locations WHERE entity_id=? AND relation IN ('at','adjacent') ORDER BY relation", [s["entity_id"]])
        seq.append({"entity_id": s["entity_id"], "name": s["name"], "address": loc["address"] if loc else "Address not confirmed",
                    "_k": _unit_key(loc["address"] if loc else "")})
    seq.sort(key=lambda x: x["_k"])
    for i, x in enumerate(seq, 1):
        x["order"] = i
        x.pop("_k")
    return seq


def bibliography(store: Store, project_id: str) -> list[dict]:
    rows = store.all(
        """SELECT s.*, COUNT(f.id) AS findings FROM sources s
           LEFT JOIN research_findings f ON f.source_id = s.id
           WHERE s.project_id=? GROUP BY s.id ORDER BY s.reliability, s.source_type, s.title""", [project_id])
    order = {"high": 0, "medium": 1, "low": 2}
    rows.sort(key=lambda r: (order.get(r["reliability"], 3), r["title"]))
    return rows
