# LifeOS architecture (MVP: Sub-C Research & Vendor Intelligence)

## 1. Decisions and trade-offs

| Decision | Chosen for MVP | Why | Path to the suggested stack |
|---|---|---|---|
| Backend | Python **standard library** HTTP server + `LifeOS` service class | Zero install, runs anywhere Python 3.11+ exists; the build environment could not reach PyPI/npm. All logic lives in the service, not the HTTP layer. | Mount the same `LifeOS` service in FastAPI with identical routes (`server.py` route table is the contract). |
| Frontend | Dependency-free SPA (`frontend/`), served by the backend | No build step; responsive; one origin, no CORS. | Port views to Next.js/TypeScript; the JSON API does not change. |
| Database | SQLite, schema written in the SQLite/Postgres common subset | Single user, single file, no account. | Run `schema.sql` on Supabase (TEXT JSON → JSONB, TEXT timestamps → TIMESTAMPTZ); reimplement `store.py` only. |
| AI / search | Pluggable adapters (OpenAI, Anthropic; Tavily, Brave), stdlib HTTP, retries, usage metering | Avoid lock-in; works with no keys on recorded research. | Add adapters; no engine changes. |
| Orchestration | In-process background threads with retry | Enough for one user; nothing to operate. | Swap `start_run` for a queue (or n8n webhook) when runs get long. |
| Vector search | Not used | No demonstrated need yet; structured attributes cover matching. | Add pgvector on Supabase when free-text retrieval over findings is needed. |
| Agents | One engine, many profiles | Brief principle #2. | — |

## 2. Layers

```
Interface      frontend/ (SPA)  ──HTTP JSON──►  lifeos/server.py (route table = API contract)
                                                     │
Capability     lifeos/service.py  ── LifeOS: projects, runs, scoring, shortlist, calibration, decisions
                 ├─ research/requirements.py   Step 1  NL → requirements (LLM or rules), user confirms
                 ├─ research/discovery.py      Steps 2–4  search → sources → entities, dedupe, ledger
                 ├─ research/presence.py       Places discovery, distance-based verification, review themes
                 ├─ research/enrich.py         official-site research: prices, collection items, attribute tags
                 ├─ research/scoring.py        Step 6  range_fit | attribute_match | assessed
                 └─ research/outputs.py        Step 7  shortlist, exclusions, questions, visit order, bibliography
Personal intel lifeos/preferences.py  explicit/inferred/temporary/constraint/historical, scoped, sensitive flag
Domain config  lifeos/profiles/*.json  validated; also storable via POST /api/profiles
Data           lifeos/store.py + schema.sql (SQLite now, Postgres-ready)
Providers      lifeos/providers/  LLM, search and Google Places adapters with usage/cost metering
Web            lifeos/web/  polite fetcher (robots.txt, rate limit, retries, cache, optional headless) + extractors
CLI            lifeos/cli.py  doctor · live-check · research · projects
```

Nothing under `research/` or `service.py` mentions bridal, lehengas or Ambawatta. Domain knowledge lives only in profiles (`bridal_designer_research.json`, `wedding_venue_research.json`) and seed data (`seed/ambawatta.py`).

## 3. Research profile (domain configuration)

A profile declares: `domain`, `objective`, `entity_type`, `triggers` (for routing NL requests), `geographic_scope`, `discovery` (query templates, included/excluded kinds, verification rule, staleness window), `dimensions` (what to research), `user_preference_keys`, `attribute_vocabulary`, `evaluation.criteria` (id, weight, method), `completeness` (min sources, required dimensions, min known criteria to shortlist) and `output` (shortlist size, vendor question templates).

Validation enforces weights summing to 1.0, known scoring methods and method-specific fields.

## 4. Scoring rules

* **range_fit** — entity numeric range vs preference range. `within` (budget: under is fine, over is penalised by ratio) or `covers` (capacity must reach the requirement).
* **attribute_match** — entity vocabulary tags vs liked/disliked values. Explicit likes weigh 1.0 × confidence; inferred likes weigh confidence × 0.6. A clash costs more than a hit earns. `*` means "any value except none".
* **assessed** — a rating with basis (`evidence` | `inference` | `unknown`), rationale and cited finding ids, written by research, an LLM or the user.

Totals are a **range**: low = unknowns at 1, high = unknowns at 5. Ranking uses the centre (unknowns at neutral 3.0) so sparse evidence is neither rewarded nor punished. Review counts and source counts never enter any rating (**volume neutrality**, covered by a test). Scores are shown to one decimal with a band.

Shortlist eligibility: in scope; presence `verified`, `likely` or `conflicting` (the latter two carry caveats); budget rating > 2; at least `min_known_criteria_for_shortlist` criteria known. Every non-shortlisted entity gets a stated reason. User decisions (`saved`, `rejected`) are stored separately and never overwritten by re-scoring.

## 5. Preference intelligence

* Kinds: explicit, inferred, temporary, constraint, historical. Each row has confidence and provenance.
* Calibration votes and pairwise comparisons become `preference_signals` on item attributes.
* An inference is proposed only after **3 signals with ≥75% agreement**; it is stored as its own row and never modifies explicit rows. Signals that contradict an explicit preference are returned as a **conflict** for the user to resolve.
* Users confirm (promote to explicit), dismiss or edit any preference. Retired inferences keep their provenance trail.
* Scope isolation: bridal preferences live under `fashion.bridal`; venue research reads `events.venue` + `global` only. Rows flagged `sensitive` are never returned to research.
* A dismissed inference is remembered and not proposed again from later signals.

## 5a. Taste memory (Knowledge & Memory, first piece)

