"""Wellness: medications, supplements, goals, the nutritionist's diet plan
and a timed daily routine.

Health data is sensitive. It lives only in the local database, in its own
tables (never in user_preferences), so research can't read it. Nothing in
this package calls an AI model or the network.

Not medical advice: LifeOS arranges what you and your doctors said on a
clock using cited general guidance (rules.json), and every clash goes on a
"questions for my doctor" list instead of being resolved silently.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from ..store import Store, normalize_name, now
from .parse import DAYS, parse_diet, parse_goal, tags_for, to_min
from .schedule import DayPlanner

RULES_PATH = Path(__file__).with_name("rules.json")
ITEM_FIELDS = {"name", "kind", "dose", "instruction_source", "prescribed_by", "start_date", "end_date", "active"}
ATTR_FIELDS = {"windows", "days", "tags", "fixed_time", "instructions"}
KINDS = {"medication", "supplement"}
SOURCES = {"doctor", "label", "nutritionist", "user"}


def load_rules(path: Path = RULES_PATH) -> dict:
    rules = json.loads(Path(path).read_text())
    for r in rules["rules"]:
        if not r.get("source", {}).get("url"):
            raise ValueError(f"wellness rule {r['id']} has no source")
        if r["item_tag"] not in rules["item_tags"]:
            raise ValueError(f"wellness rule {r['id']} uses unknown tag {r['item_tag']}")
    return rules


class Wellness:
    def __init__(self, store: Store, rules: dict | None = None):
        self.s = store
        self.rules = rules or load_rules()

    # -- settings ---------------------------------------------------------------
    def settings(self, user_id: str) -> dict:
        row = self.s.get("wellness_settings", user_id)
        cfg = dict(self.rules["defaults"])
        cfg.update((row or {}).get("config") or {})
        return {"wake": cfg["wake"], "sleep": cfg["sleep"]}

    def set_settings(self, user_id: str, wake: str | None = None, sleep: str | None = None) -> dict:
        cfg = self.settings(user_id)
        for k, v in (("wake", wake), ("sleep", sleep)):
            if v:
                to_min(v)  # validates
                cfg[k] = v
        if self.s.get("wellness_settings", user_id):
            self.s.update("wellness_settings", user_id, {"config": cfg})
        else:
            self.s.insert("wellness_settings", {"id": user_id, "user_id": user_id, "config": cfg})
        return cfg

    # -- items --------------------------------------------------------------------
    @staticmethod
    def _flat(row: dict | None) -> dict | None:
        if not row:
            return None
        a = row.pop("attributes", {}) or {}
        row.update({"windows": a.get("windows", []), "days": a.get("days", list(range(7))),
                    "tags": a.get("tags", []), "tags_basis": a.get("tags_basis", "unknown"),
                    "fixed_time": a.get("fixed_time"), "instructions": a.get("instructions")})
        row["active"] = bool(row["active"])
        return row

    def _validate(self, d: dict) -> None:
        if "kind" in d and d["kind"] not in KINDS:
            raise ValueError(f"kind must be one of {sorted(KINDS)}")
        if "instruction_source" in d and d["instruction_source"] not in SOURCES:
            raise ValueError(f"instruction_source must be one of {sorted(SOURCES)}")
        for w in d.get("windows") or []:
            if w not in self.rules["windows"]:
                raise ValueError(f"unknown time window {w!r}; use one of {sorted(self.rules['windows'])}")
        for t in d.get("tags") or []:
            if t not in self.rules["item_tags"]:
                raise ValueError(f"unknown ingredient tag {t!r}; use one of {sorted(self.rules['item_tags'])}")
        if d.get("fixed_time"):
            to_min(d["fixed_time"])
        for x in d.get("days") or []:
            if x not in range(7):
                raise ValueError("days are 0 (Mon) to 6 (Sun)")

    def add_item(self, user_id: str, data: dict, provenance: str = "added by user") -> dict:
        if not (data.get("name") or "").strip():
            raise ValueError("an item needs a name")
        self._validate(data)
        tags = data.get("tags")
        basis = data.get("tags_basis") or ("user" if tags is not None else "name_match")
        if tags is None:
            tags = tags_for(data["name"], self.rules["item_tags"])
            basis = "name_match" if tags else "unknown"
        row = {k: data[k] for k in ITEM_FIELDS if k in data}
        row.update({"user_id": user_id, "name": data["name"].strip(), "provenance": provenance,
                    "start_date": data.get("start_date") or date.today().isoformat(),
                    "attributes": {"windows": data.get("windows") or ["morning"],
                                   "days": data.get("days") if data.get("days") is not None else list(range(7)),
                                   "tags": tags, "tags_basis": basis, "fixed_time": data.get("fixed_time"),
                                   "instructions": data.get("instructions")}})
        return self._flat(self.s.get("wellness_items", self.s.insert("wellness_items", row)["id"]))

    def update_item(self, item_id: str, changes: dict) -> dict:
        cur = self.s.get("wellness_items", item_id)
        if not cur:
            raise KeyError(item_id)
        self._validate(changes)
        attrs = dict(cur["attributes"] or {})
        for k in ATTR_FIELDS & changes.keys():
            attrs[k] = changes[k]
        if "tags" in changes:
            attrs["tags_basis"] = "user"
        row = {k: changes[k] for k in ITEM_FIELDS & changes.keys()}
        row["attributes"] = attrs
        return self._flat(self.s.update("wellness_items", item_id, row))

    def items(self, user_id: str, active_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM wellness_items WHERE user_id=?" + (" AND active=1" if active_only else "")
        return [self._flat(r) for r in self.s.all(sql + " ORDER BY active DESC, name", [user_id])]

    def find_item(self, user_id: str, name: str) -> dict | None:
        key = normalize_name(name)
        for it in self.items(user_id, active_only=True):
            if normalize_name(it["name"]) == key:
                return it
        return None

    # -- goals --------------------------------------------------------------------
    def draft_goal(self, user_id: str, text: str, today: date | None = None) -> dict:
        if not text.strip():
            raise ValueError("write the goal, e.g. 'start taking Ferric Glow every morning'")
        draft = parse_goal(text, self.rules, today)
        existing = self.find_item(user_id, draft["name"]) if draft["name"] else None
        draft["existing_item_id"] = existing["id"] if existing else None
        if draft["action"] == "stop" and not existing:
            draft["assumptions"].append(f"Nothing called {draft['name']!r} is active, so there is nothing to stop.")
        if draft["action"] == "start" and existing:
            draft["action"] = "change"
            draft["assumptions"].append(f"{existing['name']} is already active, so this changes its timing.")
        return self.s.insert("wellness_goals", {"user_id": user_id, "text": text.strip(), "payload": draft})

    def confirm_goal(self, goal_id: str, edits: dict | None = None) -> dict:
        g = self.s.get("wellness_goals", goal_id)
        if not g:
            raise KeyError(goal_id)
        if g["status"] != "draft":
            raise ValueError(f"this goal is already {g['status']}")
        d = dict(g["payload"])
        d.update(edits or {})
        if not (d.get("name") or "").strip():
            raise ValueError("the goal needs an item name")
        prov = f"goal: {g['text']}"
        if d["action"] == "stop":
            if not d.get("existing_item_id"):
                raise ValueError("nothing active to stop")
            item = self.update_item(d["existing_item_id"], {"active": False,
                                                            "end_date": d.get("end_date") or date.today().isoformat()})
        elif d["action"] == "change" and d.get("existing_item_id"):
            item = self.update_item(d["existing_item_id"], {k: d[k] for k in
                                    ("windows", "days", "dose", "fixed_time", "end_date", "kind") if d.get(k) is not None})
        else:
            payload = {k: d.get(k) for k in ("name", "kind", "dose", "windows", "days", "tags", "start_date",
                                             "end_date", "fixed_time", "instructions", "instruction_source")}
            payload["tags_basis"] = d.get("tags_basis") if "tags" not in (edits or {}) else "user"
            item = self.add_item(g["user_id"], payload, provenance=prov)
        self.s.update("wellness_goals", goal_id, {"status": "applied", "item_id": item["id"], "payload": d})
        return {"goal": self.s.get("wellness_goals", goal_id), "item": item}

    def dismiss_goal(self, goal_id: str) -> dict:
        if not self.s.get("wellness_goals", goal_id):
            raise KeyError(goal_id)
        return self.s.update("wellness_goals", goal_id, {"status": "dismissed"})

    def goals(self, user_id: str, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM wellness_goals WHERE user_id=?" + (" AND status=?" if status else "")
        return self.s.all(sql + " ORDER BY created_at DESC", [user_id] + ([status] if status else []))

    # -- diet --------------------------------------------------------------------
    def import_diet(self, user_id: str, text: str, label: str | None = None, source: str = "nutritionist") -> dict:
        parsed = parse_diet(text, self.rules)
        if not any(parsed["days"].values()):
            raise ValueError(parsed["notes"][-1])
        self.s.execute("UPDATE diet_plans SET active=0 WHERE user_id=?", [user_id])
        return self.s.insert("diet_plans", {"user_id": user_id, "label": label or f"Diet plan {date.today().isoformat()}",
                                            "source": source, "payload": parsed, "raw_text": text})

    def diet(self, user_id: str) -> dict | None:
        return self.s.one("SELECT * FROM diet_plans WHERE user_id=? AND active=1 ORDER BY created_at DESC LIMIT 1",
                          [user_id])

    # -- routine -----------------------------------------------------------------
    def _items_on(self, user_id: str, day_index: int, on: date | None) -> list[dict]:
        out = []
        for it in self.items(user_id, active_only=True):
            if day_index not in it["days"]:
                continue
            if on and ((it["start_date"] and it["start_date"] > on.isoformat())
                       or (it["end_date"] and it["end_date"] < on.isoformat())):
                continue
            out.append(it)
        return out

    def day(self, user_id: str, which: str | None = None, today: date | None = None) -> dict:
        """which: 'today', 'tomorrow', a weekday ('mon'…), or an ISO date."""
        today = today or date.today()
        which = (which or "today").lower()[:10]
        on: date | None
        if which == "today":
            on = today
        elif which == "tomorrow":
            on = today + timedelta(days=1)
        elif which[:3] in DAYS and not which[0].isdigit():
            on = None
        else:
            on = date.fromisoformat(which)
        idx = on.weekday() if on else DAYS.index(which[:3])
        plan = self.diet(user_id)
        meals = (plan["payload"]["days"][DAYS[idx]] if plan else [])
        items = self._items_on(user_id, idx, on)
        r = DayPlanner(self.rules, meals, self.settings(user_id)).plan(items)
        if not plan:
            r["notes"].insert(0, "No diet plan yet, so meal times were assumed. Add the nutritionist's plan.")
        r.update({"day": DAYS[idx], "date": on.isoformat() if on else None, "disclaimer": self.rules["disclaimer"]})
        return r

    def week(self, user_id: str) -> dict:
        return {"days": {d: self.day(user_id, d) for d in DAYS}, "disclaimer": self.rules["disclaimer"]}

    def doctor_questions(self, user_id: str) -> list[dict]:
        qs: dict[tuple, dict] = {}
        for d, plan in self.week(user_id)["days"].items():
            for c in plan["conflicts"]:
                key = (c["rule_id"], c["item"], c["with"].split(" at ")[0])
                q = qs.setdefault(key, {
                    "kind": "conflict",
                    "question": f"Can {c['item']} be taken this close to {c['with'].split(' at ')[0]}? {c['detail']}"
                                + (f" Every rule would hold at {c['rule_free_time']}." if c.get("rule_free_time") else ""),
                    "rule_id": c["rule_id"], "why": c["text"], "source": c["source"], "days": [],
                    "pair": {c["item"], c["with"].split(" at ")[0]}})
                q["days"].append(d)
        active = self.items(user_id, active_only=True)
        for r in self.rules["rules"]:
            if not r.get("doctor_check") or r["type"] != "separate":
                continue
            a = [i for i in active if r["item_tag"] in i["tags"]]
            b = [i for i in active if set(r.get("from_item_tags", [])) & set(i["tags"])]
            for x in a:
                for y in b:
                    if any(q.get("pair") == {x["name"], y["name"]} for q in qs.values()):
                        continue  # already asked about as a clash in the routine
                    key = ("pair", r["id"], x["id"], y["id"])
                    qs.setdefault(key, {"kind": "interaction",
                                        "question": f"You take {x['name']} and {y['name']}. Please confirm how far "
                                                    f"apart they should be.",
                                        "rule_id": r["id"], "why": r["text"], "source": r["source"], "days": []})
        for i in active:
            if not i["tags"]:
                qs[("unknown", i["id"])] = {
                    "kind": "unknown_contents",
                    "question": f"What does {i['name']} contain? Without it LifeOS can't check timing or interactions.",
                    "rule_id": None, "why": "", "source": None, "days": []}
            elif i["tags_basis"] == "name_match":
                qs[("guess", i["id"])] = {
                    "kind": "check_label",
                    "question": f"LifeOS guessed from the name that {i['name']} contains "
                                f"{', '.join(t.replace('_', ' ') for t in i['tags'])}. Check the label.",
                    "rule_id": None, "why": "", "source": None, "days": []}
        return [{k: v for k, v in q.items() if k != "pair"} for q in qs.values()]

    def load(self, user_id: str, data: dict) -> dict:
        """Bulk setup from one JSON document: {settings?, items?, diet?}.

        Items are matched by name: an active item with the same name is updated,
        otherwise a new one is added. `diet` is plan text, or {"days": {...}} JSON.
        Meant for a file kept on the user's machine (e.g. backend/data/, gitignored).
        """
        out = {"settings": None, "added": [], "updated": [], "diet": None}
        if data.get("settings"):
            out["settings"] = self.set_settings(user_id, data["settings"].get("wake"), data["settings"].get("sleep"))
        for it in data.get("items") or []:
            existing = self.find_item(user_id, it["name"])
            if existing:
                self.update_item(existing["id"], it)
                out["updated"].append(it["name"])
            else:
                self.add_item(user_id, it, provenance=it.get("provenance") or "loaded from file")
                out["added"].append(it["name"])
        if data.get("diet"):
            d = data["diet"]
            text = d if isinstance(d, str) else json.dumps(d)
            p = self.import_diet(user_id, text, label=data.get("diet_label"), source=data.get("diet_source", "nutritionist"))
            out["diet"] = {"label": p["label"], "notes": p["payload"]["notes"]}
        return out

    # -- overview, export, forget -------------------------------------------------
    def overview(self, user_id: str) -> dict:
        plan = self.diet(user_id)
        return {"settings": self.settings(user_id), "items": self.items(user_id),
                "drafts": self.goals(user_id, "draft"),
                "diet": ({"id": plan["id"], "label": plan["label"], "source": plan["source"],
                          "created_at": plan["created_at"], "days": plan["payload"]["days"],
                          "notes": plan["payload"]["notes"], "unparsed": plan["payload"]["unparsed"]} if plan else None),
                "windows": {k: v["label"] for k, v in self.rules["windows"].items()},
                "ingredient_tags": sorted(self.rules["item_tags"]),
                "disclaimer": self.rules["disclaimer"]}

    def export(self, user_id: str) -> dict:
        """Everything Wellness knows, for analysis by Claude. Stays on this machine unless you share it."""
        return {"exported_at": now(), "disclaimer": self.rules["disclaimer"], **self.overview(user_id),
                "goals": self.goals(user_id), "week": self.week(user_id)["days"],
                "doctor_questions": self.doctor_questions(user_id),
                "rules": [{k: r[k] for k in ("id", "text", "evidence_type", "source")} for r in self.rules["rules"]]}

    def forget(self, user_id: str) -> dict:
        counts = {}
        for t in ("wellness_goals", "wellness_items", "diet_plans", "wellness_settings"):
            counts[t] = (self.s.one(f"SELECT COUNT(*) AS n FROM {t} WHERE user_id=?", [user_id]) or {}).get("n", 0)
            self.s.execute(f"DELETE FROM {t} WHERE user_id=?", [user_id])
        return {"deleted": counts}
