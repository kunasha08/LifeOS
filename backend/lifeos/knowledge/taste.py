"""Taste memory: learn what the user likes from their own saved images.

Pipeline (same for a Pinterest export, a browser pass or uploaded images):

1. Route each board to a domain (a research profile, e.g. fashion.bridal)
   using the profile's `triggers` and `taste.board_terms`. Boards that match
   nothing are not stored; the user can map them by hand (or set 'auto' to
   decide pin by pin). Secret boards are skipped unless the user opts in.
2. Tag each pin against that profile's attribute_vocabulary: with a vision
   model when one is configured (basis ai_inference), otherwise from the pin's
   own title/description text (basis text_match). Values outside the
   vocabulary are dropped; the model may also say the pin is irrelevant.
3. Turn recurring tags into preference signals (source 'pinterest'). A value
   counts only if it shows up in at least `min_pins` pins AND in at least
   `min_share` of the tagged pins for that domain; each value contributes at
   most MAX_SIGNALS_PER_VALUE signals, so a big board can't outvote the
   user's own deliberate calibration votes.
4. Preferences.recompute_inferred() does the rest: these become *inferred*
   preferences only (never explicit), shown to the user to confirm or reject.
"""
from __future__ import annotations

import re
from collections import defaultdict

from ..providers import Usage
from ..web.extract import tag_text

SOURCE = "pinterest"
MAX_SIGNALS_PER_VALUE = 5
DEFAULTS = {"min_pins": 3, "min_share": 0.2}


def taste_cfg(profile: dict) -> dict:
    return {**DEFAULTS, **(profile.get("taste") or {})}


