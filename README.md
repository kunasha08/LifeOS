# LifeOS

A personal AI operating system. This MVP implements its first reusable capability, **Sub-C: Research & Vendor Intelligence**, and ships with a fully researched first project: **bridal designers at Ambawatta One, Mehrauli, New Delhi** (36 stores, 95 sources).

The research engine doesn't depend on any one domain. Bridal designers and Noida wedding venues are two JSON research profiles running on the same code.

> Switching to Claude Code? Read **HANDOFF.md** first. It has the full history of this project and how to continue.

## Run the app

Requires Python 3.11+. No other dependencies.

```bash
cd backend
python3 -m lifeos.server            # → open http://127.0.0.1:8000
```

Keep the Terminal window open while you use the app. Press Ctrl+C to stop.

## Live research

The app researches stores on its own in three stages:

| Stage | What it does | Needs |
|---|---|---|
| **Discover** | Finds stores at the location via Google Places and web search | `GOOGLE_PLACES_API_KEY` and/or `TAVILY_API_KEY` + an AI key |
| **Verify** | Checks each store is really at the location (distance from the complex's centre), whether it's closed, and its Google rating and recent-review themes | `GOOGLE_PLACES_API_KEY` |
| **Research** | Reads each brand's own website (Shopify catalogues, schema.org product data, or prices printed on bridal pages) for real bridal prices and collection details | nothing, but an AI key helps on unusual sites |

Set any keys you have before starting, in the same Terminal window:

```bash
export GOOGLE_PLACES_API_KEY=...   # Google Cloud → APIs & Services → enable "Places API (New)"
export OPENAI_API_KEY=...          # or ANTHROPIC_API_KEY=...
export TAVILY_API_KEY=...          # or BRAVE_API_KEY=...
```

### Command line

```bash
cd backend
python3 -m lifeos.cli doctor        # which keys are set, and can this computer reach the web?
python3 -m lifeos.cli live-check    # read brand websites now and print bridal prices (no keys needed)
python3 -m lifeos.cli research      # full run: discover → verify on Google → read brand sites
python3 -m lifeos.cli research --store "Ridhi Mehra"   # one store only
```

In the app, **Requirements & runs → Run full research** does the same, and each store's panel has **Re-research this store**.

### Learn your taste from Pinterest

1. On Pinterest: **Settings → Privacy and data → Request your data**. A download link arrives by email (up to 48 hours).
2. Then:

```bash
python3 -m lifeos.cli taste inspect ~/Downloads/<export>.zip     # which boards were found, where each goes
python3 -m lifeos.cli taste import  ~/Downloads/<export>.zip     # add --board "Shaadi=fashion.bridal" to map a board
python3 -m lifeos.cli taste show
```

With `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` set, an AI model reads each pin image; without one, tags come from pin titles and descriptions. Results appear in the app under **Calibrate taste**, where you confirm or dismiss each proposed preference. `taste forget` deletes it all.

### How it behaves on the web

- Honours robots.txt, makes at most one request per second per site, retries temporary errors and caches pages for 7 days.
- Uses Google's official Places API, never scraping Google Maps.
- Never treats a light or festive piece as the bridal price. If a site has no item labelled bridal, it records that range separately.
- When an AI model reads a page, only prices printed on that page are accepted.
- JavaScript-only sites can be rendered with a headless browser: `pip install playwright && playwright install chromium`, then `export LIFEOS_BROWSER=1`.
- Every run records API calls and an estimated cost.

## Tests

```bash
cd backend
python3 -m unittest discover -s tests -v
```

The tests include an offline end-to-end run (Places discovery → verification → brand-site research → ranking) and the acceptance test: a **Noida wedding-venue project** run by the same engine with only a new profile.

## What's inside

- `backend/lifeos/profiles/` — research profiles (domain configuration, including location centre, Places queries and enrichment rules)
- `backend/lifeos/research/` — requirements, discovery, presence verification, website research, scoring, outputs
- `backend/lifeos/web/` — polite fetcher and extractors (HTML, schema.org, Shopify, price text, vocabulary tags)
- `backend/lifeos/preferences.py` — personal intelligence layer
- `backend/lifeos/seed/ambawatta.py` — the recorded Ambawatta One research, every claim sourced
- `backend/scripts/export_breakdown.py` — exports the full designer breakdown as JSON
- `frontend/` — responsive single-page interface
- `docs/ARCHITECTURE.md` — decisions, trade-offs, schema notes, API contract, limitations
- `docs/brief.md` — the original LifeOS brief
- `HANDOFF.md` — full project history and how to continue in Claude Code

## Add a research domain

Copy `backend/lifeos/profiles/wedding_venue_research.json`. Change the id, domain, triggers, location centre, discovery queries, dimensions, criteria (weights must sum to 1) and enrichment rules. Then restart, or `POST` it to `/api/profiles`. No engine code changes.
