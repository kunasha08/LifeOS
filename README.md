# LifeOS

A personal AI operating system. This MVP implements its first reusable capability, **Sub-C: Research & Vendor Intelligence**, and ships with a fully researched first project: **bridal designers at Ambawatta One, Mehrauli, New Delhi**.

The research engine is domain-independent. Bridal designers and Noida wedding venues are two JSON research profiles running on the same code.

## Run it

Requires Python 3.11+. No other dependencies.

```bash
cd backend
python3 -m lifeos.server            # → http://127.0.0.1:8000
```

The first start creates `lifeos.db` and loads the Ambawatta One research (26 stores, 62 sources).

### Optional: live research

Set any of these before starting to enable live discovery and LLM requirement extraction:

```bash
export OPENAI_API_KEY=...      # or ANTHROPIC_API_KEY=...
export TAVILY_API_KEY=...      # or BRAVE_API_KEY=...
```

Without keys everything still works on the recorded research; runs report "skipped".

### Tests

```bash
cd backend
python3 -m unittest discover -s tests -v
```

Includes the acceptance test: a **Noida wedding-venue project** created from natural language and ranked by the same engine with only a new profile.

## What's inside

* `backend/lifeos/profiles/` — research profiles (domain configuration)
* `backend/lifeos/research/` — requirements, discovery & ledger, scoring, outputs
* `backend/lifeos/preferences.py` — personal intelligence layer
* `backend/lifeos/seed/ambawatta.py` — the recorded Ambawatta One research, every claim sourced
* `frontend/` — responsive single-page interface
* `docs/ARCHITECTURE.md` — decisions, trade-offs, schema notes, API contract, limitations

## Add a research domain

Copy `backend/lifeos/profiles/wedding_venue_research.json`, change the id, domain, triggers, discovery queries, dimensions and criteria (weights must sum to 1), and restart — or `POST` it to `/api/profiles`. No engine code changes.
