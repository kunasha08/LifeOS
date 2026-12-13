-- LifeOS schema. Written in the common subset of SQLite and PostgreSQL:
-- TEXT ids (uuid-shaped), JSON stored as TEXT (becomes JSONB on Postgres),
-- ISO-8601 timestamps as TEXT (becomes TIMESTAMPTZ). Every table carries
-- created_at; mutable tables carry updated_at. user_id is on every
-- user-owned row so the store is multi-user ready.

CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- Personal Intelligence Layer --------------------------------------------
-- kind: explicit | inferred | temporary | constraint | historical
-- scope: 'global' or a domain/profile id (e.g. 'fashion.bridal') so a
-- bridal preference never leaks into venue research unless global.
CREATE TABLE IF NOT EXISTS user_preferences (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  scope TEXT NOT NULL,
  key TEXT NOT NULL,
  value TEXT NOT NULL,              -- JSON
  kind TEXT NOT NULL,
  confidence REAL NOT NULL,         -- 0..1
  provenance TEXT NOT NULL,         -- free text: who/what set it
  sensitive INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pref_user_scope ON user_preferences(user_id, scope, key);

-- Raw signals (calibration votes, feedback). Inferred preferences are
-- derived from these; they never overwrite explicit rows.
CREATE TABLE IF NOT EXISTS preference_signals (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  scope TEXT NOT NULL,
  attribute TEXT NOT NULL,          -- e.g. embroidery_style
  value TEXT NOT NULL,              -- e.g. zardozi
  polarity INTEGER NOT NULL,        -- +1 like, -1 dislike, 0 neutral/unsure
  source TEXT NOT NULL,             -- calibration | decision | comparison
  ref_id TEXT,                      -- collection item / entity
  reason TEXT,
  created_at TEXT NOT NULL
);

-- Domain Configuration Layer ---------------------------------------------
CREATE TABLE IF NOT EXISTS research_profiles (
  id TEXT PRIMARY KEY,
  version INTEGER NOT NULL,
  domain TEXT NOT NULL,
  config TEXT NOT NULL,             -- JSON, full profile
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- Research ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS research_projects (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  profile_id TEXT NOT NULL REFERENCES research_profiles(id),
  name TEXT NOT NULL,
  request_text TEXT,
  requirements TEXT NOT NULL,       -- JSON (extracted, user-editable)
  requirements_confirmed INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL,             -- draft | active | archived
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS research_runs (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES research_projects(id),
  kind TEXT NOT NULL,               -- seed | discovery | enrich
  status TEXT NOT NULL,             -- queued | running | done | failed | skipped
  log TEXT NOT NULL DEFAULT '[]',   -- JSON list of steps
  usage TEXT NOT NULL DEFAULT '{}', -- JSON: calls, tokens, est_cost_usd per provider
  error TEXT,
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS entities (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES research_projects(id),
  name TEXT NOT NULL,
  normalized_name TEXT NOT NULL,
  kind TEXT NOT NULL,               -- designer_label | multi_designer_store | venue ...
  discovery_status TEXT NOT NULL,   -- verified | unverified | conflicting | out_of_scope | duplicate
  duplicate_of TEXT,
  in_scope INTEGER NOT NULL DEFAULT 1,
  official_url TEXT,
  attributes TEXT NOT NULL DEFAULT '{}',   -- JSON: vocabulary tags + numeric fields
  summary TEXT,
  notes TEXT,
  first_seen_source_id TEXT,
  discovered_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_entity_name ON entities(project_id, normalized_name);

CREATE TABLE IF NOT EXISTS entity_locations (
  id TEXT PRIMARY KEY,
  entity_id TEXT NOT NULL REFERENCES entities(id),
  address TEXT NOT NULL,
  place TEXT,
  relation TEXT NOT NULL,           -- at | adjacent | elsewhere
  source_id TEXT,
  created_at TEXT NOT NULL
);

-- source_type: official | press | review_platform | marketplace | blog | directory | press_release
CREATE TABLE IF NOT EXISTS sources (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES research_projects(id),
  url TEXT NOT NULL,
  title TEXT NOT NULL,
  source_type TEXT NOT NULL,
  publisher TEXT,
  published_at TEXT,
  accessed_at TEXT NOT NULL,
  reliability TEXT NOT NULL,        -- high | medium | low
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_source_url ON sources(project_id, url);

-- evidence_type: verified_fact | official_claim | customer_reported |
--                third_party | ai_inference | unavailable
CREATE TABLE IF NOT EXISTS research_findings (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES research_projects(id),
  entity_id TEXT NOT NULL REFERENCES entities(id),
  category TEXT NOT NULL,           -- profile dimension id
  field TEXT,
  content TEXT NOT NULL,
  value TEXT,                       -- JSON structured value when applicable
  source_id TEXT REFERENCES sources(id),
  evidence_type TEXT NOT NULL,
  confidence TEXT NOT NULL,         -- high | medium | low
  verification_status TEXT NOT NULL,-- verified | unverified | contradicted
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_find_entity ON research_findings(entity_id);

CREATE TABLE IF NOT EXISTS reviews (
  id TEXT PRIMARY KEY,
  entity_id TEXT NOT NULL REFERENCES entities(id),
  source_id TEXT REFERENCES sources(id),
  platform TEXT NOT NULL,
  rating REAL,
  rating_count INTEGER,
  summary TEXT NOT NULL,
  themes TEXT NOT NULL DEFAULT '[]',  -- JSON [{theme, polarity, mentions}]
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_items (
  id TEXT PRIMARY KEY,
  entity_id TEXT NOT NULL REFERENCES entities(id),
  title TEXT NOT NULL,
  description TEXT,
  attributes TEXT NOT NULL DEFAULT '{}',  -- JSON tags (vocabulary)
  price_inr INTEGER,
  price_note TEXT,
  source_id TEXT REFERENCES sources(id),
  image_url TEXT,                    -- only when usage is permitted
  image_permitted INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

-- Assessed ratings for 'assessed' criteria (by research, LLM or user).
CREATE TABLE IF NOT EXISTS evaluation_criteria (
  id TEXT PRIMARY KEY,
  entity_id TEXT NOT NULL REFERENCES entities(id),
  criterion_id TEXT NOT NULL,
  rating REAL,                       -- on profile scale; NULL = unknown
  basis TEXT NOT NULL,               -- evidence | inference | unknown
  rationale TEXT NOT NULL,
  finding_ids TEXT NOT NULL DEFAULT '[]',
  assessed_by TEXT NOT NULL,         -- research | llm | user
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_eval ON evaluation_criteria(entity_id, criterion_id);

CREATE TABLE IF NOT EXISTS entity_scores (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES research_projects(id),
  entity_id TEXT NOT NULL REFERENCES entities(id),
  breakdown TEXT NOT NULL,           -- JSON
  score_low REAL,
  score_high REAL,
  score_mid REAL,
  band TEXT NOT NULL,
  computed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS shortlists (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL REFERENCES research_projects(id),
  entity_id TEXT NOT NULL REFERENCES entities(id),
  status TEXT NOT NULL,              -- recommended | saved | rejected
  origin TEXT NOT NULL,              -- system | user
  reason TEXT,
  position INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_shortlist ON shortlists(project_id, entity_id);

-- decision: shortlisted | rejected | visited | contacted | purchased |
--           preference_changed | budget_revised
CREATE TABLE IF NOT EXISTS user_decisions (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  project_id TEXT REFERENCES research_projects(id),
  entity_id TEXT REFERENCES entities(id),
  decision TEXT NOT NULL,
  note TEXT,
  payload TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS feedback_events (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  project_id TEXT,
  target_type TEXT NOT NULL,         -- score | finding | entity | preference
  target_id TEXT,
  feedback TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  project_id TEXT,
  title TEXT NOT NULL,
  status TEXT NOT NULL,              -- open | done
  due_at TEXT,
  requires_approval INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- Web fetch cache (polite crawling: avoid re-downloading within the TTL).
CREATE TABLE IF NOT EXISTS http_cache (
  url TEXT PRIMARY KEY,
  status INTEGER NOT NULL,
  content_type TEXT,
  body TEXT,
  final_url TEXT,
  fetched_at TEXT NOT NULL
);

-- Knowledge & Memory: taste sources ---------------------------------------
-- Imports of the user's own inspiration (Pinterest export, browser pass,
-- uploaded images). Items are tagged against a profile's vocabulary and
-- turned into preference signals; they never become explicit preferences.
CREATE TABLE IF NOT EXISTS taste_sources (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  kind TEXT NOT NULL,               -- pinterest_export | pinterest_browser | images
  label TEXT,
  payload TEXT NOT NULL DEFAULT '{}', -- JSON import stats
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS taste_items (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  source_id TEXT REFERENCES taste_sources(id),
  external_id TEXT NOT NULL,        -- pin id, or a hash of the image URL
  board TEXT,
  section TEXT,
  title TEXT,
  description TEXT,
  link TEXT,
  image_url TEXT,
  scope TEXT,                       -- profile domain, e.g. fashion.bridal; NULL = not used
  attributes TEXT NOT NULL DEFAULT '{}', -- JSON tags (vocabulary only)
  tag_basis TEXT,                   -- ai_inference | text_match | none
  status TEXT NOT NULL DEFAULT 'new', -- new | tagged | irrelevant | error
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (user_id, external_id)
);
CREATE INDEX IF NOT EXISTS ix_taste_scope ON taste_items(user_id, scope);

-- Wellness (health data: sensitive, local only) ------------------------------
-- Separate from user_preferences so research can never read it. Real rows
-- live only in the local database; tests use synthetic data.
CREATE TABLE IF NOT EXISTS wellness_settings (
  id TEXT PRIMARY KEY,              -- = user_id
  user_id TEXT NOT NULL REFERENCES users(id),
  config TEXT NOT NULL DEFAULT '{}', -- JSON: wake, sleep
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wellness_items (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  name TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'supplement', -- medication | supplement
  dose TEXT,
  attributes TEXT NOT NULL DEFAULT '{}',   -- JSON: windows, days, tags, tags_basis, fixed_time, instructions
  instruction_source TEXT NOT NULL DEFAULT 'user', -- doctor | label | nutritionist | user
  prescribed_by TEXT,
  start_date TEXT,
  end_date TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  provenance TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_wellness_items_user ON wellness_items(user_id, active);
CREATE TABLE IF NOT EXISTS wellness_goals (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  text TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}', -- JSON draft parsed from the text
  status TEXT NOT NULL DEFAULT 'draft', -- draft | applied | dismissed
  item_id TEXT REFERENCES wellness_items(id),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS diet_plans (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id),
  label TEXT,
  source TEXT NOT NULL DEFAULT 'nutritionist', -- nutritionist | user
  payload TEXT NOT NULL DEFAULT '{}', -- JSON {days: {mon: [meal]}, unparsed, notes}
  raw_text TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
