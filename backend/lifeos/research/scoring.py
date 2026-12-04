"""Profile-driven, explainable scoring.

Three generic methods, chosen per criterion in the profile:

* range_fit        numeric entity range vs a preference range (budget, capacity)
* attribute_match  entity vocabulary tags vs liked/disliked preference values
* assessed         a rating recorded by research (with evidence), an LLM, or the user

Honesty rules:
* Unknown criteria are not guessed. The total is reported as a range: the
  low end assumes every unknown is the worst rating, the high end the best.
  'mid' (used for ranking) is the centre of that range.
* Scores are rounded to one decimal and mapped to a band; we do not claim
  more precision than the evidence supports.
* Each criterion carries its basis (evidence | inference | unknown).
* Volume neutrality: review counts and number of sources never enter a
  rating, so brands with more online content do not score higher for it.
"""
from __future__ import annotations

LO, HI, NEUTRAL = 1.0, 5.0, 3.0
BANDS = [(4.25, "Strong match"), (3.5, "Good match"), (2.75, "Possible"), (0.0, "Weak match")]


def band(x: float | None) -> str:
    if x is None:
        return "Insufficient data"
    return next(label for cut, label in BANDS if x >= cut)


def _clamp(x: float) -> float:
    return max(LO, min(HI, x))


# -- range_fit ---------------------------------------------------------------
def range_fit(entity_range: dict | None, pref: dict | None, mode: str = "within") -> dict:
    """entity_range / pref: {"min": n, "max": n}. mode 'within' (budget) or 'covers' (capacity)."""
    if not entity_range or entity_range.get("min") is None:
        return {"rating": None, "basis": "unknown", "rationale": "No reliable price/range data found."}
    if not pref or pref.get("max") is None:
        return {"rating": None, "basis": "unknown", "rationale": "No preference range set."}
    elo, ehi = entity_range["min"], entity_range.get("max") or entity_range["min"]
    plo, phi = pref.get("min") or 0, pref["max"]

    if mode == "covers":
        if ehi >= phi:
            r, why = 5, "Capacity covers the required number."
        else:
            ratio = ehi / phi
            r = 4 if ratio >= 0.9 else 3 if ratio >= 0.75 else 2 if ratio >= 0.5 else 1
            why = f"Covers about {ratio:.0%} of the requirement."
        return {"rating": float(r), "basis": entity_range.get("basis", "evidence"), "rationale": why}

    if elo <= phi and ehi >= plo:
        if elo <= phi * 0.9:
            r, why = 5, "Known price points sit inside the budget."
        else:
            r, why = 4, "Entry pricing touches the top of the budget; most pieces likely above it."
    elif elo > phi:
        ratio = elo / phi
        r = 3 if ratio <= 1.2 else 2 if ratio <= 1.6 else 1
        why = f"Lowest known bridal price is about {ratio:.1f}x the budget ceiling."
    else:
        r, why = 4, "Known prices are below budget (may mean lighter work; fine to stretch)."
    conf = entity_range.get("confidence", "medium")
    return {"rating": float(r), "basis": entity_range.get("basis", "evidence"),
            "rationale": f"{why} Price confidence: {conf}."}


# -- attribute_match -----------------------------------------------------------
def attribute_match(entity_tags: dict, tag_basis: str, likes: dict, dislikes: dict, attributes: list[str]) -> dict:
    present = {a: entity_tags.get(a) for a in attributes if entity_tags.get(a)}
    if not present:
        return {"rating": None, "basis": "unknown", "rationale": "No style attributes recorded yet."}
    if not any(likes.get(a) or dislikes.get(a) for a in attributes):
        return {"rating": None, "basis": "unknown", "rationale": "No style preferences recorded for these attributes."}
    pos = neg = 0.0
    hits, clashes = [], []
    for a, vals in present.items():
        vals = vals if isinstance(vals, list) else [vals]
        liked, disliked = likes.get(a, {}), dislikes.get(a, {})
        for v in vals:
            w = liked.get(v)
            if w is None and "*" in liked and v != "none":
                w = liked["*"]
            if w:
                pos += w
                hits.append(f"{a.replace('_', ' ')}: {v.replace('_', ' ')}")
            d = disliked.get(v)
            if d:
                neg += d
                clashes.append(f"{a.replace('_', ' ')}: {v.replace('_', ' ')}")
    # 2.5 = no overlap either way; two strong hits ≈ strong alignment; a clash costs more than a hit earns.
    raw = 2.5 + 1.25 * pos - 1.5 * neg
    rating = round(_clamp(raw) * 2) / 2
    parts = []
    if hits:
        parts.append("Matches " + ", ".join(hits[:6]))
    if clashes:
        parts.append("Clashes with " + ", ".join(clashes[:4]))
    if not parts:
        parts.append("No overlap with stated style preferences")
    return {"rating": rating, "basis": tag_basis or "inference", "rationale": "; ".join(parts) + "."}


# -- totals --------------------------------------------------------------------
def score_entity(profile: dict, entity: dict, assessed: dict[str, dict], prefs: dict) -> dict:
    attrs = entity.get("attributes") or {}
    tags = attrs.get("tags", {})
    likes, dislikes, scalars = prefs["likes"], prefs["dislikes"], prefs["scalars"]
    rows = []
    for c in profile["evaluation"]["criteria"]:
        if c["method"] == "range_fit":
            pref = (scalars.get(c["preference_key"]) or {}).get("value")
            res = range_fit(attrs.get(c["entity_field"]), pref, c.get("mode", "within"))
            evidence = (attrs.get(c["entity_field"]) or {}).get("finding_ids", [])
        elif c["method"] == "attribute_match":
            res = attribute_match(tags, attrs.get("tag_basis", "inference"), likes, dislikes, c["attributes"])
            evidence = attrs.get("tag_finding_ids", [])
        else:
            a = assessed.get(c["id"])
            if a and a.get("rating") is not None:
                res = {"rating": float(a["rating"]), "basis": a["basis"], "rationale": a["rationale"]}
                evidence = a.get("finding_ids", [])
            else:
                res = {"rating": None, "basis": "unknown",
                       "rationale": (a or {}).get("rationale") or "Not enough evidence to rate."}
                evidence = []
        rows.append({"criterion_id": c["id"], "label": c["label"], "weight": c["weight"],
                     "method": c["method"], **res, "finding_ids": evidence})

    known = [r for r in rows if r["rating"] is not None]
    kw = sum(r["weight"] for r in known)
    acc = sum(r["weight"] * r["rating"] for r in known)
    unk = 1.0 - kw
    low = round(acc + unk * LO, 1)
    high = round(acc + unk * HI, 1)
    # Ranking uses the midpoint of the plausible range (unknowns at the neutral
    # 3.0). This neither rewards sparse evidence (a known-only average would
    # inflate an entity with two great facts) nor punishes it (filling
    # unknowns with 1 would favour brands with more online content).
    mid = round(acc + unk * NEUTRAL, 1) if kw else None
    return {
        "entity_id": entity["id"],
        "criteria": rows,
        "known_average": round(acc / kw, 1) if kw else None,
        "score_mid": mid,
        "score_low": low,
        "score_high": high,
        "band": band(mid),
        "coverage": round(kw, 2),
        "known_criteria": len(known),
        "missing": [r["label"] for r in rows if r["rating"] is None],
        "inferred": [r["label"] for r in rows if r["basis"] == "inference"],
    }
