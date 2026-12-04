"""Export the full designer breakdown of the first project as JSON (used for the shareable page)."""
import json, sys
from lifeos.service import LifeOS

app = LifeOS(sys.argv[2] if len(sys.argv) > 2 else ":memory:")
pid = app.projects()[-1]["id"]
rk, rep = app.ranking(pid), app.report(pid)
status = {s["entity_id"]: ("short", s["reason"], s.get("caveats", []), s["position"]) for s in rk["shortlist"]}
status.update({s["entity_id"]: ("excl", s["reason"], [], None) for s in rk["excluded"]})
ents = []
for row in app.s.all("SELECT id FROM entities WHERE project_id=?", [pid]):
    d = app.entity(row["id"])
    st, why, cav, pos = status.get(d["id"], ("excl", "", [], None))
    group = ("out" if d["discovery_status"] == "out_of_scope" else "short" if st == "short"
             else "unverified" if d["discovery_status"] == "unverified" else "considered")
    sc = d["score"] or {}
    ents.append({"name": d["name"], "kind": d["kind"], "presence": d["discovery_status"], "group": group, "position": pos,
                 "reason": why, "caveats": cav, "summary": d["summary"], "notes": d["notes"],
                 "address": [l["address"] for l in d["locations"]], "url": d["official_url"],
                 "price": (d["attributes"] or {}).get("bridal_price_inr"),
                 "score": sc.get("score_mid"), "low": sc.get("score_low"), "high": sc.get("score_high"), "band": sc.get("band"),
                 "criteria": [{"label": c["label"], "w": c["weight"], "r": c["rating"], "basis": c["basis"], "why": c["rationale"]} for c in sc.get("criteria", [])],
                 "reviews": [{"platform": r["platform"], "rating": r["rating"], "count": r["rating_count"], "summary": r["summary"]} for r in d["reviews"]],
                 "findings": [{"cat": f["category"], "text": f["content"], "type": f["evidence_type"], "conf": f["confidence"],
                               "src": f["source_title"], "url": f["source_url"], "date": f["source_published"]} for f in d["findings"]]})
order = {"short": 0, "considered": 1, "unverified": 2, "out": 3}
ents.sort(key=lambda x: (order[x["group"]], x["position"] or 99, -(x["score"] or 0), x["name"]))
json.dump({"entities": ents, "sources": len(rep["bibliography"]), "accessed": "31 Oct – 1 Nov 2026 (Google Maps, brand sites, WedMeGood, WeddingWire, Aza, Pernia)"},
          open(sys.argv[1], "w"), ensure_ascii=False)
print(len(ents), "entities")