`backend/lifeos/knowledge/` — learns taste from the user's own saved images, for every domain at once.

* **Input:** the Pinterest data export (Settings → Privacy and data → Request your data; a .zip by email within ~48h) or a JSON list of pins captured in a browser pass. Pinterest does not document the export layout, so `pinterest.py` finds pin-like records in JSON, CSV, HTML and text files rather than relying on fixed names. Run `taste inspect` on a real export first. The official API (v5, `boards:read`/`pins:read`) can replace this later; app approval was slow in 2026 and some personal accounts get `PINNER_DATA_ACCESS_DENIED`.
* **Routing:** a board goes to the profile whose `triggers` + `taste.board_terms` appear in its name (`taste.ignore_triggers` drops words too generic for boards, e.g. "designer"). Unmatched boards are not stored. The user can map a board (`NAME=domain`, `=auto` to decide pin by pin, `=skip`). Secret boards are skipped unless opted in.
* **Tagging:** with a vision model (`LLM.vision_json`, OpenAI or Anthropic, image passed by URL, nothing downloaded) → basis `ai_inference`; otherwise from pin title/description → `text_match`. Only values in the profile vocabulary are kept; the model can mark a pin irrelevant. Already-tagged pins are not re-sent (no repeat cost); `--limit` caps a run.
* **Learning:** a value becomes signals only if it appears in ≥`min_pins` pins and ≥`min_share` of tagged pins for that domain; at most 5 signals per value, so a big board can't outvote deliberate calibration votes. Signals have source `pinterest` and point at the pin. `recompute_inferred` then proposes **inferred** preferences (weighted below stated ones in scoring), surfaces conflicts with stated preferences, and the user confirms or dismisses them.
* **Forget:** `forget_taste(scope?)` deletes the pins and everything learned from them.
* Tables: `taste_sources` (each import + stats), `taste_items` (pin metadata, scope, tags, basis, status).

## 6. Evidence model

Every finding: entity, project, category (profile dimension), content (paraphrased), source, `evidence_type` (verified_fact | official_claim | customer_reported | third_party | ai_inference | unavailable), confidence, verification status. Promotional brand text is recorded as `official_claim`, never as independent evidence. Missing information is recorded as `unavailable` findings so gaps are visible.

## 7. API contract

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Configured providers |
| GET/POST | `/api/profiles` | List / add a research profile |
| GET/POST | `/api/projects` | List / create from natural language (returns draft + extracted requirements) |
| GET | `/api/projects/{id}` | Project, ledger (coverage), runs |
| POST | `/api/projects/{id}/confirm` | Confirm/correct requirements → active, rescored |
| GET | `/api/projects/{id}/ranking` | Ranking, shortlist, exclusions with reasons |
| POST | `/api/projects/{id}/shortlist` | `{entity_id, status: saved|rejected|recommended, reason}` |
| GET | `/api/projects/{id}/report` | Directory, price positioning, questions, visit order, bibliography |
| POST | `/api/projects/{id}/runs` | Start a background run: `{kind: discovery|verify|enrich|full, entity_ids?}` |
| GET | `/api/runs/{id}` | Run status, log, usage/cost |
| GET/POST | `/api/projects/{id}/calibration` | Items / vote `{item_id, vote}` or compare `{winner_id, loser_id}` |
| GET | `/api/entities/{id}` | Profile, findings with sources, reviews, items, score breakdown, decisions |
| POST | `/api/entities/{id}/assessments` | User/LLM rating for an assessed criterion |
| GET/POST | `/api/preferences` | List (`?scope=`) with effective view / add |
| PATCH | `/api/preferences/{id}` | Edit or deactivate |
| POST | `/api/preferences/{id}/confirm` | Promote an inference |
| POST | `/api/decisions` | visited / contacted / purchased / budget_revised … |
| GET | `/api/history` | Decisions and runs across projects |
| GET | `/api/taste?scope=` | What saved pins say per domain, with example pins and proposed preferences |
| POST | `/api/taste/inspect` | `{path \| items, board_map?}` dry run: boards found and where each would go |
| POST | `/api/taste/import` | `{path \| items, board_map?, include_secret?, use_vision?, limit?, retag?}` |
| POST | `/api/taste/forget` | `{scope?}` delete imported pins and what was learned |

## 8. Known limitations

* **Coverage is not complete.** No current official tenant directory for Ambawatta One was found publicly. 36 entities are recorded after a full re-verification on Google Maps, brand store pages and press (1 Nov 2026). The ledger shows each case.
* Several price points come from marketplace listings in USD, converted at an assumed ₹88/USD.
* Style tags are research inferences until the user calibrates; they are labelled as such.
* Collection images are linked, not embedded, because reuse isn't licensed.
* Live research was built in an environment without internet access. Every stage is covered by offline tests on recorded-style pages and fake Places results, but the first real run happens on your computer (`python3 -m lifeos.cli live-check`, then `research` with keys). Expect some site-specific fixes after that first run.
* Reviews: Google Places returns the rating, count and up to 5 'most relevant' reviews per store, so review themes come from a small sample. WedMeGood and WeddingWire reviews are not fetched automatically (no official API). Reddit needs its official API and is not integrated.
* Sites that only render with JavaScript need the optional headless browser.
* The UI uses browser `prompt()` for short inputs (reasons, ratings) — functional, not final.
* Taste import was tested on synthetic exports only. The real Pinterest export format is undocumented; run `taste inspect` on the first real one and adjust `knowledge/pinterest.py` if pins are missed. Image similarity (embeddings) is not built yet; matching is by vocabulary tags.
* Single-user deployment; schema and service are multi-user ready (`user_id` everywhere) but there is no auth.
