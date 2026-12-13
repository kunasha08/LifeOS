"""Daily routine builder: places each dose on the clock around that day's meals.

Order of authority: a fixed time from your doctor (or you) is never moved;
then the time window you asked for; then the general rules in rules.json.
When no time in the window satisfies every rule, the dose goes to the
closest fit and the clash is returned as a conflict for the doctor list.
Nothing is silently dropped or moved outside its window.
"""
from __future__ import annotations

import re

from .parse import hhmm, to_min

NOT_FOOD = {"water", "warm water", "lukewarm water", "hot water", "lemon water", "warm lemon water",
            "jeera water", "methi water", "soaked methi water", "ajwain water", "plain water"}


def _is_food(meal: dict) -> bool:
    parts = [p.strip().lower() for p in re.split(r",|\bwith\b|\band\b|\+", meal.get("foods", "")) if p.strip()]
    return not parts or not all(p in NOT_FOOD or p.endswith(" water") and p.split()[0] in
                                {"jeera", "methi", "ajwain", "lemon", "warm", "lukewarm", "plain", "hot"}
                                for p in parts)


def _gap_text(m: int) -> str:
    h, mi = divmod(abs(m), 60)
    return " ".join(x for x in (f"{h} h" if h else "", f"{mi} min" if mi else "") if x) or "0 min"


