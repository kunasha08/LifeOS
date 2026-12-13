# LifeOS — handoff for Claude Code

This file is the complete record of how LifeOS was built in a Claude chat (31 Oct – 4 Dec 2026), so the work can continue in **Claude Code** without losing anything. Read it top to bottom once; after that, `CLAUDE.md` is the short version Claude Code loads automatically.

---

## 1. Switch to Claude Code (one time)

1. **Get the code from GitHub.** In Terminal on your Mac:
   ```bash
   git clone https://github.com/kunasha08/LifeOS.git ~/Documents/LifeOS
   cd ~/Documents/LifeOS
   ```
2. **Install Claude Code** (skip if installed):
   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```
   Open a new Terminal window afterwards. Alternative: the Claude desktop app's **Code** tab, pointed at `~/Documents/LifeOS`.
3. **Start it in the project:**
   ```bash
   cd ~/Documents/LifeOS
   claude
   ```
4. **First message to send:**
   > Read HANDOFF.md and CLAUDE.md. Then run `cd backend && python3 -m unittest discover -s tests` and `python3 -m lifeos.cli live-check`, and fix whatever breaks on the real brand websites.

Claude Code runs on your Mac with normal internet access, so it can do the live tests that the chat environment couldn't.

**API keys (optional, for full live research).** Put them in your shell before running the app or CLI. Never commit them.
```bash
export GOOGLE_PLACES_API_KEY=...   # Google Cloud → enable "Places API (New)"; ≈$0.04 per lookup, ≈$2–3 per full Ambawatta run
export OPENAI_API_KEY=...          # or ANTHROPIC_API_KEY
export TAVILY_API_KEY=...          # or BRAVE_API_KEY
```

---

## 2. What LifeOS is

A **personal AI operating system**: one assistant that keeps a central, correctable picture of you (preferences, budgets, constraints, past decisions, deadlines), researches complex decisions with evidence, and eventually acts on your behalf with explicit approval. The full original brief is in [`docs/brief.md`](docs/brief.md).

**Principles from the brief**
1. Centralised personal intelligence.
2. Reusable capabilities: no separate agent per activity.
3. Domain-independent architecture: new domains through configuration.
4. Context-aware recommendations.
5. Evidence-based reasoning: every important claim traceable to a source.
6. Human control: consequential actions need explicit approval.
7. Progressive development: one useful capability first.
8. No artificial complexity (no microservices without a demonstrated need).

**Five capability areas**

| # | Area | Status |
|---|---|---|
| 1 | Research & Vendor Intelligence (Sub-C) | **Built** (MVP + live research engine) |
| 2 | Knowledge & Memory | **Started**: taste memory from Pinterest (13 Dec) |
| 3 | Planning & Coordination | Not started |
| 4 | Execution & Automation | Not started |
| 5 | Analysis & Decision Intelligence | Not started |

**First real use case:** shortlist 5–7 bridal designers at **Ambawatta One, Mehrauli, New Delhi** for a **vintage / old-world royal** bridal lehenga at **₹1–1.5 lakh**, with distinctive craftsmanship and historical influences, timeless rather than generic contemporary.

**Main acceptance test:** a second project, **wedding venues around Noida**, must run on the same engine with only a new configuration file.

---

## 3. Conversation history

Your messages are quoted close to verbatim; Claude's replies are summarised with what was built or decided.

### 31 Oct 2026 — Kick-off and build

**You:** attached the LifeOS brief (now `docs/brief.md`) and asked for the MVP of Sub-C, built in phases.

**Claude asked 4 setup questions. Your answers:**
- Code location: an existing GitHub repo.
- Database: SQLite now, Supabase later.
- AI provider: no preference, so pluggable with OpenAI + Tavily as the default.
- Research the real Ambawatta One stores and seed the first project: yes.

**Constraints that shaped the build:**
- The chat's build machine could not install packages (no access to the PyPI or npm package registries). So the MVP uses the **Python standard library only**: a stdlib HTTP server instead of FastAPI, SQLite with a Postgres-compatible schema, and a no-build JavaScript frontend instead of Next.js.
- **You:** "WHICH setting are you talking about?" (with a screenshot of Settings → Capabilities). **Claude:** that setting no longer mattered after the switch to zero dependencies.
- **You:** sent the repo `https://github.com/kunasha08/LifeOS` and "i have added github connection". Reading worked, but **pushes kept failing (HTTP 403)** because the Claude GitHub App wasn't installed on the repo. So the code was delivered as zip files instead.

