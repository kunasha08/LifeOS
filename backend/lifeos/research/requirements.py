"""Step 1: turn a natural-language request into structured, editable requirements.

Uses the configured LLM when available; otherwise a transparent rule-based
extractor. Either way the result is shown to the user for correction before
research runs, and fields the extractor could not find are listed in
'missing' (only essential ones produce clarifying questions).
"""
from __future__ import annotations

import re

from ..providers import LLM, ProviderError, Usage

ESSENTIAL = ["profile_id", "location"]

SCHEMA_HINT = (
    '{"objective": str, "entity_category": str, "location": str|null, '
    '"budget": {"min": int|null, "max": int|null, "currency": "INR", "item": str|null}|null, '
    '"preferences": [str], "constraints": [str], "depth": "quick"|"standard"|"exhaustive", '
    '"desired_output": str, "guest_count": {"min": int|null, "max": int|null}|null}'
)


def _money(num: str, unit: str | None) -> int:
    v = float(num.replace(",", ""))
    unit = (unit or "").lower()
    if unit.startswith(("lakh", "lac", "l")):
        v *= 100_000
    elif unit.startswith(("cr", "crore")):
        v *= 10_000_000
    elif unit.startswith("k"):
        v *= 1_000
    return int(v)


def rule_extract(text: str, profiles: dict[str, dict]) -> dict:
    t = text.lower()
    # Pick the profile whose triggers appear most often.
    scored = sorted(((sum(t.count(w) for w in p.get("triggers", [])), pid) for pid, p in profiles.items()), reverse=True)
    profile_id = scored[0][1] if scored and scored[0][0] > 0 else None

    unit = r"(lakh|lakhs|lac|lacs|l|k|cr|crore)?"
    budget = None
    not_count = r"(?![\d.,])(?!\s*(?:guests|people|pax|persons))"
    m = re.search(rf"(?:₹|rs\.?|inr)?\s*([\d.,]+)\s*{unit}\s*(?:-|–|to)\s*(?:₹|rs\.?|inr)?\s*([\d.,]+)\s*{unit}{not_count}", t)
    if m:
        u = m.group(2) or m.group(4)
        budget = {"min": _money(m.group(1), m.group(2) or u), "max": _money(m.group(3), m.group(4) or u), "currency": "INR"}
    else:
        m = re.search(rf"(?:under|below|upto|up to|within|max|budget(?: of)?)\s*(?:₹|rs\.?|inr)?\s*([\d.,]+)\s*{unit}", t)
        if m:
            budget = {"min": None, "max": _money(m.group(1), m.group(2)), "currency": "INR"}

    location = None
    m = re.search(r"\b(?:at|in|around|near)\s+([A-Z][\w'&.-]*(?:[ ,]+[A-Z][\w'&.-]*)*)", text)
    if m:
        location = m.group(1).strip(" ,.")

    guests = None
    m = re.search(r"(\d{2,5})\s*(?:-|–|to)?\s*(\d{2,5})?\s*(?:guests|people|pax)", t)
    if m:
        guests = {"min": int(m.group(1)), "max": int(m.group(2) or m.group(1))}

    prefs = []
    for kw in ["vintage", "old-world", "royal", "heritage", "minimal", "pastel", "zardozi", "banarasi",
               "outdoor", "lawn", "farmhouse", "timeless", "handcrafted", "craftsmanship"]:
        if kw in t:
            prefs.append(kw)

    depth = "exhaustive" if re.search(r"\b(all|every|complete|exhaustive)\b", t) else "standard"
    req = {
        "profile_id": profile_id,
        "objective": text.strip(),
        "entity_category": profiles[profile_id]["entity_label"] if profile_id else None,
        "location": location,
        "budget": budget,
        "guest_count": guests,
        "preferences": prefs,
        "constraints": [],
        "depth": depth,
        "desired_output": "ranked shortlist with evidence",
        "extracted_by": "rules",
    }
    return req


def extract(text: str, profiles: dict[str, dict], llm: LLM, usage: Usage) -> dict:
    base = rule_extract(text, profiles)
    if llm.name != "none":
        try:
            out = llm.json(
                "You extract research requirements for a personal research assistant. "
                "Never invent values the user did not state; use null.",
                text, SCHEMA_HINT, usage)
            for k, v in out.items():
                if v not in (None, "", [], {}):
                    base[k] = v
            base["extracted_by"] = llm.name
        except (ProviderError, ValueError, KeyError) as e:
            base["extraction_warning"] = f"LLM extraction failed, used rules: {e}"
    if not base.get("location") and base.get("profile_id"):
        base["location"] = None
    base["missing"] = [k for k in ESSENTIAL if not base.get(k)]
    base["questions"] = []
    if "profile_id" in base["missing"]:
        base["questions"].append("What kind of thing are you researching? (e.g. bridal designers, wedding venues)")
    if "location" in base["missing"]:
        base["questions"].append("Where should I look?")
    return base