class DayPlanner:
    def __init__(self, rules: dict, meals: list[dict], settings: dict):
        self.rules = rules
        self.step = rules["defaults"].get("step_min", 15)
        self.wake = to_min(settings.get("wake") or rules["defaults"]["wake"])
        self.sleep = to_min(settings.get("sleep") or rules["defaults"]["sleep"])
        if self.sleep <= self.wake:  # bedtime after midnight: the day runs past 24:00
            self.sleep += 24 * 60
        self.meals = sorted((dict(m, t=self._m(m["time"]), food=_is_food(m)) for m in meals), key=lambda m: m["t"])
        self.notes: list[str] = []
        self.anchors = self._anchors()

    def _m(self, value: str) -> int:
        """Clock time → minutes on this day's timeline; times before waking belong to the night."""
        t = to_min(value)
        return t + 24 * 60 if self.sleep > 24 * 60 and t < self.wake and t + 24 * 60 <= self.sleep else t

    def _anchors(self) -> dict:
        food = [m for m in self.meals if m["food"]]

        def pick(kind, default, lo, hi):
            for basis in ("label", "time"):  # a meal the plan calls breakfast beats one guessed from its time
                for m in food:
                    if m["kind"] == kind and m.get("kind_basis", "label") == basis:
                        return m["t"]
            for m in food:
                if lo <= m["t"] < hi:
                    return m["t"]
            self.notes.append(f"No {kind} in the plan for this day, so {hhmm(default)} was assumed for "
                              f"anything taken around {kind}.")
            return default
        return {"wake": self.wake, "sleep": self.sleep,
                "breakfast": pick("breakfast", 8 * 60 + 30, self.wake, 11 * 60),
                "lunch": pick("lunch", 13 * 60 + 30, 12 * 60, 16 * 60),
                "dinner": pick("dinner", 20 * 60 + 30, 18 * 60, 23 * 60)}

    # -- rules ---------------------------------------------------------------
    def _own_rules(self, item):
        return [r for r in self.rules["rules"] if r["item_tag"] in item.get("tags", [])]

    def _reverse_rules(self, item, placed):
        """Separation rules of already placed doses that name this item's tags."""
        out = []
        for p in placed:
            for r in self._own_rules(p["item"]):
                if r["type"] == "separate" and set(r.get("from_item_tags", [])) & set(item.get("tags", [])):
                    out.append((r, p))
        return out

    def _check(self, t: int, item: dict, placed: list[dict]):
        violations, satisfied, bonus = [], [], 0
        for r in self._own_rules(item):
            if r["type"] == "separate":
                gap = r["min_gap_min"]
                near = []
                for m in self.meals:
                    if set(m["tags"]) & set(r.get("from_food_tags", [])):
                        near.append((abs(m["t"] - t), f"{m['foods']} at {m['time']}"))
                for p in placed:
                    if set(p["item"].get("tags", [])) & set(r.get("from_item_tags", [])):
                        near.append((abs(p["t"] - t), f"{p['item']['name']} at {hhmm(p['t'])}"))
                for d, what in near:
                    (violations if d < gap else satisfied).append((r, d, what))
            elif r["type"] == "empty_stomach":
                win = r.get("no_food_after_min", 30)
                clash = [m for m in self.meals if m["food"] and 0 <= m["t"] - t < win]
                if clash:
                    m = clash[0]
                    violations.append((r, m["t"] - t, f"{m['foods']} at {m['time']}"))
                else:
                    nxt = [m for m in self.meals if m["food"] and m["t"] > t]
                    if nxt:
                        satisfied.append((r, nxt[0]["t"] - t, f"{nxt[0]['foods']} at {nxt[0]['time']}"))
            elif r["type"] == "with_food":
                withm = [m for m in self.meals if m["food"] and 0 <= t - m["t"] <= 15]
                if not withm:
                    violations.append((r, None, "no meal at this time"))
                else:
                    m = withm[0]
                    satisfied.append((r, 0, f"{m['foods']} at {m['time']}"))
                    if set(m["tags"]) & set(r.get("prefer_food_tags", [])):
                        bonus += 1
            elif r["type"] == "prefer_near":
                w = r.get("within_min", 30)
                hit = [m for m in self.meals if set(m["tags"]) & set(r.get("near_food_tags", [])) and abs(m["t"] - t) <= w]
                hit += [{"foods": p["item"]["name"], "time": hhmm(p["t"])} for p in placed
                        if set(p["item"].get("tags", [])) & set(r.get("near_item_tags", [])) and abs(p["t"] - t) <= w]
                if hit:
                    bonus += 1
                    satisfied.append((r, 0, f"{hit[0]['foods']} at {hit[0]['time']}"))
        for r, p in self._reverse_rules(item, placed):
            d = abs(p["t"] - t)
            what = f"{p['item']['name']} at {hhmm(p['t'])}"
            (violations if d < r["min_gap_min"] else satisfied).append((r, d, what))
        return violations, satisfied, bonus

    # -- placement -------------------------------------------------------------
    def _candidates(self, item: dict, window: str) -> list[int]:
        if item.get("fixed_time"):
            return [self._m(item["fixed_time"])]
        w = self.rules["windows"].get(window) or self.rules["windows"]["any"]
        base = self.anchors[w["anchor"]]
        lo, hi = base + w["span"][0], base + w["span"][1]
        ts = list(range(lo, hi + 1, self.step))
        if w.get("prefer") == "end":
            ts.reverse()
        inside = [t for t in ts if self.wake <= t <= self.sleep]
        return inside or [min(max(ts[0], self.wake), self.sleep)]

    def plan(self, items: list[dict]) -> dict:
        doses = [(it, w) for it in items for w in (it.get("windows") or ["any"])]

        def weight(d):
            it, w = d
            span = (self.rules["windows"].get(w) or self.rules["windows"]["any"])["span"]
            n_rules = len(self._own_rules(it)) + sum(
                1 for r in self.rules["rules"] if r["type"] == "separate"
                and set(r.get("from_item_tags", [])) & set(it.get("tags", [])))
            # fixed times first, then the narrowest windows, then the most constrained items
            return (0 if it.get("fixed_time") else 1, span[1] - span[0], -n_rules, it["name"].lower())
        placed: list[dict] = []
        conflicts: list[dict] = []
        for it, w in sorted(doses, key=weight):
            best = None
            for i, t in enumerate(self._candidates(it, w)):
                v, s, bonus = self._check(t, it, placed)
                key = (len(v), -bonus, i)
                if best is None or key < best[0]:
                    best = (key, t, v, s)
            _, t, v, s = best
            dose = {"item": it, "window": w, "t": t, "violations": v, "satisfied": s}
            placed.append(dose)
            for r, d, what in v:
                conflicts.append({
                    "item_id": it.get("id"), "item": it["name"], "time": hhmm(t), "rule_id": r["id"],
                    "with": what, "text": r["text"], "source": r["source"],
                    "detail": (f"{it['name']} at {hhmm(t)} is only {_gap_text(d)} from {what}; the rule asks for "
                               f"{_gap_text(r['min_gap_min'])}." if r["type"] == "separate" and d is not None else
                               f"{it['name']} at {hhmm(t)}: {what}." if d is None else
                               f"{it['name']} at {hhmm(t)} is {_gap_text(d)} before {what}."),
                    "fixed": bool(it.get("fixed_time")),
                    "rule_free_time": None,
                    "_dose": dose,
                })
        # when every rule would hold, checked against all the other doses of the day (not moved there)
        free: dict[int, str | None] = {}
        for c in conflicts:
            d = c.pop("_dose")
            if id(d) not in free:
                others = [p for p in placed if p is not d]
                free[id(d)] = next((hhmm(alt) for alt in range(self.wake, self.sleep + 1, self.step)
                                    if not self._check(alt, d["item"], others)[0]), None)
            c["rule_free_time"] = free[id(d)]
        timeline = [{"time": hhmm(self.wake), "type": "wake", "label": "Wake up", "_t": self.wake}]
        timeline += [{"time": m["time"], "type": "meal", "kind": m["kind"], "label": m["foods"], "tags": m["tags"],
                      "_t": m["t"]} for m in self.meals]
        for d in placed:
            it = d["item"]
            timeline.append({
                "time": hhmm(d["t"]), "_t": d["t"], "type": "dose", "item_id": it.get("id"), "label": it["name"],
                "dose": it.get("dose"), "kind": it.get("kind"), "window": d["window"],
                "fixed": bool(it.get("fixed_time")),
                "reasons": self._reasons(it, d),
                "conflicts": [c for c in conflicts if c["item_id"] == it.get("id") and c["time"] == hhmm(d["t"])],
            })
        timeline.append({"time": hhmm(self.sleep), "type": "sleep", "label": "Sleep", "_t": self.sleep})
        order = {"wake": 0, "meal": 1, "dose": 2, "sleep": 3}
        timeline.sort(key=lambda e: (e["_t"], order[e["type"]]))
        for e in timeline:
            del e["_t"]
        return {"timeline": timeline, "conflicts": conflicts, "notes": self.notes}

    def _reasons(self, it: dict, d: dict) -> list[dict]:
        w = self.rules["windows"].get(d["window"], {})
        src = {"doctor": "your doctor", "label": "the label", "user": "you", "nutritionist": "your nutritionist"}.get(
            it.get("instruction_source"), "you")
        out = [{"text": (f"Fixed at {it['fixed_time']} as {src} said" if it.get("fixed_time")
                         else f"{w.get('label', d['window']).capitalize()}, as {src} asked")}]
        best: dict[str, tuple] = {}
        for r, dist, what in d["satisfied"]:
            if r["id"] not in best or (dist or 0) < (best[r["id"]][1] or 0):
                best[r["id"]] = (r, dist, what)
        for r, dist, what in best.values():
            if r["type"] == "separate":
                if dist >= r["min_gap_min"] + 120:
                    continue  # far away; not worth mentioning
                txt = f"{_gap_text(dist)} from {what}"
            elif r["type"] == "empty_stomach":
                txt = f"{_gap_text(dist)} before {what}, on an empty stomach"
            elif r["type"] == "with_food":
                txt = f"With {what}"
            else:
                txt = f"Near {what}"
            out.append({"text": txt, "rule_id": r["id"], "why": r["text"], "source": r["source"],
                        "evidence_type": r["evidence_type"]})
        if not it.get("tags"):
            out.append({"text": "No timing rules checked: LifeOS doesn't know what this contains yet."})
        return out
