"""LifeOS command line.

  python3 -m lifeos.cli doctor                     check keys and internet access
  python3 -m lifeos.cli live-check [--limit N]     research official websites now (no keys needed)
  python3 -m lifeos.cli research [--kind full] [--store NAME] [--project ID]
                                                   full run: discover, verify on Google, research sites
  python3 -m lifeos.cli projects                   list projects
  python3 -m lifeos.cli taste inspect EXPORT.zip    what's in a Pinterest export, where each board would go
  python3 -m lifeos.cli taste import EXPORT.zip [--board "Name=fashion.bridal"] [--limit N] [--no-vision]
                                                   learn your taste from your saved pins
  python3 -m lifeos.cli taste show [--scope fashion.bridal]
  python3 -m lifeos.cli taste forget [--scope ...]  delete imported pins and what was learned from them
  python3 -m lifeos.cli wellness goal "start taking Ferric Glow every morning"   draft, confirm, save
  python3 -m lifeos.cli wellness diet PLAN.txt      load the nutritionist's weekly plan
  python3 -m lifeos.cli wellness day [today|mon|2026-12-14]   the timed routine, with reasons
  python3 -m lifeos.cli wellness load SETUP.json    settings + items + diet in one go (keep the file out of git)
  python3 -m lifeos.cli wellness settings 08:00 01:00   wake and sleep times
  python3 -m lifeos.cli wellness items|questions|export|forget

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


def _board_map(pairs):
    out = {}
    for p in pairs or []:
        if "=" not in p:
            sys.exit(f"--board needs NAME=DOMAIN (or NAME=auto / NAME=skip), got {p!r}")
        k, v = p.rsplit("=", 1)
        out[k.strip()] = v.strip()
    return out


def _pins_input(a):
    if a.file.lower().endswith(".json") and a.browser:
        import json
        with open(a.file) as f:
            return None, json.load(f)
    return a.file, None


def cmd_taste(app, a):
    domains = sorted({p["domain"] for p in app.profiles().values()})
    if a.action == "inspect":
        path, items = _pins_input(a)
        r = app.taste_inspect(path, items, _board_map(a.board))
        print(f"{r['pins']} pins found · {r['with_image']} with an image · {r['with_text']} with a title/description\n")
        print(f"{'Board':40} {'Pins':>5} {'Secret':>7}  Goes to")
        for b in r["boards"]:
            print(f"{b['board'][:40]:40} {b['pins']:>5} {b['secret_pins']:>7}  {b['domain'] or '— not used'}")
        print(f"\nDomains: {', '.join(domains)}. Map a board with --board \"Board name=DOMAIN\" "
              "(or =auto to decide pin by pin, =skip to leave it out).")
        if not r["pins"]:
            print("No pins recognised. The export layout may differ from what the parser expects; "
                  "see lifeos/knowledge/pinterest.py.")
    elif a.action == "import":
        path, items = _pins_input(a)
        llm = get_llm()
        if not a.no_vision and llm.name == "none":
            print("No AI key set, so pins are tagged from their titles/descriptions only "
                  "(set OPENAI_API_KEY or ANTHROPIC_API_KEY to read the images).")
        r = app.import_taste(path, items, board_map=_board_map(a.board), include_secret=a.include_secret,
                             use_vision=not a.no_vision, limit=a.limit, retag=a.retag)
        print(f"Pins found {r['pins_found']} · tagged {r['tagged']} · no tags {r['no_tags']} · "
              f"not relevant {r['irrelevant']} · already done {r['already_tagged']} · waiting {r['waiting']}")
        print(f"Skipped: {r['skipped_secret']} secret, {r['skipped_unmapped']} on unmapped boards"
              + (f" ({', '.join(list(r['unmapped_boards'])[:6])})" if r["unmapped_boards"] else ""))
        for n in r["notes"]:
            print(f"  note: {n}")
        print(f"Tagger: {r['tagger']} · estimated cost ${r['usage'].get('est_cost_usd', 0)}")
        for sc, l in r["learned"].items():
            print(f"\n{sc}: learned from {l['tagged_pins']} tagged pins")
            for x in l["signals_from"]:
                print(f"  {x['attribute']:22} {x['value']:18} {x['pins']} pins ({int(x['share'] * 100)}%)")
            for c in l["conflicts"]:
                print(f"  CONFLICT with something you said: {c['attribute']} {c['value']}")
    elif a.action == "show":
        r = app.taste_summary(a.scope)
        if not r["domains"]:
            print("No saved pins imported yet. Run: taste import <your Pinterest export>")
        for sc, d in r["domains"].items():
            print(f"\n{d['label']} ({sc}) — {d['pins']} pins from {', '.join(d['boards'][:5])}")
            print(f"  tagged {d['tagged']}, not relevant {d['irrelevant']}, untagged {d['untagged']} · "
                  f"a value counts at ≥{d['thresholds']['min_pins']} pins and ≥{int(d['thresholds']['min_share'] * 100)}%")
            for v in d["values"][:15]:
                mark = "✓" if v["counts"] else " "
                print(f"  {mark} {v['attribute']:22} {v['value']:18} {v['pins']:>3} pins ({int(v['share'] * 100)}%)")
            if d["inferred_preferences"]:
                print("  Inferred preferences (confirm or reject them in the app):")
                for p in d["inferred_preferences"]:
                    print(f"    {p['attribute']}: {p['value']}  confidence {p['confidence']}  — {p['provenance']}")
    elif a.action == "forget":
        print(app.forget_taste(a.scope))


def cmd_wellness(app, a):
    w, uid = app.wellness, "u_default"
    print("Not medical advice. Check timings and interactions with your doctor.\n")
    if a.action == "goal":
        g = w.draft_goal(uid, " ".join(a.args))
        d = g["payload"]
        print(f"{d['action'].upper()}: {d['name']}" + (f" {d['dose']}" if d.get("dose") else ""))
        print(f"  when: {', '.join(w.rules['windows'][x]['label'] for x in d['windows']) or '-'}"
              f" · days: {', '.join(['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'][i] for i in d['days'])}"
              f" · from {d['start_date']}" + (f" to {d['end_date']}" if d.get("end_date") else ""))
        for x in d["assumptions"]:
            print(f"  note: {x}")
        if a.yes or input("Save this? [y/N] ").strip().lower() == "y":
            r = w.confirm_goal(g["id"])
            print(f"Saved: {r['item']['name']}")
        else:
            w.dismiss_goal(g["id"])
            print("Not saved.")
    elif a.action == "diet":
        if not a.args:
            sys.exit("wellness diet needs the plan file")
        with open(a.args[0], encoding="utf-8") as f:
            p = w.import_diet(uid, f.read(), label=os.path.basename(a.args[0]))
        for d, meals in p["payload"]["days"].items():
            print(f"{d}: " + "; ".join(f"{m['time']} {m['foods']}" for m in meals))
        for n in p["payload"]["notes"]:
            print(f"note: {n}")
        for line in p["payload"]["unparsed"]:
            print(f"  not used: {line}")
    elif a.action == "day":
        r = w.day(uid, a.args[0] if a.args else "today")
        print(f"{r['day'].capitalize()} {r['date'] or ''}")
        for e in r["timeline"]:
            if e["type"] == "dose":
                print(f"  {e['time']}  ● {e['label']}" + (f" {e['dose']}" if e.get("dose") else ""))
                for x in e["reasons"]:
                    print(f"           {x['text']}")
                for c in e["conflicts"]:
                    print(f"           ! {c['detail']} Ask your doctor.")
            else:
                print(f"  {e['time']}    {e['label']}")
        for n in r["notes"]:
            print(f"note: {n}")
    elif a.action == "load":
        import json
        if not a.args:
            sys.exit("wellness load needs the setup file")
        with open(a.args[0], encoding="utf-8") as f:
            r = w.load(uid, json.load(f))
        print(f"Settings: {r['settings']}")
        print(f"Added: {', '.join(r['added']) or '-'}\nUpdated: {', '.join(r['updated']) or '-'}")
        if r["diet"]:
            print(f"Diet plan: {r['diet']['label']}")
            for n in r["diet"]["notes"]:
                print(f"  note: {n}")
    elif a.action == "settings":
        print(w.set_settings(uid, *(a.args[:2] + [None, None])[:2]))
    elif a.action == "items":
        for i in w.items(uid):
            print(f"{'active ' if i['active'] else 'stopped'} {i['name']} {i.get('dose') or ''} · {', '.join(i['windows'])}"
                  f" · contains: {', '.join(i['tags']) or 'unknown'} ({i['tags_basis']})")
    elif a.action == "questions":
        for q in w.doctor_questions(uid):
            print(f"- {q['question']}" + (f"\n    ({q['source']['title']})" if q.get("source") else ""))
    elif a.action == "export":
        import json
        print(json.dumps(w.export(uid), indent=2, ensure_ascii=False, default=str))
    elif a.action == "forget":
        if a.yes or input("Delete ALL wellness data? Type 'forget': ").strip() == "forget":
            print(w.forget(uid))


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
    ts = sub.add_parser("taste", help="learn taste from your saved Pinterest pins")
    ts.add_argument("action", choices=["inspect", "import", "show", "forget"])
    ts.add_argument("file", nargs="?", help="Pinterest export (.zip, folder or file), or a pins .json with --browser")
    ts.add_argument("--board", action="append", help='map a board: "Board name=fashion.bridal" (or =auto / =skip)')
    ts.add_argument("--limit", type=int, help="tag at most N pins this run (the rest wait for the next run)")
    ts.add_argument("--no-vision", action="store_true", help="tag from pin text only (no AI cost)")
    ts.add_argument("--include-secret", action="store_true", help="also read secret boards")
    ts.add_argument("--retag", action="store_true", help="re-tag pins that were already tagged")
    ts.add_argument("--browser", action="store_true", help="FILE is a JSON list of pins captured in the browser")
    ts.add_argument("--scope")
    ws = sub.add_parser("wellness", help="medications, supplements, diet plan and the daily routine")
    ws.add_argument("action", choices=["goal", "diet", "day", "load", "settings", "items", "questions", "export", "forget"])
    ws.add_argument("args", nargs="*")
    ws.add_argument("--yes", action="store_true", help="don't ask before saving or deleting")
    a = ap.parse_args(argv)
    if a.cmd == "taste" and a.action in ("inspect", "import") and not a.file:
        sys.exit("taste inspect/import needs the export file")
    app = LifeOS(a.db)
    {"doctor": cmd_doctor, "live-check": cmd_live_check, "research": cmd_research, "projects": cmd_projects,
     "taste": cmd_taste, "wellness": cmd_wellness}[a.cmd](app, a)


if __name__ == "__main__":
    main()