**Built in this session:**
- Research profiles: `bridal_designer_research`, `wedding_venue_research`.
- Preference layer: stated vs inferred preferences, where inferences need 3+ consistent signals.
- Discovery ledger, evidence model, explainable range scoring, shortlist with a reason for every exclusion.
- Vendor questions, visit order, bibliography.
- Taste calibration (likes and side-by-side comparisons).
- Decisions and history.
- Responsive UI.
- 27 tests, including the Noida venue acceptance test.

**Ambawatta seed research (first pass):** 26 stores. Shortlist: Mrunalini Rao, Marwar Couture, Aza, Talking Threads, Payal Keyal, Tarun Tahiliani, Shanti Banaras.

### 1 Nov 2026 — Viewing the results

- **You:** "where can i see a full breakdown of all the designers?" **Claude:** pointed to the Directory, Compare and per-store evidence views in the app.
- **You:** "i am not being able to open it" (Safari: can't connect to 127.0.0.1:8000). The app only works while it's running in Terminal. **Claude** published a shareable page instead: **Ambawatta One Designers**, https://claude.ai/artifact/LUvx2BAfrBVF83atY5RPgg (private to you).

### 1 Nov 2026 — Missing designers

- **You:** "i dont see jigar mali, isa by dolly wahal, swish by dolcy and simran etc"
- **Claude** checked each one:
  - **Jigar Mali:** confirmed at Ambawatta One (by appointment).
  - **Supria Munjal:** also found and confirmed.
  - **Isa by Dolly Wahal:** its own site shows Mumbai only; sold in Delhi through Aza Defence Colony.
  - **Swish:** its own site shows Chhatarpur and Indore, not Ambawatta.
- Rule change: a single low-confidence price no longer excludes a store on budget.

### 1 Nov 2026 — "Are you sure?"

- **You:** "are you sure no designer stores have been missed? and are you sure about the price range? have you gone through all online reviews and public reddit chats? a lot of these brands have bridal lehenga collection starting from 4L onwards" … "not just these 3 i am asking about all 27"
- **Claude admitted** the list wasn't complete, several prices came from light or festive pieces rather than bridal ones, and Reddit hadn't been checked.
- **Claude then re-checked every store:**
  - Google Maps, through your Mac's browser, for presence and ratings.
  - Brand bridal pages for real prices.
  - WedMeGood and WeddingWire reviews.
  - Reddit was **blocked** in every tool, both the chat and your Mac's browser.
- **Results:**
  - **7 newly found stores:** Osaa by Adarsh, Liz Paul, Kamaali Couture, Aisha Rao, Dolly J, Ogaan, Nidhi Tholia. Sahil Kochhar was also found but is menswear only, so it's recorded as out of scope.
  - **Moved out of scope:** Reynu Taandon, Warehouse by Mudita, Mad Sam Tin Zin, Kalki.
  - **Talking Threads** is ~700 m away, so not inside the complex.
  - **Corrected prices:**
    - Payal Keyal ₹3.7–6.9L (earlier ₹1–2L was wrong).
    - Mrunalini Rao ₹4–4.4L (the ₹1.48L piece was a light jacket lehenga).
    - Rimple & Harpreet ₹4–10L.
    - Tarun Tahiliani ₹8–12.6L.
    - Falguni Shane Peacock ₹2.95–4.95L.
    - Ridhi Mehra ₹2–4L.
  - **Marwar Couture:** its only two WedMeGood reviews are 1-star (missed deliveries).
- **Key finding:** almost no store in the complex has a confirmed bridal lehenga within ₹1–1.5L.
- **Open question Claude asked you (still unanswered):** re-rank at a stretch budget (e.g. ₹3L), or keep ₹1.5L and focus on lighter pieces and Aza's racks?

### 22 Nov 2026 — Running it, status, next steps

- **You:** "how to run this app?" **Claude:** unzip, then `cd ~/Downloads/lifeos/backend && python3 -m lifeos.server`, keep Terminal open, open http://127.0.0.1:8000.
- **You:** "how much of the project is done?" **Claude:** about half. Of the 11 definition-of-done points, 4 were fully met and 7 partly met (see section 5). The main gap was that the research was done by hand, not by the app.
- **You:** "what was the agenda of lifeOS?" **Claude** summarised the vision (section 2).
- **You:** "we had 5 main capability areas … what is pending in research and vendor intelligence? were you able to successfully integrate web scraping libraries in it?"
  - **Claude:** no scraping libraries had been integrated. The app only took search-API snippets.
  - Claude recommended finishing four core items before moving on: page fetching, automatic vendor research, presence verification, and a live end-to-end test.
- **You:** "finish these core items". **Claude built the live research engine** (section 4). It was tested offline (47 tests), because the chat machine had no internet.
- **You:** "continue in claude code". **Claude** wrote `CLAUDE.md` and sent the project with its git history (a git bundle file).

### 4 Dec 2026 — Moving to Claude Code

- **You:** asked to link the project to GitHub and to get a markdown file with all instructions and conversations, to switch directly to Claude Code.
- **What happened:**
  - The chat workspace had been reset, and your Mac only had the first (31 Oct) version.
  - Claude rebuilt the latest version from that copy, replaying every later change in order.
  - All 47 tests passed, with the same 36 stores and 95 sources as before.
  - Claude wrote this file and pushed everything to GitHub (see section 8 if the push didn't go through).

### 13 Dec 2026 — Pinterest taste
- **You:** asked how to integrate Pinterest so LifeOS learns your taste; then whether MCP helps (no Pinterest connector exists, and any would still need Pinterest's API approval); said screenshots are too manual.
- **Decision:** use Pinterest's own data export (Settings → Privacy and data → Request your data), plus an optional browser pass. It belongs to **Knowledge & Memory**, built in the shared preference layer so every domain can use it.
- **Built:** `backend/lifeos/knowledge/` (export parser, board routing, vision/text tagging, learning thresholds, forget), a panel in the Calibrate taste tab, `taste` CLI commands, 13 new tests (60 total).

---

## 4. What's built

### Research engine (Sub-C)
- **Requirements:** natural language → structured requirements, using an AI model if a key is set, otherwise rules. You confirm or correct them before research runs.
- **Discovery:**
  - Web search, with the AI model extracting store names.
  - Google Places discovery around the profile's centre point.
  - Duplicate detection by normalised names.
  - A discovery ledger (verified / likely / unverified / out of scope) with coverage gaps.
- **Presence verification (Google Places API, never scraping Maps):**
  - Each store is classed as at the location (≤180 m), adjacent (≤400 m, e.g. Qutab Garden) or elsewhere.
  - Detects permanently closed stores.
  - Records Google rating, review count and themes from up to 5 reviews.
  - Converts ratings to a 1–5 score; review volume never adds points.
  - Never overwrites a rating you set yourself.
- **Official-site research:**
  - Finds each store's own website.
  - Reads its catalogue: Shopify `products.json`, then schema.org product data, then prices printed next to "bridal".
  - Optionally uses an AI model to read pages, but only accepts prices printed on the page.
  - **Light or festive pieces never become the bridal price.** Non-INR prices are skipped.
  - Extracts collection details (zardozi, raw silk, Mughal motifs and so on) into the attribute vocabulary.
- **Polite fetching:** follows robots.txt, at most 1 request per second per site, retries, 7-day cache, size limits, optional Playwright for JavaScript-only sites.
- **Scoring:** criteria and weights come from the profile. The bridal weights:

  | Criterion | Weight |
  |---|---|
  | Aesthetic alignment | 30% |
  | Craftsmanship | 20% |
  | Budget | 20% |
  | Collection diversity | 10% |
  | Customer experience | 10% |
  | Reputation | 10% |

  Scores are ranges: unknowns count as neutral 3.0 for ranking, and the low/high ends show the worst and best case. Each criterion shows its basis (evidence, inference or unknown) and cites findings.
- **Outputs:** directory and coverage, ranking, shortlist with reasons and exclusions, price positioning, vendor questions, visit order, bibliography.
- **Runs:** `discovery | verify | enrich | full`, in the background, retried per store, with a logged API-call cost estimate.

### Personal intelligence layer
- Preference kinds: explicit, inferred, temporary, constraint, historical. Each has a confidence and a provenance.
- Inferences need 3+ signals at ≥75% agreement. They never overwrite explicit preferences; conflicts are surfaced to you.
- Preferences are scoped (e.g. `fashion.bridal` vs `events.venue`), so bridal taste never leaks into venue research. Sensitive rows are excluded from research.
- Calibration: like, dislike, neutral or unsure on real collection items, plus side-by-side comparisons.
- **Taste from Pinterest:** import your data export; boards are routed to a domain by name (e.g. "Wedding lehenga" → bridal), pins are tagged by an AI vision model (or from pin text without a key), and styles that recur (≥3 pins and ≥20%) become proposed preferences you confirm or dismiss. Secret boards are skipped unless you opt in. "Forget" removes everything.

### Interface
Projects; a requirements form; shortlist, compare, directory, calibrate, report and runs tabs; a per-store evidence drawer with "Re-research this store"; preferences editor; history. Works on phones.

### Command line (`backend/`)
```bash
python3 -m lifeos.cli doctor        # keys + internet check
python3 -m lifeos.cli live-check    # read brand websites (no keys needed)
python3 -m lifeos.cli research [--kind full|discovery|verify|enrich] [--store NAME]
python3 -m lifeos.cli projects
python3 -m lifeos.cli taste inspect ~/Downloads/pinterest-export.zip   # see boards first
python3 -m lifeos.cli taste import  ~/Downloads/pinterest-export.zip   # learn (vision needs OPENAI_API_KEY or ANTHROPIC_API_KEY)
python3 -m lifeos.cli taste show
```

### Data
- Seeded Ambawatta research: **36 stores, 95 sources**, every claim linked to a source and labelled by evidence type.
- `REVISIONS` in `seed/ambawatta.py` holds the 1 Nov re-verification as a traceable later pass.

---

## 5. Status against the brief's definition of done

| # | Requirement | Status |
|---|---|---|
| 1 | Natural-language research request | Partly: rules work; the AI path is untested with real keys |
| 2 | Extract and confirm requirements | **Done** |
| 3 | Discover and record vendors | Built; **not yet run live** |
| 4 | Research each vendor from multiple sources | Built for official sites + Google; **not yet run live**; WedMeGood/WeddingWire still manual |
| 5 | Structured findings with traceable evidence | **Done** |
| 6 | Analyse reviews and offerings | Partly: Google review themes from 5 reviews per store; no Reddit |
| 7 | Use the preference profile to evaluate | **Done** |
| 8 | Explainable ranking and shortlist | Partly: stores with no public price rank too well |
| 9 | Correct preferences and give feedback | **Done** |
| 10 | Remember decisions for future research | Partly: saved, but not used in new projects |
| 11 | Second domain via configuration only | Done with test data; **no real Noida run yet** |

Other differences from the brief:
- The stack is stdlib Python, SQLite and a vanilla JS frontend, not FastAPI, Next.js and Supabase. The migration path is in `docs/ARCHITECTURE.md`.
- No vector search.
- No login (single user, but the schema is multi-user ready).
- No n8n.

---

## 6. Research findings: Ambawatta One

These come from the seed data (31 Oct – 1 Nov 2026). Prices are the lowest confirmed **bridal** price, mostly from each brand's own bridal collection; USD marketplace prices were converted at about ₹88/$.

| Store | At Ambawatta One? | Bridal price (lowest confirmed) | Google rating | Outcome at ₹1–1.5L |
|---|---|---|---|---|
| Aisha Rao | Verified | ₹3.86L (low) | 4.7 (12) | Too little evidence to rank (only 2 criteria known). |
| Amaris | Out of scope | not public | — | Outside research scope (Jewellery, not bridal apparel.). |
| Anita Dongre | Verified | not public | 4.8 (510) | Too little evidence to rank (only 2 criteria known). |
| Aza Fashions (Ambawatta) | Verified | ₹96,749–₹7.7L (low) | 4.8 (905) | Shortlist #1 |
| Carma (Ambawatta) | Verified | not public | 4.2 (5) | Too little evidence to rank (only 2 criteria known). |
| Dolly J | Likely (confirm) | ₹3.18L–₹5.25L (medium) | — | Price evidence puts it well above budget. Lowest known bridal price is about 2.1x the budg |
| Ensemble | Verified | not public | 4.8 (26) | Too little evidence to rank (only 0 criteria known). |
| Falguni Shane Peacock | Verified | ₹2.95L–₹4.95L (high) | 4.7 (230) | Price evidence puts it well above budget. Lowest known bridal price is about 2.0x the budg |
| Isa by Dolly Wahal | Not confirmed | not public | — | Current presence at the location is not verified; confirm before considering. |
| JADE by Monica & Karishma | Verified | ₹1.86L (low) | 4.4 (20) | Shortlist #5 |
| Jayanti Reddy | Verified | ₹2.76L–₹8.7L (medium) | — | Price evidence puts it well above budget. Lowest known bridal price is about 1.8x the budg |
| Jigar Mali | Verified | ₹2.68L–₹3.35L (medium) | — | Price evidence puts it well above budget. Lowest known bridal price is about 1.8x the budg |
| Kalki | Out of scope | not public | — | Outside research scope (Kalki's own pages list Delhi stores in South Ex 2 and Pitampura; n |
| Kamaali Couture | Likely (confirm) | not public | 4.5 (70) | Too little evidence to rank (only 2 criteria known). |
| Label Aparna Khatter | Out of scope | not public | — | Outside research scope (Indo-western, not bridal (₹5k–30k per 2021 listing).). |
| Liz Paul | Verified | not public | 4.7 (58) | Too little evidence to rank (only 2 criteria known). |
| Mad Sam Tin Zin | Out of scope | not public | — | Outside research scope (Current store is in Shahpur Jat; evening wear rather than bridal.) |
| Manish Malhotra | Verified | ₹5L–₹12L (medium) | 4.1 (205) | Price evidence puts it well above budget. Lowest known bridal price is about 3.3x the budg |
| Marwar Couture | Verified | not public | 4.3 (40) | Shortlist #2 |
| Mrunalini Rao | Verified | ₹4L–₹4.43L (medium) | 4.0 (21) | Price evidence puts it well above budget. Lowest known bridal price is about 2.7x the budg |
| Nidhi Tholia | Likely (confirm) | not public | — | Too little evidence to rank (only 0 criteria known). |
| Ogaan | Verified | not public | 4.4 (30) | Too little evidence to rank (only 1 criteria known). |
| Osaa by Adarsh | Verified | ₹2.5L–₹6L (medium) | 4.9 (215) | Price evidence puts it well above budget. Lowest known bridal price is about 1.7x the budg |
| Payal Keyal | Verified | ₹3.67L–₹6.88L (high) | — | Price evidence puts it well above budget. Lowest known bridal price is about 2.4x the budg |
| Pernia's Pop-Up Studio | Out of scope | not public | — | Outside research scope (Elsewhere in Mehrauli (one blog wrongly places it in Ambawatta One |
| Reynu Taandon & Nikhita | Out of scope | not public | — | Outside research scope (Google Maps places Mynah Designs (Reynu Taandon + Nikhita) in West |
| Ridhi Mehra | Verified | ₹1.99L–₹3.97L (high) | 5.0 (6) | Price evidence puts it well above budget. Lowest known bridal price is about 1.3x the budg |
| Rimple & Harpreet Narula | Verified | ₹4L–₹10L (medium) | 4.7 (160) | Price evidence puts it well above budget. Lowest known bridal price is about 2.7x the budg |
| Sahil Kochhar | Out of scope | not public | — | Outside research scope (Menswear flagship — useful for the groom, not for a bridal lehenga |
| Shanti Banaras | Verified | ₹2.1L–₹2.8L (low) | 5.0 (30) | Shortlist #3 |
| Shasha Gaba | Not confirmed | ₹4.49L (low) | — | Current presence at the location is not verified; confirm before considering. |
| Supria Munjal | Verified | not public | 5.0 (2) | Shortlist #4 |
| Swish by Dolcy and Simran | Not confirmed | ₹1.89L–₹3.13L (medium) | — | Current presence at the location is not verified; confirm before considering. |
| Talking Threads | Not confirmed | ₹1.5L–₹3.5L (high) | — | Current presence at the location is not verified; confirm before considering. |
| Tarun Tahiliani | Verified | ₹8.01L–₹12.64L (high) | — | Price evidence puts it well above budget. Lowest known bridal price is about 5.3x the budg |
| Warehouse by Mudita | Out of scope | not public | — | Outside research scope (No Ambawatta One store on Google Maps; its listing is a head offic |

**What the findings mean for you:**
- At ₹1–1.5L, the realistic options are:
  - Aza's racks (a few labels have bridal pieces near ₹1L).
  - Lighter, non-bridal pieces at stores like Jigar Mali (₹1.2–1.7L).
  - Talking Threads (₹1.5L+, just outside the complex).
- At a ₹3L stretch, these come into range: Ridhi Mehra, Shanti Banaras, Osaa by Adarsh, Jigar Mali, Falguni Shane Peacock.
- **Watch out:** Marwar Couture fits the royal aesthetic, but its two detailed reviews describe missed deliveries.

**Shareable page:** https://claude.ai/artifact/LUvx2BAfrBVF83atY5RPgg. It's private to you until you share it from its Share menu.

---

## 7. Next steps, in order

1. **Run the live check** (`live-check`, then `research` with a Google Places key) and fix site-specific issues. Nothing has run against real websites yet.
2. **Answer the budget question:** stretch to about ₹3L, or keep ₹1.5L and focus on lighter pieces / Aza racks.
3. **Fix the shortlist:** stores with no public price should go in an "ask for price" group, not rank well by default.
4. **Taste from Pinterest:** request your Pinterest data export, then run `taste inspect` and `taste import` on it (built 13 Dec; not yet run on a real export).
5. **Use past decisions in new projects.**
6. **Real Noida venue project.** This is the main acceptance test, with real data.
7. **Continue Knowledge & Memory:** past decisions as memory across projects; optionally a LifeOS MCP server so Claude can read your taste profile in any chat.
8. **Wellness:** phase 1 (routine and goals) is built. Load the nutritionist's plan and what you take (`wellness diet`, `wellness goal`), then phase 2: blood report PDFs, article library and advice checks.
9. **Later:** migrate to FastAPI + Next.js + Supabase when you want phone access or sharing.

Optional research gaps: WedMeGood and WeddingWire reviews (no official API), Reddit (needs its official API).

---

## 8. GitHub and environment notes

- **Repo:** https://github.com/kunasha08/LifeOS, default branch `main`. History is rebuilt as 5 commits in the original order.
- If the repo is empty when you clone it, Claude's push didn't go through. Ask Claude Code, or install the Claude GitHub App on the repo (https://github.com/apps/claude/installations/select_target) and ask the chat again.
- Old copies in `~/Downloads/lifeos` and `~/Downloads/lifeos 2` are the **31 Oct first version**. Use the GitHub clone instead.
- `lifeos.db` (the local database) isn't in git. A fresh one is created and seeded on first start.
- Never commit API keys. `.gitignore` already excludes `*.db` and `.env`.

---

## 9. Conventions to keep (for any future code)

- **Evidence types:** verified_fact, official_claim, customer_reported, third_party, ai_inference, unavailable. Brand marketing is never independent evidence.
- **Don't fabricate.** When something can't be verified, record an `unavailable` finding.
- **Prices:** light or festive pieces never stand in for bridal prices. AI-read prices must appear on the page.
- **Scores:** neutral 3.0 for unknowns in ranking; ranges shown; review/source volume never adds points.
- **Ratings and preferences:** research never overwrites a rating or preference you set yourself.
- **Domain logic lives in profiles**, not in `research/` or `service.py`.
- **Commits:** end messages with the session's attribution lines, if the tool adds them.
