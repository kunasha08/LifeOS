"""LifeOS command line.

  python3 -m lifeos.cli doctor                     check keys and internet access
  python3 -m lifeos.cli live-check [--limit N]     research official websites now (no keys needed)
  python3 -m lifeos.cli research [--kind full] [--store NAME] [--project ID]
                                                   full run: discover, verify on Google, research sites
  python3 -m lifeos.cli projects                   list projects

All commands use the same database as the app (default lifeos.db; change with --db).
"""
from __future__ import annotations

import argparse
import os
import sys
import time

from .providers import get_llm, get_places, get_search
from .service import LifeOS
from .web import Fetcher


def _fmt_price(p):
    if not p:
        return "no price"
    f = lambda v: f"₹{v / 100000:.2f}".rstrip("0").rstrip(".") + "L" if v >= 100000 else f"₹{v:,}"  # noqa: E731
    return (f(p["min"]) if p["min"] == p["max"] else f"{f(p['min'])}–{f(p['max'])}") + f" ({p['confidence']})"


def _pick_project(app: LifeOS, pid: str | None) -> dict:
    ps = app.projects()
    if pid:
        return next(p for p in ps if p["id"] == pid)
    return ps[-1]  # the first project created (Ambawatta)


def cmd_doctor(app, a):
    print("Providers")
    print(f"  AI model      : {get_llm().name}  {'' if get_llm().name != 'none' else '(optional: set OPENAI_API_KEY or ANTHROPIC_API_KEY)'}")
    print(f"  Web search    : {get_search().name}  {'' if get_search().name != 'none' else '(optional: set TAVILY_API_KEY or BRAVE_API_KEY)'}")
    print(f"  Google Places : {get_places().name}  {'' if get_places().name != 'none' else '(needed for presence checks: set GOOGLE_PLACES_API_KEY)'}")
    print(f"  Headless browser for JS sites: {'on' if os.environ.get('LIFEOS_BROWSER') == '1' else 'off (LIFEOS_BROWSER=1 to enable; needs playwright)'}")
    print("Internet")
    f = Fetcher(None, retries=0, timeout=10)
    for url in ("https://www.example.com/", "https://places.googleapis.com/"):
        try:
            r = f.get(url, use_cache=False)
            print(f"  {url:38} reachable (HTTP {r.status})")
        except Exception as e:  # noqa: BLE001
            print(f"  {url:38} NOT reachable: {e}")


def _print_run(app, run_id):
    r = app.run(run_id)
    print(f"\nRun {r['status']} — {r['kind']}")
    for step in r["log"]:
        if step.get("step") in ("enrich", "verify", "places_discovery", "discovery") and (step.get("entity") or step.get("status")):
            bits = [step.get("entity") or step["step"], step.get("status", "")]
            for k in ("relation", "distance_m", "site", "items", "main_items", "new_entities", "detail"):
                if step.get(k) not in (None, ""):
                    bits.append(f"{k}={step[k]}")
            print("  " + " · ".join(str(b) for b in bits if b != ""))
        elif step.get("step") == "fetch_stats":
            print(f"  pages fetched: {step['requests']}, from cache: {step['cache_hits']}, blocked by robots.txt: {step['blocked']}, errors: {step['errors']}")
    u = r["usage"] or {}
    print(f"API calls: {u.get('calls', {})} · estimated cost ${u.get('est_cost_usd', 0)}")


def _watch(app, run_id):
    last = 0
    while app.run(run_id)["status"] in ("queued", "running"):
        n = len(app.run(run_id)["log"] or [])
        if n != last:
            print(f"  … {n} steps", end="\r")
            last = n
        time.sleep(1)


def cmd_live_check(app, a):
    p = _pick_project(app, a.project)
    ents = [e for e in app._run_targets(p["id"], None) if e["official_url"]][: a.limit]
    print(f"Researching {len(ents)} official websites for '{p['name']}' (no API keys needed)…")
    run = app.start_run(p["id"], "enrich", background=True, entity_ids=[e["id"] for e in ents])
    _watch(app, run["id"])
    _print_run(app, run["id"])
    print("\nResult per store:")
    for e in ents:
        cur = app.s.get("entities", e["id"])
        print(f"  {cur['name']:32} {_fmt_price((cur['attributes'] or {}).get('bridal_price_inr'))}")


def cmd_research(app, a):
    p = _pick_project(app, a.project)
    ids = None
    if a.store:
        ids = [e["id"] for e in app._run_targets(p["id"], None) if a.store.lower() in e["name"].lower()]
        if not ids:
            sys.exit(f"No store matching '{a.store}'")
    print(f"Running '{a.kind}' research on '{p['name']}'" + (f" for {len(ids)} store(s)" if ids else "") + "…")
    run = app.start_run(p["id"], a.kind, background=True, entity_ids=ids)
    _watch(app, run["id"])
    _print_run(app, run["id"])


def cmd_projects(app, a):
    for p in app.projects():
        print(f"{p['id']}  {p['name']}  ({p['entity_count']} entities)")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="lifeos", description="LifeOS command line")
    ap.add_argument("--db", default="lifeos.db")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor")
    lc = sub.add_parser("live-check")
    lc.add_argument("--limit", type=int, default=8)
    lc.add_argument("--project")
    rs = sub.add_parser("research")
    rs.add_argument("--kind", default="full", choices=LifeOS.RUN_KINDS)
    rs.add_argument("--store")
    rs.add_argument("--project")
    sub.add_parser("projects")
    a = ap.parse_args(argv)
    app = LifeOS(a.db)
    {"doctor": cmd_doctor, "live-check": cmd_live_check, "research": cmd_research, "projects": cmd_projects}[a.cmd](app, a)


if __name__ == "__main__":
    main()
