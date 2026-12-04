"""Research profile loading and validation.

A profile is pure configuration: it tells the engine what kind of entity
to discover, which dimensions to research, which preference keys apply and
how to score. Adding a domain = adding a JSON file here (or POSTing one to
/api/profiles). No engine code changes.
"""
from __future__ import annotations

import json
from pathlib import Path

PROFILE_DIR = Path(__file__).parent
VALID_METHODS = {"attribute_match", "range_fit", "assessed"}
REQUIRED_KEYS = {"id", "version", "domain", "label", "objective", "entity_type",
                 "discovery", "dimensions", "evaluation", "completeness", "output"}


class ProfileError(ValueError):
    pass


def validate(profile: dict) -> dict:
    missing = REQUIRED_KEYS - profile.keys()
    if missing:
        raise ProfileError(f"profile missing keys: {sorted(missing)}")
    criteria = profile["evaluation"].get("criteria") or []
    if not criteria:
        raise ProfileError("profile needs at least one evaluation criterion")
    total = 0.0
    seen = set()
    for c in criteria:
        if c.get("method") not in VALID_METHODS:
            raise ProfileError(f"criterion {c.get('id')}: method must be one of {sorted(VALID_METHODS)}")
        if c["id"] in seen:
            raise ProfileError(f"duplicate criterion id {c['id']}")
        seen.add(c["id"])
        if c["method"] == "range_fit" and not {"entity_field", "preference_key"} <= c.keys():
            raise ProfileError(f"criterion {c['id']}: range_fit needs entity_field and preference_key")
        if c["method"] == "attribute_match" and not c.get("attributes"):
            raise ProfileError(f"criterion {c['id']}: attribute_match needs attributes")
        total += float(c["weight"])
    if abs(total - 1.0) > 0.001:
        raise ProfileError(f"criterion weights must sum to 1.0 (got {total:.3f})")
    return profile


def load_builtin() -> dict[str, dict]:
    out = {}
    for f in sorted(PROFILE_DIR.glob("*.json")):
        p = validate(json.loads(f.read_text()))
        out[p["id"]] = p
    return out
