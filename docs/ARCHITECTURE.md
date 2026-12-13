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

## 5b. Wellness (first piece: routine and goals)

`backend/lifeos/wellness/` — medications, supplements, plain-language goals, the nutritionist's weekly diet plan and a timed daily routine. **Not medical advice**: LifeOS arranges what the user and their doctors said on a clock using cited general guidance, and lists every clash for the doctor.

* **Privacy:** health data has its own tables (`wellness_settings`, `wellness_items`, `wellness_goals`, `diet_plans`), never `user_preferences`, so research can't read it. Real data lives only in the local database; `backend/data/` (for report PDFs later) is gitignored. Tests use synthetic data. Nothing in the package calls an AI model or the network. `POST /api/wellness/forget` (or `cli wellness forget`) deletes all of it.
* **Goals:** `parse.parse_goal` turns "start taking Ferric Glow every morning" into a draft (action start/stop/change, name, dose, time windows, days, start/end dates, ingredient tags). Every assumption is listed. The user confirms or edits before anything is saved. Ingredient tags guessed from the name are marked `name_match` and appear on the doctor list as "check the label".
* **Diet plan:** text with day headings (`Daily`, `Monday`, `Mon-Wed`) and one timed line per meal (`8:30 Breakfast: poha, chai`), or JSON. Daily lines apply to every day unless a day has its own meal at that time or its own breakfast/lunch/dinner. Foods get tags (dairy, tea_coffee, vitamin_c_rich, cruciferous, fat, …) by whole-word keywords. Lines without a time are kept as `unparsed` and shown.
* **Rules are config:** `wellness/rules.json` holds time windows, ingredient and food keyword lists, and rules. Each rule has a type (`separate`, `empty_stomach`, `with_food`, `prefer_near`), its text, an evidence type and a source URL (loading fails without one). Where a source gives no number (iron vs calcium/dairy), the gap is labelled as LifeOS's working assumption.
* **Routine builder** (`schedule.DayPlanner`): order of authority is fixed time (doctor/user) → requested window → rules. Doses are placed fixed first, then narrowest window, then most constrained. Within the window, the first 15-minute slot that breaks no rule wins, with a bonus for a nearby vitamin C source for iron. If no slot works, the dose stays at the closest fit in its window and the clash becomes a conflict with the time of day when every rule would hold. It is never silently moved. Each dose carries its reasons with sources.
* **Late nights:** a sleep time earlier than the wake time (e.g. 08:00 → 01:00) means the day runs past midnight; times between midnight and bedtime sort at the end of the day.
* **Bulk setup:** `cli wellness load SETUP.json` (or `Wellness.load`) takes `{settings, items, diet}`; items are matched by name and updated, others added. Keep the file in `backend/data/` (gitignored).
* **Questions for my doctor:** routine clashes (with days), interaction pairs from rules marked `doctor_check`, items with unknown contents, and name-based guesses.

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
| GET | `/api/wellness` | Settings, items, goal drafts, diet plan, windows, ingredient tags, disclaimer |
| POST | `/api/wellness/settings` | `{wake, sleep}` |
| POST | `/api/wellness/items` · PATCH `/api/wellness/items/{id}` | Add / edit or stop an item (`windows`, `days`, `tags`, `fixed_time`, `active`, …) |
| POST | `/api/wellness/goals` | `{text}` → draft with assumptions |
| POST | `/api/wellness/goals/{id}/confirm` · `/dismiss` | `{edits?}` → saves the item / discards |
| POST | `/api/wellness/diet` | `{text, label?, source?}` load the weekly plan |
| GET | `/api/wellness/day?day=today\|tomorrow\|mon\|YYYY-MM-DD` · `/api/wellness/week` | Timed routine with reasons and conflicts |
| GET | `/api/wellness/questions` | Questions for my doctor |
| GET | `/api/wellness/export` | Everything Wellness knows, for analysis |
| POST | `/api/wellness/forget` | `{confirm: "forget"}` delete all wellness data |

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
* Wellness timing rules cover iron, calcium, thyroid hormone and vitamin D only so far, and ingredient detection is by name keywords. Blood reports, the article library and advice checks (phase 2) are not built yet.
* Single-user deployment; schema and service are multi-user ready (`user_id` everywhere) but there is no auth.