def _words(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", (s or "").lower()) + " "


def board_terms(profile: dict) -> list[str]:
    """Words that route a board to this profile. Triggers too generic for board
    names ('designer' on a home-decor board) are listed in taste.ignore_triggers."""
    cfg = taste_cfg(profile)
    ignore = {t.lower() for t in cfg.get("ignore_triggers", [])}
    terms = [t.lower() for t in profile.get("triggers", []) if t.lower() not in ignore]
    return terms + [t.lower() for t in cfg.get("board_terms", [])]


def route_text(text: str, profiles: dict[str, dict]) -> str | None:
    """Domain whose terms appear most often in the text (None if none / tie)."""
    t = _words(text)
    hits = {}
    for prof in profiles.values():
        n = sum(1 for term in board_terms(prof) if f" {term} " in t)
        if n:
            hits[prof["domain"]] = hits.get(prof["domain"], 0) + n
    if not hits:
        return None
    best = sorted(hits.items(), key=lambda kv: -kv[1])
    if len(best) > 1 and best[0][1] == best[1][1]:
        return None
    return best[0][0]


def route_board(board: str | None, profiles: dict[str, dict], board_map: dict[str, str] | None) -> str | None:
    """Domain for a board: user mapping first, then profile terms. 'auto' and
    'skip' are passed through for the caller."""
    bm = {k.strip().lower(): v for k, v in (board_map or {}).items()}
    if board and board.strip().lower() in bm:
        return bm[board.strip().lower()]
    return route_text(board or "", profiles)


def domain_profiles(profiles: dict[str, dict]) -> dict[str, dict]:
    return {p["domain"]: p for p in profiles.values()}


# -- tagging -------------------------------------------------------------------------------
VISION_SYSTEM = (
    "You tag a person's saved inspiration image so their personal assistant can learn their taste. "
    "Use ONLY values from the vocabulary given for the chosen domain; leave an attribute out when it "
    "is not clearly visible (do not guess fabric or technique you cannot see). If the image is not an "
    "example of that domain (e.g. a jewellery close-up on a lehenga board, a quote, a screenshot of text), "
    "set relevant to false.")


def _clean_tags(tags: dict, vocab: dict[str, list[str]]) -> dict[str, list[str]]:
    out = {}
    for attr, vals in (tags or {}).items():
        if attr not in vocab:
            continue
        vals = vals if isinstance(vals, list) else [vals]
        keep = [v for v in (str(x).strip().lower().replace(" ", "_") for x in vals) if v in vocab[attr]]
        if keep:
            out[attr] = sorted(set(keep))
    return out


def tag_pin(pin: dict, candidates: dict[str, dict], llm, usage: Usage) -> dict:
    """Returns {domain, tags, basis, relevant, note}. `candidates` maps domain → profile."""
    text = " ".join(x for x in (pin.get("title"), pin.get("description")) if x)
    r: dict = {}
    if llm is not None and getattr(llm, "name", "none") != "none" and pin.get("image_url"):
        vocab_desc = {d: p["attribute_vocabulary"] for d, p in candidates.items()}
        user = (f"Candidate domains and their vocabularies: {vocab_desc}\n"
                f"Pin title: {pin.get('title') or '-'}\nPin description: {pin.get('description') or '-'}\n"
                f"Board: {pin.get('board') or '-'}")
        hint = '{"domain": "<one of the candidate domains or null>", "relevant": true, ' \
               '"tags": {"<attribute>": ["<value>"]}, "note": "<one short line on what you see>"}'
        try:
            r = llm.vision_json(VISION_SYSTEM, user, [pin["image_url"]], hint, usage)
        except Exception as e:  # noqa: BLE001 — provider, network or JSON errors: fall back to text
            r = {"_error": f"vision failed: {e}"[:200]}
        if not isinstance(r, dict):
            r = {"_error": "vision returned no JSON object"}
        if "_error" not in r:
            domain = r.get("domain") if r.get("domain") in candidates else (
                next(iter(candidates)) if len(candidates) == 1 else None)
            relevant = bool(r.get("relevant", True)) and domain is not None
            tags = _clean_tags(r.get("tags"), candidates[domain]["attribute_vocabulary"]) if relevant else {}
            return {"domain": domain, "tags": tags, "basis": "ai_inference", "relevant": relevant,
                    "note": str(r.get("note") or "")[:200]}
    # text fallback
    err = r.get("_error", "")
    domain = next(iter(candidates)) if len(candidates) == 1 else route_text(text, candidates)
    if domain is None:
        return {"domain": None, "tags": {}, "basis": "none", "relevant": None,
                "note": err or "no domain match in text"}
    prof = candidates[domain]
    syn = (prof.get("enrichment") or {}).get("attribute_synonyms") or {}
    tags = tag_text(text, prof["attribute_vocabulary"], syn) if text else {}
    return {"domain": domain, "tags": tags, "basis": "text_match" if tags else "none", "relevant": True,
            "note": err or ("" if text else "no text on this pin; a vision model is needed to read the image")}


# -- signals ---------------------------------------------------------------------------------
def tally(items: list[dict]) -> tuple[int, dict[tuple[str, str], list[dict]]]:
    tagged = [i for i in items if i["status"] == "tagged" and i["attributes"]]
    counts: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for i in tagged:
        for attr, vals in i["attributes"].items():
            for v in vals:
                if v != "none":
                    counts[(attr, v)].append(i)
    return len(tagged), counts


def rebuild_signals(store, prefs, user_id: str, scope: str, profile: dict) -> dict:
    """Replace this user's Pinterest signals for one scope from the stored pins."""
    cfg = taste_cfg(profile)
    items = store.all("SELECT * FROM taste_items WHERE user_id=? AND scope=?", [user_id, scope])
    n, counts = tally(items)
    store.execute("DELETE FROM preference_signals WHERE user_id=? AND scope=? AND source=?", [user_id, scope, SOURCE])
    used = []
    for (attr, val), its in sorted(counts.items(), key=lambda kv: -len(kv[1])):
        if len(its) < cfg["min_pins"] or (n and len(its) / n < cfg["min_share"]):
            continue
        for i in its[:MAX_SIGNALS_PER_VALUE]:
            prefs.add_signal(user_id, scope, attr, val, 1, SOURCE, i["id"],
                             f"saved pin{' on board ' + repr(i['board']) if i['board'] else ''}")
        used.append({"attribute": attr, "value": val, "pins": len(its), "share": round(len(its) / n, 2)})
    result = prefs.recompute_inferred(user_id, scope)
    return {"tagged_pins": n, "signals_from": used, **result}


def summary(store, user_id: str, profiles: dict[str, dict], scope: str | None = None) -> dict:
    """What the saved pins say, per domain, with the pins behind each value."""
    by_domain = domain_profiles(profiles)
    rows = store.all("SELECT * FROM taste_items WHERE user_id=? AND scope IS NOT NULL ORDER BY board, title", [user_id])
    out = {}
    for sc in sorted({r["scope"] for r in rows} | ({scope} if scope else set())):
        if scope and sc != scope:
            continue
        items = [r for r in rows if r["scope"] == sc]
        prof = by_domain.get(sc, {})
        cfg = taste_cfg(prof)
        n, counts = tally(items)
        values = []
        for (attr, val), its in sorted(counts.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            values.append({
                "attribute": attr, "value": val, "pins": len(its), "share": round(len(its) / n, 2) if n else 0,
                "counts": len(its) >= cfg["min_pins"] and n and len(its) / n >= cfg["min_share"],
                "examples": [{"id": i["id"], "title": i["title"], "board": i["board"], "image_url": i["image_url"],
                              "link": i["link"]} for i in its[:4]]})
        inferred = [r for r in store.all(
            "SELECT * FROM user_preferences WHERE user_id=? AND scope=? AND kind='inferred' AND active=1",
            [user_id, sc])]
        out[sc] = {
            "label": prof.get("label", sc), "pins": len(items), "tagged": n,
            "irrelevant": sum(1 for i in items if i["status"] == "irrelevant"),
            "untagged": sum(1 for i in items if i["status"] in ("new", "error") or (i["status"] == "tagged" and not i["attributes"])),
            "basis": sorted({i["tag_basis"] for i in items if i["tag_basis"] and i["tag_basis"] != "none"}),
            "boards": sorted({i["board"] for i in items if i["board"]}),
            "thresholds": {"min_pins": cfg["min_pins"], "min_share": cfg["min_share"]},
            "values": values,
            "inferred_preferences": [{"id": r["id"], **r["value"], "confidence": r["confidence"],
                                      "provenance": r["provenance"]} for r in inferred],
        }
    return out
