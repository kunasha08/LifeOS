"""LifeOS application service: the one object the API (or a CLI, or a
future agent) calls. Holds no domain-specific logic; everything domain-ish
comes from the research profile and the user's preferences.
"""
from __future__ import annotations

import threading
import traceback
from datetime import date

from . import profiles as profile_mod
from .preferences import Preferences
from .providers import Usage, get_llm, get_search
from .knowledge import pinterest, taste
from .research import discovery, outputs, requirements, scoring
from .store import Store, now
from .wellness import Wellness

DEFAULT_USER = "u_default"


class LifeOS:
    def __init__(self, db_path: str = ":memory:", *, load_seed: bool = True):
        self.s = Store(db_path)
        self.prefs = Preferences(self.s)
        self.wellness = Wellness(self.s)  # health data: own tables, never read by research
        self._threads: dict[str, threading.Thread] = {}
        self.ensure_user(DEFAULT_USER, "Me")
        for p in profile_mod.load_builtin().values():
            self.save_profile(p)
        if load_seed and not self.s.one("SELECT id FROM research_projects LIMIT 1"):
            from .seed import load_ambawatta
            load_ambawatta(self)

    # -- users & profiles ------------------------------------------------------
    def ensure_user(self, uid: str, name: str) -> dict:
        return self.s.get("users", uid) or self.s.insert("users", {"id": uid, "display_name": name})

    def save_profile(self, config: dict) -> dict:
        profile_mod.validate(config)
        row = {"id": config["id"], "version": config["version"], "domain": config["domain"], "config": config}
        if self.s.get("research_profiles", config["id"]):
            return self.s.update("research_profiles", config["id"], row)
        return self.s.insert("research_profiles", row)

    def profile(self, pid: str) -> dict:
        r = self.s.get("research_profiles", pid)
        if not r:
            raise KeyError(f"unknown profile {pid}")
        return r["config"]

    def profiles(self) -> dict[str, dict]:
        return {r["id"]: r["config"] for r in self.s.all("SELECT * FROM research_profiles ORDER BY id")}

    # -- projects ------------------------------------------------------------------
    def draft_project(self, text: str, user_id: str = DEFAULT_USER) -> dict:
        usage = Usage()
        req = requirements.extract(text, self.profiles(), get_llm(), usage)
        pid = req.get("profile_id")
        name = (self.profile(pid)["label"] + (f" — {req['location']}" if req.get("location") else "")) if pid else "New research"
        proj = self.s.insert("research_projects", {
            "user_id": user_id, "profile_id": pid or "bridal_designer_research", "name": name,
            "request_text": text, "requirements": req, "status": "draft"})
        if not pid:
            self.s.update("research_projects", proj["id"], {"profile_id": "bridal_designer_research"})
        return {**self.project(proj["id"]), "extraction_usage": usage.as_dict()}

    def confirm_requirements(self, project_id: str, req: dict) -> dict:
        p = self.s.get("research_projects", project_id)
        if req.get("profile_id") and req["profile_id"] != p["profile_id"]:
            self.profile(req["profile_id"])  # validate
        merged = {**p["requirements"], **req, "missing": [], "questions": []}
        profile_id = merged.get("profile_id") or p["profile_id"]
        self.s.update("research_projects", project_id, {
            "requirements": merged, "requirements_confirmed": 1, "status": "active", "profile_id": profile_id,
            "name": req.get("name") or p["name"]})
        self._requirements_to_preferences(p["user_id"], self.profile(profile_id), merged, project_id)
        self.rescore(project_id)
        return self.project(project_id)

    def _requirements_to_preferences(self, user_id, profile, req, project_id):
        scope = profile["domain"]
        for c in profile["evaluation"]["criteria"]:
            if c["method"] != "range_fit":
                continue
            key = c["preference_key"]
            val = req.get(key) or (req.get("budget") if key.startswith("budget") else None)
            if val and val.get("max"):
                self.prefs.set(user_id, scope, key, val, kind="constraint",
                               provenance=f"project requirements ({project_id})")

    def projects(self, user_id: str = DEFAULT_USER) -> list[dict]:
        rows = self.s.all("SELECT * FROM research_projects WHERE user_id=? ORDER BY created_at DESC", [user_id])
        for r in rows:
            r["entity_count"] = self.s.one("SELECT COUNT(*) n FROM entities WHERE project_id=?", [r["id"]])["n"]
        return rows

    def project(self, project_id: str) -> dict:
        p = self.s.get("research_projects", project_id)
        if not p:
            raise KeyError(project_id)
        prof = self.profile(p["profile_id"])
        p["profile"] = {"id": prof["id"], "label": prof["label"], "domain": prof["domain"],
                        "entity_label": prof["entity_label"],
                        "criteria": prof["evaluation"]["criteria"], "dimensions": prof["dimensions"]}
        p["ledger"] = discovery.ledger(self.s, project_id, prof)
        p["runs"] = self.s.all("SELECT * FROM research_runs WHERE project_id=? ORDER BY created_at DESC", [project_id])
        return p

    # -- entities --------------------------------------------------------------------
    def entity(self, entity_id: str) -> dict:
        e = self.s.get("entities", entity_id)
        if not e:
            raise KeyError(entity_id)
        e["locations"] = self.s.all("SELECT * FROM entity_locations WHERE entity_id=?", [entity_id])
        e["findings"] = self.s.all(
            """SELECT f.*, s.url AS source_url, s.title AS source_title, s.source_type, s.published_at AS source_published
               FROM research_findings f LEFT JOIN sources s ON s.id=f.source_id
               WHERE f.entity_id=? ORDER BY f.category, f.created_at""", [entity_id])
        e["reviews"] = self.s.all("""SELECT r.*, s.url AS source_url FROM reviews r LEFT JOIN sources s ON s.id=r.source_id
                                    WHERE r.entity_id=?""", [entity_id])
        e["collection_items"] = self.s.all("""SELECT c.*, s.url AS source_url, s.title AS source_title FROM collection_items c
                                             LEFT JOIN sources s ON s.id=c.source_id WHERE c.entity_id=?""", [entity_id])
        e["assessments"] = self.s.all("SELECT * FROM evaluation_criteria WHERE entity_id=?", [entity_id])
        e["score"] = self._score_for(e["project_id"], entity_id)
        e["shortlist"] = self.s.one("SELECT * FROM shortlists WHERE entity_id=?", [entity_id])
        e["decisions"] = self.s.all("SELECT * FROM user_decisions WHERE entity_id=? ORDER BY created_at DESC", [entity_id])
        return e

    def set_assessment(self, entity_id: str, criterion_id: str, rating, rationale: str,
                       basis: str = "evidence", finding_ids=None, by: str = "user") -> dict:
        existing = self.s.one("SELECT * FROM evaluation_criteria WHERE entity_id=? AND criterion_id=?", [entity_id, criterion_id])
        row = {"entity_id": entity_id, "criterion_id": criterion_id, "rating": rating, "basis": basis,
               "rationale": rationale, "finding_ids": finding_ids or [], "assessed_by": by}
        r = self.s.update("evaluation_criteria", existing["id"], row) if existing else self.s.insert("evaluation_criteria", row)
        e = self.s.get("entities", entity_id)
        self.rescore(e["project_id"])
        return r

    # -- scoring & shortlist ---------------------------------------------------------
    def rescore(self, project_id: str) -> list[dict]:
        p = self.s.get("research_projects", project_id)
        prof = self.profile(p["profile_id"])
        prefs = self.prefs.effective(p["user_id"], prof["domain"])
        self.s.execute("DELETE FROM entity_scores WHERE project_id=?", [project_id])
        out = []
        for e in self.s.all("SELECT * FROM entities WHERE project_id=?", [project_id]):
            assessed = {a["criterion_id"]: a for a in self.s.all("SELECT * FROM evaluation_criteria WHERE entity_id=?", [e["id"]])}
            sc = scoring.score_entity(prof, e, assessed, prefs)
            self.s.insert("entity_scores", {"project_id": project_id, "entity_id": e["id"], "breakdown": sc,
                                            "score_low": sc["score_low"], "score_high": sc["score_high"],
                                            "score_mid": sc["score_mid"], "band": sc["band"], "computed_at": now()})
            out.append(sc)
        self._refresh_system_shortlist(project_id, prof, out)
        return out

    def _score_for(self, project_id, entity_id):
        r = self.s.one("SELECT breakdown FROM entity_scores WHERE project_id=? AND entity_id=?", [project_id, entity_id])
        return r["breakdown"] if r else None

    def _refresh_system_shortlist(self, project_id, prof, scored):
        ents = {e["id"]: e for e in self.s.all("SELECT * FROM entities WHERE project_id=?", [project_id])}
        picks, _ = outputs.generate_shortlist(prof, scored, ents)
        # system rows are regenerated; user decisions (saved/rejected) are never overwritten
        self.s.execute("DELETE FROM shortlists WHERE project_id=? AND origin='system'", [project_id])
        user_rows = {r["entity_id"] for r in self.s.all("SELECT entity_id FROM shortlists WHERE project_id=? AND origin='user'", [project_id])}
        for x in picks:
            if x["entity_id"] not in user_rows:
                self.s.insert("shortlists", {"project_id": project_id, "entity_id": x["entity_id"], "status": "recommended",
                                             "origin": "system", "reason": x["reason"], "position": x["position"]})

    def ranking(self, project_id: str) -> dict:
        p = self.s.get("research_projects", project_id)
        prof = self.profile(p["profile_id"])
        scored = [r["breakdown"] for r in self.s.all("SELECT breakdown FROM entity_scores WHERE project_id=?", [project_id])]
        if not scored:
            scored = self.rescore(project_id)
        ents = {e["id"]: e for e in self.s.all("SELECT * FROM entities WHERE project_id=?", [project_id])}
        shortlist, excluded = outputs.generate_shortlist(prof, scored, ents)
        user_rows = {r["entity_id"]: r for r in self.s.all("SELECT * FROM shortlists WHERE project_id=? AND origin='user'", [project_id])}
        for x in shortlist + excluded:
            u = user_rows.get(x["entity_id"])
            x["user_status"] = u["status"] if u else None
        # user-saved entities that the system didn't pick still appear in the shortlist
        sys_ids = {x["entity_id"] for x in shortlist}
        for eid, u in user_rows.items():
            if u["status"] == "saved" and eid not in sys_ids:
                x = next((y for y in excluded if y["entity_id"] == eid), None)
                if x:
                    excluded.remove(x)
                    shortlist.append({**x, "position": len(shortlist) + 1, "reason": "Added by you.", "caveats": [x["reason"]]})
        rows = sorted(scored, key=lambda s: (s["score_mid"] is not None, s["score_mid"] or 0, s["score_low"]), reverse=True)
        for r in rows:
            e = ents[r["entity_id"]]
            r["name"], r["kind"], r["status"] = e["name"], e["kind"], e["discovery_status"]
            r["price"] = (e["attributes"] or {}).get("bridal_price_inr") or (e["attributes"] or {}).get("per_plate_inr")
        return {"criteria": prof["evaluation"]["criteria"], "ranking": rows,
                "shortlist": [s for s in shortlist if s.get("user_status") != "rejected"],
                "excluded": excluded,
                "rejected": [s for s in shortlist if s.get("user_status") == "rejected"]}

    def set_shortlist(self, project_id: str, entity_id: str, status: str, reason: str | None = None,
                      user_id: str = DEFAULT_USER) -> dict:
        if status not in ("saved", "rejected", "recommended"):
            raise ValueError("status must be saved, rejected or recommended")
        self.s.execute("DELETE FROM shortlists WHERE project_id=? AND entity_id=?", [project_id, entity_id])
        if status != "recommended":
            self.s.insert("shortlists", {"project_id": project_id, "entity_id": entity_id, "status": status,
                                         "origin": "user", "reason": reason})
        self.record_decision(user_id, "shortlisted" if status == "saved" else "rejected" if status == "rejected" else "reset",
                             project_id, entity_id, reason)
        self.rescore(project_id)
        return self.ranking(project_id)

    # -- outputs ---------------------------------------------------------------------
    def report(self, project_id: str) -> dict:
        p = self.s.get("research_projects", project_id)
        prof = self.profile(p["profile_id"])
        prefs = self.prefs.effective(p["user_id"], prof["domain"])
        rk = self.ranking(project_id)
        qs = {}
        for s in rk["shortlist"]:
            e = self.s.get("entities", s["entity_id"])
            sc = self._score_for(project_id, e["id"])
            themes = [t for r in self.s.all("SELECT themes FROM reviews WHERE entity_id=?", [e["id"]]) for t in r["themes"]]
            qs[e["id"]] = outputs.vendor_questions(prof, p["requirements"], prefs, sc, e, themes)
        price_rows = []
        for e in self.s.all("SELECT * FROM entities WHERE project_id=? AND in_scope=1 ORDER BY name", [project_id]):
            pr = (e["attributes"] or {}).get("bridal_price_inr")
            price_rows.append({"entity_id": e["id"], "name": e["name"], "price": pr})
        return {
            "project": {"id": p["id"], "name": p["name"], "requirements": p["requirements"]},
            "directory": self.project(project_id)["ledger"],
            "ranking": rk,
            "price_positioning": price_rows,
            "vendor_questions": qs,
            "visit_sequence": outputs.visit_sequence(self.s, rk["shortlist"]),
            "bibliography": outputs.bibliography(self.s, project_id),
            "generated_at": now(),
        }

    # -- research runs (background) ------------------------------------------------------
    RUN_KINDS = ("discovery", "verify", "enrich", "full")

    def start_run(self, project_id: str, kind: str = "full", background: bool = True,
                  entity_ids: list[str] | None = None, providers: dict | None = None) -> dict:
        """kind: discovery (search + places), verify (presence on Places), enrich (official sites), full (all three).
        `providers` lets tests or callers inject llm/search/places/fetcher."""
        if kind not in self.RUN_KINDS:
            raise ValueError(f"kind must be one of {self.RUN_KINDS}")
        run = self.s.insert("research_runs", {"project_id": project_id, "kind": kind, "status": "queued",
                                              "log": [{"step": "queued", "entity_ids": entity_ids or "all"}]})
        args = (run["id"], entity_ids, providers or {})
        if background:
            t = threading.Thread(target=self._execute_run, args=args, daemon=True)
            self._threads[run["id"]] = t
            t.start()
        else:
            self._execute_run(*args)
        return self.s.get("research_runs", run["id"])

    def _providers(self, injected: dict) -> dict:
        from .providers import get_places
        from .web import Fetcher
        return {"llm": injected.get("llm") or get_llm(), "search": injected.get("search") or get_search(),
                "places": injected.get("places") or get_places(),
                "fetcher": injected.get("fetcher") or Fetcher(self.s)}

    def _execute_run(self, run_id: str, entity_ids: list[str] | None = None, injected: dict | None = None):
        from .research import enrich, presence
        run = self.s.get("research_runs", run_id)
        p = self.s.get("research_projects", run["project_id"])
        prof = self.profile(p["profile_id"])
        pv = self._providers(injected or {})
        usage, log = Usage(), []
        kind = run["kind"]
        self.s.update("research_runs", run_id, {"status": "running", "attempts": 1})
        progress = lambda: self.s.update("research_runs", run_id, {"log": log, "usage": usage.as_dict()})  # noqa: E731
        did_something = False
        try:
            if kind in ("discovery", "full"):
                r1 = discovery.run_discovery(self.s, p, prof, pv["llm"], pv["search"], usage, log)
                if pv["places"].name != "none":
                    r2 = presence.discover_places(self.s, p, prof, pv["places"], usage, log)
                else:
                    r2 = {"skipped": True}
                    log.append({"step": "places_discovery", "status": "skipped", "detail": "No Places key (set GOOGLE_PLACES_API_KEY)."})
                did_something |= not (r1.get("skipped") and r2.get("skipped"))
                progress()

            targets = self._run_targets(p["id"], entity_ids)
            if kind in ("verify", "full"):
                if pv["places"].name == "none":
                    log.append({"step": "verify", "status": "skipped", "detail": "No Places key (set GOOGLE_PLACES_API_KEY)."})
                else:
                    for e in targets:
                        did_something |= self._per_entity(log, e, "verify",
                            lambda e=e: presence.verify_entity(self.s, p, prof, e, pv["places"], usage, log))
                        progress()
                    targets = self._run_targets(p["id"], entity_ids)

            if kind in ("enrich", "full"):
                for e in targets:
                    did_something |= self._per_entity(log, e, "enrich",
                        lambda e=e: enrich.enrich_entity(self.s, p, prof, self.s.get("entities", e["id"]),
                                                         pv["fetcher"], pv["llm"], pv["search"], usage, log))
                    progress()
                usage_fetch = getattr(pv["fetcher"], "stats", None)
                if usage_fetch:
                    log.append({"step": "fetch_stats", **usage_fetch})
            self.rescore(p["id"])
            self.s.update("research_runs", run_id, {"status": "done" if did_something else "skipped",
                                                    "log": log, "usage": usage.as_dict()})
        except Exception as e:  # noqa: BLE001
            log.append({"step": "error", "detail": str(e), "trace": traceback.format_exc()[-800:]})
            self.s.update("research_runs", run_id, {"status": "failed", "log": log, "error": str(e), "usage": usage.as_dict()})

    def _run_targets(self, project_id: str, entity_ids: list[str] | None) -> list[dict]:
        rows = self.s.all("SELECT * FROM entities WHERE project_id=? AND discovery_status NOT IN ('duplicate','out_of_scope') ORDER BY name",
                          [project_id])
        return [r for r in rows if not entity_ids or r["id"] in entity_ids]

    @staticmethod
    def _per_entity(log: list, entity: dict, step: str, fn) -> bool:
        """One entity's failure never stops the run; each is retried once."""
        for attempt in (1, 2):
            try:
                res = fn() or {}
                return not (res.get("skipped") or res.get("error") or res.get("blocked")
                            or ("site" in res and res["site"] is None))
            except Exception as e:  # noqa: BLE001
                if attempt == 2:
                    log.append({"step": step, "entity": entity["name"], "status": "failed", "detail": str(e)[:300]})
        return False

    def run(self, run_id: str) -> dict:
        return self.s.get("research_runs", run_id)

    # -- calibration ---------------------------------------------------------------------
    def calibration_items(self, project_id: str) -> list[dict]:
        rows = self.s.all("""SELECT c.*, e.name AS entity_name, s.url AS source_url, s.title AS source_title
                             FROM collection_items c JOIN entities e ON e.id=c.entity_id
                             LEFT JOIN sources s ON s.id=c.source_id
                             WHERE e.project_id=? ORDER BY e.name, c.title""", [project_id])
        voted = {r["ref_id"] for r in self.s.all("SELECT ref_id FROM preference_signals WHERE source='calibration'")}
        for r in rows:
            r["voted"] = r["id"] in voted
        return rows

    def calibrate(self, project_id: str, item_id: str, vote: str, reason: str | None = None,
                  attributes: list[str] | None = None, user_id: str = DEFAULT_USER) -> dict:
        """vote: like | dislike | neutral | unsure. `attributes` optionally narrows which
        tags the vote is about ("I like the zardozi, not the colour")."""
        pol = {"like": 1, "dislike": -1, "neutral": 0, "unsure": 0}[vote]
        item = self.s.get("collection_items", item_id)
        p = self.s.get("research_projects", project_id)
        scope = self.profile(p["profile_id"])["domain"]
        tags = item["attributes"] or {}
        for attr, vals in tags.items():
            for v in (vals if isinstance(vals, list) else [vals]):
                if attributes and f"{attr}:{v}" not in attributes:
                    continue
                self.prefs.add_signal(user_id, scope, attr, v, pol, "calibration", item_id, reason)
        result = self.prefs.recompute_inferred(user_id, scope)
        self.rescore(project_id)
        return result

    def compare(self, project_id: str, winner_id: str, loser_id: str, reason: str | None = None,
                user_id: str = DEFAULT_USER) -> dict:
        p = self.s.get("research_projects", project_id)
        scope = self.profile(p["profile_id"])["domain"]
        w = self.s.get("collection_items", winner_id)["attributes"] or {}
        l = self.s.get("collection_items", loser_id)["attributes"] or {}
        def flat(t):
            return {(a, v) for a, vs in t.items() for v in (vs if isinstance(vs, list) else [vs])}
        fw, fl = flat(w), flat(l)
        for a, v in fw - fl:
            self.prefs.add_signal(user_id, scope, a, v, 1, "comparison", winner_id, reason)
        for a, v in fl - fw:
            self.prefs.add_signal(user_id, scope, a, v, -1, "comparison", loser_id, reason)
        result = self.prefs.recompute_inferred(user_id, scope)
        self.rescore(project_id)
        return result

    # -- Knowledge & Memory: taste from saved images -----------------------------------
    def _pins(self, path=None, items=None) -> list[dict]:
        if path:
            return pinterest.read_export(path)
        return pinterest.from_items(items or [])

    def taste_inspect(self, path=None, items=None, board_map: dict | None = None) -> dict:
        """Dry run: what is in the export and where each board would go. Stores nothing."""
        pins = self._pins(path, items)
        profiles = self.profiles()
        boards = []
        for b, n in pinterest.board_counts(pins).items():
            name = None if b == "(no board)" else b
            boards.append({"board": b, "pins": n,
                           "secret_pins": sum(1 for p in pins if p["board"] == name and p["secret"]),
                           "with_image": sum(1 for p in pins if p["board"] == name and p["image_url"]),
                           "domain": taste.route_board(name, profiles, board_map)})
        return {"pins": len(pins), "with_image": sum(1 for p in pins if p["image_url"]),
                "with_text": sum(1 for p in pins if p["title"] or p["description"]),
                "boards": boards, "sample": pins[:3]}

    def import_taste(self, path=None, items=None, *, kind: str | None = None, board_map: dict | None = None,
                     include_secret: bool = False, use_vision: bool = True, limit: int | None = None,
                     retag: bool = False, llm=None, label: str | None = None,
                     user_id: str = DEFAULT_USER) -> dict:
        """Import saved pins, tag them, and update inferred preferences.

        board_map: {"Board name": "<domain>" | "auto" | "skip"} overrides the
        automatic board routing. Pins on boards that route nowhere are not
        stored. Secret boards are skipped unless include_secret is set.
        limit caps how many pins are sent for tagging in this call (cost);
        the rest are stored as 'new' and tagged on the next import.
        """
        pins = self._pins(path, items)
        kind = kind or ("pinterest_export" if path else "pinterest_browser")
        profiles = self.profiles()
        by_domain = taste.domain_profiles(profiles)
        if llm is None and use_vision:
            llm = get_llm()
        usage = Usage()
        src = self.s.insert("taste_sources", {"user_id": user_id, "kind": kind,
                                              "label": label or (str(path) if path else kind)})
        st = {"pins_found": len(pins), "tagged": 0, "no_tags": 0, "irrelevant": 0, "waiting": 0,
              "already_tagged": 0, "skipped_secret": 0, "skipped_unmapped": 0, "unmapped_boards": {},
              "notes": []}
        scopes: set[str] = set()
        sent = 0
        for pin in pins:
            if pin["secret"] and not include_secret:
                st["skipped_secret"] += 1
                continue
            route = taste.route_board(pin["board"], profiles, board_map)
            if route not in by_domain and route != "auto":
                st["skipped_unmapped"] += 1
                key = pin["board"] or "(no board)"
                st["unmapped_boards"][key] = st["unmapped_boards"].get(key, 0) + 1
                continue
            fields = {k: pin[k] for k in ("board", "section", "title", "description", "link", "image_url")}
            existing = self.s.one("SELECT * FROM taste_items WHERE user_id=? AND external_id=?",
                                  [user_id, pin["external_id"]])
            if (existing and not retag and existing["status"] in ("tagged", "irrelevant")
                    and (route == "auto" or existing["scope"] == route)):
                self.s.update("taste_items", existing["id"], fields)
                st["already_tagged"] += 1
                scopes.add(existing["scope"])
                continue
            if limit is not None and sent >= limit:
                row = {**fields, "scope": route if route in by_domain else None, "status": "new",
                       "attributes": {}, "tag_basis": None}
                st["waiting"] += 1
            else:
                candidates = by_domain if route == "auto" else {route: by_domain[route]}
                res = taste.tag_pin(pin, candidates, llm, usage)
                sent += 1
                if res["domain"] is None and route == "auto":
                    st["skipped_unmapped"] += 1
                    key = pin["board"] or "(no board)"
                    st["unmapped_boards"][key] = st["unmapped_boards"].get(key, 0) + 1
                    if existing:
                        self.s.execute("DELETE FROM taste_items WHERE id=?", [existing["id"]])
                    continue
                status = "irrelevant" if res["relevant"] is False else "tagged"
                row = {**fields, "scope": res["domain"] or route, "attributes": res["tags"],
                       "tag_basis": res["basis"], "status": status}
                if status == "irrelevant":
                    st["irrelevant"] += 1
                elif res["tags"]:
                    st["tagged"] += 1
                else:
                    st["no_tags"] += 1
                if res["note"].startswith("vision failed") and len(st["notes"]) < 5:
                    st["notes"].append(res["note"])
            row["source_id"] = src["id"]
            if existing:
                self.s.update("taste_items", existing["id"], row)
            else:
                self.s.insert("taste_items", {"user_id": user_id, "external_id": pin["external_id"], **row})
            if row["scope"]:
                scopes.add(row["scope"])
        learned = {sc: self._relearn_taste(user_id, sc, by_domain) for sc in sorted(scopes) if sc in by_domain}
        st["tagger"] = llm.name if (llm is not None and getattr(llm, "name", "none") != "none") else "text only"
        st["usage"] = usage.as_dict()
        self.s.update("taste_sources", src["id"], {"payload": st})
        return {"source_id": src["id"], **st, "learned": learned}

    def _relearn_taste(self, user_id: str, scope: str, by_domain: dict | None = None) -> dict:
        by_domain = by_domain or taste.domain_profiles(self.profiles())
        result = taste.rebuild_signals(self.s, self.prefs, user_id, scope, by_domain[scope])
        for p in self.s.all("SELECT id, profile_id FROM research_projects WHERE user_id=?", [user_id]):
            if self.profile(p["profile_id"])["domain"] == scope:
                self.rescore(p["id"])
        return result

    def taste_summary(self, scope: str | None = None, user_id: str = DEFAULT_USER) -> dict:
        return {"domains": taste.summary(self.s, user_id, self.profiles(), scope),
                "sources": self.s.all("SELECT * FROM taste_sources WHERE user_id=? ORDER BY created_at DESC",
                                      [user_id])}

    def forget_taste(self, scope: str | None = None, user_id: str = DEFAULT_USER) -> dict:
        """Delete imported pins (all, or one domain) and everything learned from them."""
        rows = self.s.all("SELECT DISTINCT scope FROM taste_items WHERE user_id=? AND scope IS NOT NULL", [user_id])
        scopes = [r["scope"] for r in rows if scope in (None, r["scope"])]
        if scope:
            self.s.execute("DELETE FROM taste_items WHERE user_id=? AND scope=?", [user_id, scope])
        else:
            self.s.execute("DELETE FROM taste_items WHERE user_id=?", [user_id])
            self.s.execute("DELETE FROM taste_sources WHERE user_id=?", [user_id])
        by_domain = taste.domain_profiles(self.profiles())
        for sc in scopes:
            if sc in by_domain:
                self._relearn_taste(user_id, sc, by_domain)
        return {"forgotten_scopes": scopes}

    # -- decisions & history -------------------------------------------------------------
    def record_decision(self, user_id, decision, project_id=None, entity_id=None, note=None, payload=None) -> dict:
        d = self.s.insert("user_decisions", {"user_id": user_id, "project_id": project_id, "entity_id": entity_id,
                                             "decision": decision, "note": note, "payload": payload or {}})
        if decision == "budget_revised" and project_id and payload and payload.get("budget"):
            p = self.s.get("research_projects", project_id)
            req = {**p["requirements"], "budget": payload["budget"]}
            self.s.update("research_projects", project_id, {"requirements": req})
            self._requirements_to_preferences(user_id, self.profile(p["profile_id"]), req, project_id)
            self.rescore(project_id)
        return d

    def history(self, user_id: str = DEFAULT_USER) -> dict:
        rows = self.s.all("""SELECT d.*, e.name AS entity_name, p.name AS project_name FROM user_decisions d
                             LEFT JOIN entities e ON e.id=d.entity_id LEFT JOIN research_projects p ON p.id=d.project_id
                             WHERE d.user_id=? ORDER BY d.created_at DESC LIMIT 200""", [user_id])
        runs = self.s.all("""SELECT r.*, p.name AS project_name FROM research_runs r JOIN research_projects p ON p.id=r.project_id
                             WHERE p.user_id=? ORDER BY r.created_at DESC LIMIT 50""", [user_id])
        return {"decisions": rows, "runs": runs}

    def prior_decisions_for(self, user_id: str, entity_name: str) -> list[dict]:
        """Cross-project memory: what the user decided about a same-named entity before."""
        from .store import normalize_name
        key = normalize_name(entity_name)
        return self.s.all("""SELECT d.* FROM user_decisions d JOIN entities e ON e.id=d.entity_id
                             WHERE d.user_id=? AND e.normalized_name=?""", [user_id, key])


def today() -> str:
    return date.today().isoformat()
