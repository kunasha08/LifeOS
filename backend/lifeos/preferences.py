"""Personal Intelligence Layer: preference storage and preference learning.

Rules this module enforces:
* Every preference has a kind (explicit | inferred | temporary | constraint
  | historical), a confidence and a provenance string.
* Inferred preferences are derived only from repeated signals
  (MIN_SUPPORT votes with AGREEMENT consistency) and are stored as separate
  rows. They never overwrite an explicit row.
* When signals contradict an explicit preference, the conflict is surfaced
  for the user to resolve; nothing is changed silently.
* An inference the user dismissed is not proposed again from later signals.
* Preferences are scoped (global or a domain like 'fashion.bridal'), and
  rows marked sensitive are never returned to research unless the caller
  asks for that scope explicitly.
"""
from __future__ import annotations

from collections import defaultdict

from .store import Store, now

MIN_SUPPORT = 3
AGREEMENT = 0.75
EXPLICIT_KINDS = {"explicit", "constraint", "temporary"}
DISMISSED = "; dismissed by user"


class Preferences:
    def __init__(self, store: Store):
        self.s = store

    # -- explicit ------------------------------------------------------------
    def set(self, user_id: str, scope: str, key: str, value, *, kind: str = "explicit",
            provenance: str = "user", confidence: float = 1.0, sensitive: bool = False) -> dict:
        existing = self.s.one(
            "SELECT * FROM user_preferences WHERE user_id=? AND scope=? AND key=? AND kind=? AND active=1",
            [user_id, scope, key, kind])
        if existing:
            return self.s.update("user_preferences", existing["id"], {
                "value": value, "provenance": provenance, "confidence": confidence})
        return self.s.insert("user_preferences", {
            "user_id": user_id, "scope": scope, "key": key, "value": value, "kind": kind,
            "confidence": confidence, "provenance": provenance, "sensitive": sensitive})

    def update(self, pref_id: str, changes: dict) -> dict | None:
        allowed = {k: v for k, v in changes.items() if k in {"value", "kind", "confidence", "active", "provenance"}}
        if "value" in allowed and "provenance" not in allowed:
            allowed["provenance"] = "user edit"
        cur = self.s.get("user_preferences", pref_id)
        if cur and cur["kind"] == "inferred" and cur["active"] and allowed.get("active") in (0, False) \
                and "provenance" not in changes:
            # remembered so the same inference is not proposed again from the same signals
            allowed["provenance"] = cur["provenance"] + DISMISSED
        return self.s.update("user_preferences", pref_id, allowed)

    def list(self, user_id: str, scopes: list[str] | None = None, include_sensitive=False) -> list[dict]:
        rows = self.s.all("SELECT * FROM user_preferences WHERE user_id=? AND active=1 ORDER BY scope, key", [user_id])
        if scopes is not None:
            rows = [r for r in rows if r["scope"] in scopes]
        if not include_sensitive:
            rows = [r for r in rows if not r["sensitive"]]
        return rows

    # -- signals -------------------------------------------------------------
    def add_signal(self, user_id: str, scope: str, attribute: str, value: str, polarity: int,
                   source: str, ref_id: str | None = None, reason: str | None = None) -> dict:
        if polarity not in (-1, 0, 1):
            raise ValueError("polarity must be -1, 0 or 1")
        return self.s.insert("preference_signals", {
            "user_id": user_id, "scope": scope, "attribute": attribute, "value": value,
            "polarity": polarity, "source": source, "ref_id": ref_id, "reason": reason})

    def recompute_inferred(self, user_id: str, scope: str) -> dict:
        """Derive inferred preferences from signals. Returns {inferred, conflicts}."""
        sigs = self.s.all("SELECT * FROM preference_signals WHERE user_id=? AND scope=?", [user_id, scope])
        tally: dict[tuple, list[int]] = defaultdict(list)
        sources: dict[tuple, set] = defaultdict(set)
        for g in sigs:
            if g["polarity"] != 0:
                tally[(g["attribute"], str(g["value"]))].append(g["polarity"])
                sources[(g["attribute"], str(g["value"]))].add(g["source"])

        explicit = self._explicit_attr_values(user_id, scope)
        dismissed = {r["key"] for r in self.s.all(
            "SELECT key, provenance FROM user_preferences WHERE user_id=? AND scope=? AND kind='inferred' AND active=0",
            [user_id, scope]) if DISMISSED in r["provenance"]}
        inferred_keys, conflicts = set(), []
        for (attr, val), votes in tally.items():
            n = len(votes)
            net = sum(votes)
            agreement = abs(net) / n
            if n < MIN_SUPPORT or agreement < AGREEMENT:
                continue
            polarity = 1 if net > 0 else -1
            stated = explicit.get((attr, val))
            if stated is not None:
                if stated != polarity:
                    conflicts.append({"attribute": attr, "value": val, "explicit": stated,
                                      "signals": polarity, "support": n})
                continue  # explicit already covers it; never duplicate or overwrite
            key = f"{attr}:{val}"
            if key in dismissed:
                continue  # the user said no to this inference; don't propose it again
            inferred_keys.add(key)
            conf = round(min(0.85, 0.35 + 0.1 * n) * agreement, 2)
            self.set(user_id, scope, key,
                     {"attribute": attr, "value": val, "polarity": polarity, "support": n,
                      "agreement": round(agreement, 2)},
                     kind="inferred", confidence=conf,
                     provenance=f"inferred from {n} signals ({', '.join(sorted(sources[(attr, val)]))})")
        # Retire inferred rows whose support no longer holds
        for r in self.s.all("SELECT * FROM user_preferences WHERE user_id=? AND scope=? AND kind='inferred' AND active=1",
                            [user_id, scope]):
            if r["key"] not in inferred_keys:
                self.s.update("user_preferences", r["id"], {"active": 0, "provenance": r["provenance"] + "; retired (support dropped)"})
        return {"inferred": sorted(inferred_keys), "conflicts": conflicts}

    def confirm_inferred(self, pref_id: str) -> dict:
        """User promotes an inference to an explicit preference."""
        r = self.s.get("user_preferences", pref_id)
        if not r or r["kind"] != "inferred":
            raise ValueError("not an inferred preference")
        v = r["value"]
        list_key = v["attribute"] if v["polarity"] > 0 else f"{v['attribute']}_avoid"
        cur = self.s.one("SELECT * FROM user_preferences WHERE user_id=? AND scope=? AND key=? AND kind='explicit' AND active=1",
                         [r["user_id"], r["scope"], list_key])
        values = list(cur["value"]) if cur else []
        if v["value"] not in values:
            values.append(v["value"])
        self.set(r["user_id"], r["scope"], list_key, values, provenance="user confirmed an inference")
        self.s.update("user_preferences", pref_id, {"active": 0, "provenance": r["provenance"] + "; confirmed by user"})
        return {"key": list_key, "value": values}

    # -- resolution for scoring -------------------------------------------------
    def _explicit_attr_values(self, user_id: str, scope: str) -> dict[tuple, int]:
        out = {}
        for r in self.list(user_id, [scope, "global"]):
            if r["kind"] not in EXPLICIT_KINDS or not isinstance(r["value"], list):
                continue
            avoid = r["key"].endswith("_avoid")
            attr = r["key"][:-6] if avoid else r["key"]
            for v in r["value"]:
                out[(attr, str(v))] = -1 if avoid else 1
        return out

    def effective(self, user_id: str, scope: str) -> dict:
        """Preferences resolved for one research scope.

        Returns likes/dislikes as {attribute: {value: weight}} where explicit
        weight is 1.0 and inferred weight is its confidence * 0.6 (inferences
        count, but less than what the user actually said), plus scalar values
        such as budgets.
        """
        rows = self.list(user_id, [scope, "global"])
        likes: dict[str, dict[str, float]] = defaultdict(dict)
        dislikes: dict[str, dict[str, float]] = defaultdict(dict)
        scalars: dict[str, dict] = {}
        for r in rows:
            if r["kind"] == "inferred":
                v = r["value"]
                target = likes if v["polarity"] > 0 else dislikes
                target[v["attribute"]].setdefault(v["value"], round(r["confidence"] * 0.6, 2))
                continue
            if r["kind"] not in EXPLICIT_KINDS and r["kind"] != "historical":
                continue
            if isinstance(r["value"], list):
                avoid = r["key"].endswith("_avoid")
                attr = r["key"][:-6] if avoid else r["key"]
                for val in r["value"]:
                    (dislikes if avoid else likes)[attr][str(val)] = 1.0 * r["confidence"]
            else:
                # temporary beats explicit beats historical for the same key
                rank = {"temporary": 3, "constraint": 2, "explicit": 2, "historical": 1}[r["kind"]]
                if r["key"] not in scalars or rank > scalars[r["key"]]["_rank"]:
                    scalars[r["key"]] = {"value": r["value"], "kind": r["kind"], "_rank": rank,
                                         "provenance": r["provenance"]}
        return {"likes": {k: dict(v) for k, v in likes.items()},
                "dislikes": {k: dict(v) for k, v in dislikes.items()},
                "scalars": {k: {kk: vv for kk, vv in v.items() if kk != "_rank"} for k, v in scalars.items()}}
