"""HTTP JSON API + static frontend, standard library only.

Run:  python -m lifeos.server [--port 8000] [--db lifeos.db]

The route table below is the API contract (also documented in
docs/ARCHITECTURE.md). A FastAPI app can mount the same LifeOS service
with identical paths when the stack grows.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import re
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .profiles import ProfileError
from .service import DEFAULT_USER, LifeOS

FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
ROUTES: list[tuple[str, re.Pattern, str]] = []


def route(method: str, pattern: str):
    def deco(fn):
        ROUTES.append((method, re.compile("^" + pattern + "$"), fn.__name__))
        return fn
    return deco


class API:
    def __init__(self, app: LifeOS):
        self.app = app

    @route("GET", r"/api/health")
    def health(self, q, b):
        from .providers import get_llm, get_search
        from .providers import get_places
        return {"ok": True, "llm": get_llm().name, "search": get_search().name, "places": get_places().name}

    # profiles
    @route("GET", r"/api/profiles")
    def list_profiles(self, q, b):
        return list(self.app.profiles().values())

    @route("POST", r"/api/profiles")
    def add_profile(self, q, b):
        return self.app.save_profile(b)["config"]

    # projects
    @route("GET", r"/api/projects")
    def list_projects(self, q, b):
        return self.app.projects()

    @route("POST", r"/api/projects")
    def draft_project(self, q, b):
        return self.app.draft_project(b["text"])

    @route("GET", r"/api/projects/(?P<pid>[\w-]+)")
    def get_project(self, q, b, pid):
        return self.app.project(pid)

    @route("POST", r"/api/projects/(?P<pid>[\w-]+)/confirm")
    def confirm(self, q, b, pid):
        return self.app.confirm_requirements(pid, b)

    @route("GET", r"/api/projects/(?P<pid>[\w-]+)/ranking")
    def ranking(self, q, b, pid):
        return self.app.ranking(pid)

    @route("GET", r"/api/projects/(?P<pid>[\w-]+)/report")
    def report(self, q, b, pid):
        return self.app.report(pid)

    @route("POST", r"/api/projects/(?P<pid>[\w-]+)/shortlist")
    def shortlist(self, q, b, pid):
        return self.app.set_shortlist(pid, b["entity_id"], b["status"], b.get("reason"))

    @route("POST", r"/api/projects/(?P<pid>[\w-]+)/runs")
    def start_run(self, q, b, pid):
        return self.app.start_run(pid, b.get("kind", "full"), entity_ids=b.get("entity_ids"))

    @route("GET", r"/api/runs/(?P<rid>[\w-]+)")
    def get_run(self, q, b, rid):
        return self.app.run(rid)

    @route("GET", r"/api/projects/(?P<pid>[\w-]+)/calibration")
    def calibration(self, q, b, pid):
        return self.app.calibration_items(pid)

    @route("POST", r"/api/projects/(?P<pid>[\w-]+)/calibration")
    def calibrate(self, q, b, pid):
        if "winner_id" in b:
            return self.app.compare(pid, b["winner_id"], b["loser_id"], b.get("reason"))
        return self.app.calibrate(pid, b["item_id"], b["vote"], b.get("reason"), b.get("attributes"))

    # entities
    @route("GET", r"/api/entities/(?P<eid>[\w-]+)")
    def entity(self, q, b, eid):
        return self.app.entity(eid)

    @route("POST", r"/api/entities/(?P<eid>[\w-]+)/assessments")
    def assess(self, q, b, eid):
        return self.app.set_assessment(eid, b["criterion_id"], b.get("rating"), b.get("rationale", "Set by user"),
                                       b.get("basis", "inference"), b.get("finding_ids"), by="user")

    # preferences
    @route("GET", r"/api/preferences")
    def prefs(self, q, b):
        scope = (q.get("scope") or [None])[0]
        rows = self.app.prefs.list(DEFAULT_USER, [scope, "global"] if scope else None)
        eff = self.app.prefs.effective(DEFAULT_USER, scope) if scope else None
        return {"preferences": rows, "effective": eff}

    @route("POST", r"/api/preferences")
    def set_pref(self, q, b):
        r = self.app.prefs.set(DEFAULT_USER, b.get("scope", "global"), b["key"], b["value"],
                               kind=b.get("kind", "explicit"), provenance="user")
        self._rescore_scope(b.get("scope"))
        return r

    @route("PATCH", r"/api/preferences/(?P<prid>[\w-]+)")
    def patch_pref(self, q, b, prid):
        r = self.app.prefs.update(prid, b)
        self.app.record_decision(DEFAULT_USER, "preference_changed", note=r["key"], payload={"id": prid, **b})
        self._rescore_scope(r["scope"])
        return r

    @route("POST", r"/api/preferences/(?P<prid>[\w-]+)/confirm")
    def confirm_pref(self, q, b, prid):
        scope = self.app.s.get("user_preferences", prid)["scope"]
        r = self.app.prefs.confirm_inferred(prid)
        self._rescore_scope(scope)
        return r

    def _rescore_scope(self, scope):
        for p in self.app.projects():
            if scope in (None, "global") or self.app.profile(p["profile_id"])["domain"] == scope:
                self.app.rescore(p["id"])

    # decisions & history
    @route("POST", r"/api/decisions")
    def decision(self, q, b):
        return self.app.record_decision(DEFAULT_USER, b["decision"], b.get("project_id"), b.get("entity_id"),
                                        b.get("note"), b.get("payload"))

    # taste memory (Knowledge & Memory)
    @route("GET", r"/api/taste")
    def taste_summary(self, q, b):
        return self.app.taste_summary((q.get("scope") or [None])[0])

    @route("POST", r"/api/taste/inspect")
    def taste_inspect(self, q, b):
        return self.app.taste_inspect(b.get("path"), b.get("items"), b.get("board_map"))

    @route("POST", r"/api/taste/import")
    def taste_import(self, q, b):
        """Body: {path | items, board_map?, include_secret?, use_vision?, limit?, retag?}.
        `path` is a file on this machine (the app runs locally)."""
        return self.app.import_taste(b.get("path"), b.get("items"), kind=b.get("kind"),
                                     board_map=b.get("board_map"), include_secret=bool(b.get("include_secret")),
                                     use_vision=b.get("use_vision", True), limit=b.get("limit"),
                                     retag=bool(b.get("retag")))

    @route("POST", r"/api/taste/forget")
    def taste_forget(self, q, b):
        return self.app.forget_taste(b.get("scope"))

    # wellness (health data stays in the local database)
    @route("GET", r"/api/wellness")
    def wellness_overview(self, q, b):
        return self.app.wellness.overview(DEFAULT_USER)

    @route("POST", r"/api/wellness/settings")
    def wellness_settings(self, q, b):
        return self.app.wellness.set_settings(DEFAULT_USER, b.get("wake"), b.get("sleep"))

    @route("POST", r"/api/wellness/items")
    def wellness_add_item(self, q, b):
        return self.app.wellness.add_item(DEFAULT_USER, b)

    @route("PATCH", r"/api/wellness/items/(?P<iid>[\w-]+)")
    def wellness_update_item(self, q, b, iid):
        return self.app.wellness.update_item(iid, b)

    @route("POST", r"/api/wellness/goals")
    def wellness_draft_goal(self, q, b):
        return self.app.wellness.draft_goal(DEFAULT_USER, b["text"])

    @route("POST", r"/api/wellness/goals/(?P<gid>[\w-]+)/confirm")
    def wellness_confirm_goal(self, q, b, gid):
        return self.app.wellness.confirm_goal(gid, b.get("edits"))

    @route("POST", r"/api/wellness/goals/(?P<gid>[\w-]+)/dismiss")
    def wellness_dismiss_goal(self, q, b, gid):
        return self.app.wellness.dismiss_goal(gid)

    @route("POST", r"/api/wellness/diet")
    def wellness_diet(self, q, b):
        return self.app.wellness.import_diet(DEFAULT_USER, b["text"], b.get("label"), b.get("source", "nutritionist"))

    @route("GET", r"/api/wellness/day")
    def wellness_day(self, q, b):
        return self.app.wellness.day(DEFAULT_USER, (q.get("day") or ["today"])[0])

    @route("GET", r"/api/wellness/week")
    def wellness_week(self, q, b):
        return self.app.wellness.week(DEFAULT_USER)

    @route("GET", r"/api/wellness/questions")
    def wellness_questions(self, q, b):
        return self.app.wellness.doctor_questions(DEFAULT_USER)

    @route("GET", r"/api/wellness/export")
    def wellness_export(self, q, b):
        return self.app.wellness.export(DEFAULT_USER)

    @route("POST", r"/api/wellness/forget")
    def wellness_forget(self, q, b):
        if b.get("confirm") != "forget":
            raise ValueError('send {"confirm": "forget"} to delete all wellness data')
        return self.app.wellness.forget(DEFAULT_USER)

    @route("GET", r"/api/history")
    def history(self, q, b):
        return self.app.history()


def make_handler(api: API):
    class Handler(BaseHTTPRequestHandler):
        server_version = "LifeOS/0.1"

        def log_message(self, fmt, *args):  # quieter logs
            if not self.path.startswith("/api/runs"):
                super().log_message(fmt, *args)

        def _send(self, code, payload, ctype="application/json"):
            body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _dispatch(self, method):
            url = urlparse(self.path)
            if not url.path.startswith("/api/"):
                return self._static(url.path)
            for m, rx, name in ROUTES:
                match = rx.match(url.path)
                if m == method and match:
                    try:
                        n = int(self.headers.get("Content-Length") or 0)
                        body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                        return self._send(200, getattr(api, name)(parse_qs(url.query), body, **match.groupdict()))
                    except KeyError as e:
                        return self._send(404 if method == "GET" else 400, {"error": f"not found or missing field: {e}"})
                    except (ValueError, ProfileError) as e:
                        return self._send(400, {"error": str(e)})
                    except Exception as e:  # noqa: BLE001
                        traceback.print_exc()
                        return self._send(500, {"error": str(e)})
            self._send(404, {"error": "no such route"})

        def _static(self, path):
            p = (FRONTEND / (path.lstrip("/") or "index.html")).resolve()
            if not str(p).startswith(str(FRONTEND)) or not p.is_file():
                p = FRONTEND / "index.html"  # SPA fallback
            ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
            self._send(200, p.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text") or "javascript" in ctype else ""))

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_PATCH(self):
            self._dispatch("PATCH")

    return Handler


def main():
    ap = argparse.ArgumentParser(description="Run LifeOS")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db", default="lifeos.db")
    a = ap.parse_args()
    app = LifeOS(a.db)
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(API(app)))
    print(f"LifeOS running at http://{a.host}:{a.port}  (db: {a.db})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
