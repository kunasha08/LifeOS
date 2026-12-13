# LifeOS — notes for Claude Code

Full history, research findings and the original brief: **HANDOFF.md** and **docs/brief.md**. Read HANDOFF.md once at the start of a new session.

LifeOS is a personal AI operating system. Five planned capability areas:
1. **Research & Vendor Intelligence (Sub-C)** — built (this repo's MVP)
2. Knowledge & Memory
3. Planning & Coordination
4. Execution & Automation (consequential actions always need explicit user approval)
5. Analysis & Decision Intelligence

Principles from the original brief: one central personal-intelligence layer; reusable capabilities instead of one agent per task; new domains through configuration, not code; every important claim traceable to a source; never fabricate; keep inferences separate from stated preferences; no microservices or extra infrastructure without a demonstrated need.

## Run and test

```bash
cd backend
python3 -m lifeos.server                 # app at http://127.0.0.1:8000
python3 -m unittest discover -s tests    # 79 tests, all offline
python3 -m lifeos.cli doctor             # keys + internet check
python3 -m lifeos.cli live-check         # read brand websites (no keys needed)
python3 -m lifeos.cli research           # full run (needs GOOGLE_PLACES_API_KEY)
python3 -m lifeos.cli taste inspect|import|show|forget EXPORT.zip   # Pinterest taste
python3 -m lifeos.cli wellness goal|diet|day|load|settings|items|questions|export|forget   # Wellness
```

The code uses only the Python standard library because the first build environment couldn't install packages. That constraint no longer applies on a normal machine. The planned migration is FastAPI (same routes as `server.py`) + Next.js + Supabase (`schema.sql` is written to be Postgres-compatible); only `store.py` and the HTTP/UI layers should need replacing.

## Layout

- `backend/lifeos/service.py` — `LifeOS` service: projects, runs, scoring, shortlist, calibration, decisions
- `backend/lifeos/profiles/*.json` — research profiles (domain config: discovery, location centre, dimensions, criteria + weights, enrichment rules)
- `backend/lifeos/research/` — `requirements` (NL → requirements), `discovery` (search + ledger), `presence` (Google Places verify/discover/reviews), `enrich` (official-site prices + tags), `scoring`, `outputs`
- `backend/lifeos/web/` — polite fetcher (robots.txt, rate limit, retries, cache, optional Playwright) + extractors (HTML, schema.org, Shopify, price text)
- `backend/lifeos/knowledge/` — Knowledge & Memory: `pinterest` (tolerant export/browser-pin parser), `taste` (board→domain routing, vision/text tagging, prevalence thresholds → `pinterest` signals → inferred prefs)
- `backend/lifeos/wellness/` — Wellness: `parse` (goals and diet plan from plain text), `schedule` (timed routine around meals), `rules.json` (cited timing rules, windows, keyword lists), `Wellness` service (items, goals, diet, routine, doctor questions, export, forget)
- `backend/lifeos/preferences.py` — explicit / inferred / temporary / constraint / historical preferences; inferences need ≥3 signals at ≥75% agreement, never overwrite explicit rows, and stay gone once dismissed
- `backend/lifeos/seed/ambawatta.py` — manually researched Ambawatta One data (36 stores, 95 sources); `REVISIONS` holds later research passes
- `backend/lifeos/cli.py` — doctor / live-check / research / projects / taste
- `frontend/` — no-build SPA served by the backend
- `docs/ARCHITECTURE.md` — decisions, API contract, limitations

## Research conventions (keep these)

- Evidence types: verified_fact, official_claim, customer_reported, third_party, ai_inference, unavailable. Brand marketing is `official_claim`, never independent evidence.
- A light/festive piece must never stand in for the bridal price. If nothing is labelled bridal, record the category range as a separate finding.
- LLM-extracted prices are accepted only if the number is printed on the fetched page.
- Scores are ranges; unknown criteria are neutral (3.0) for ranking, and review/source volume never adds points.
- Presence: Google Places API only (no Maps scraping); at ≤ radius_m, adjacent ≤ adjacent_radius_m from the profile centre.
- Ratings set by the user are never overwritten by research.
- Wellness is not medical advice: never suggest starting, stopping or changing a dose; clashes go on the doctor list, never silently resolved; a doctor's fixed time is never moved; every rule needs a source; health data stays in its own local tables and never in git (synthetic test data only).
- Saved-image taste is only ever *inferred*; values outside the profile vocabulary are dropped; secret boards need an explicit opt-in; `forget_taste` must remove everything learned.

## Status (13 Dec 2026)

Done: requirements extraction + confirmation, discovery ledger, evidence store, preference profile + calibration, explainable scoring/shortlist, decisions + history, Noida venue profile (tested with fixtures), live research pipeline (fetcher, official-site research, Places verification), CLI.

13 Dec: Knowledge & Memory started with taste memory from Pinterest (export importer, browser-pin import, Calibrate-tab panel, CLI). Tested on synthetic exports only; first real step is `taste inspect` on the user's export.

Not yet verified live: the live research pipeline was built without internet. First real step: run `live-check` and fix site-specific issues.

Open items in Sub-C:
- Shortlist: stores with no public price should go in a separate "ask for price" group instead of ranking well by default.
- Pending user decision: at ₹1–1.5L almost nothing in Ambawatta One qualifies. Re-rank at a stretch budget (e.g. ₹3L), or keep ₹1.5L and focus on lighter pieces / Aza racks?
- Taste: run on the real Pinterest export; image-similarity matching (embeddings) not built yet.
- Past decisions don't yet influence new projects.
- Real Noida venue research run.
- WedMeGood/WeddingWire reviews (no API), Reddit (needs official API).

Wellness (13 Dec): phase 1 built — medications/supplements, plain-language goals, nutritionist diet plan, timed routine with reasons, questions for my doctor. Next: load the user's real diet plan and items; phase 2 = blood report PDFs → health context, article library with cross-checked claims, advice checks on the diet (design: https://claude.ai/artifact/4hVYv8oHrQ5WnHeZTtP5FD).

Capability area in progress: Knowledge & Memory (taste memory done; next ideas: past decisions as memory, a LifeOS MCP server exposing the profile).
