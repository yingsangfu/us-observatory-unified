-- 美国社会全景观察 (U.S. Observatory Unified) — SQLite + FTS5 Schema
-- Single unified database merging 8 structural pillars + offline full-text dossiers + live RSS + U.S. social communities.
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pillars (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    short_name TEXT NOT NULL,
    order_index INTEGER NOT NULL,
    summary TEXT NOT NULL,
    accent_color TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS articles (
    id TEXT PRIMARY KEY,
    pillar_id TEXT NOT NULL,
    canonical_url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    subtitle TEXT DEFAULT '',
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    published_at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('dossier', 'live_rss', 'data_brief', 'wave_import')),
    trend_stage TEXT NOT NULL DEFAULT '追踪中',
    read_minutes INTEGER DEFAULT 4,
    word_count INTEGER DEFAULT 0,
    summary TEXT NOT NULL,
    key_takeaway TEXT DEFAULT '',
    full_text TEXT NOT NULL,
    tags_json TEXT DEFAULT '[]',
    metrics_json TEXT DEFAULT '[]',
    cover_style TEXT DEFAULT 'finance',
    origin_pkg TEXT DEFAULT 'panorama',
    fetched_at TEXT NOT NULL,
    guide_zh TEXT DEFAULT '',
    content_form TEXT DEFAULT '',
    FOREIGN KEY (pillar_id) REFERENCES pillars(id)
);

CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
    id UNINDEXED,
    pillar_id UNINDEXED,
    title,
    summary,
    key_takeaway,
    full_text,
    source_name,
    tags_json,
    tokenize = 'unicode61'
);

CREATE TABLE IF NOT EXISTS market_indicators (
    id TEXT PRIMARY KEY,
    pillar_id TEXT NOT NULL,
    category TEXT NOT NULL,
    label TEXT NOT NULL,
    value_text TEXT NOT NULL,
    value_num REAL,
    unit TEXT DEFAULT '',
    delta_text TEXT DEFAULT '',
    as_of TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'verified',
    sparkline_json TEXT DEFAULT '[]',
    FOREIGN KEY (pillar_id) REFERENCES pillars(id)
);

CREATE TABLE IF NOT EXISTS states (
    code TEXT PRIMARY KEY,
    name_zh TEXT NOT NULL,
    name_en TEXT NOT NULL,
    region TEXT NOT NULL,
    population_m REAL,
    pop_trend_note TEXT NOT NULL,
    gdp_tier TEXT NOT NULL,
    energy_mix TEXT NOT NULL,
    key_industries TEXT NOT NULL,
    ports_corridors TEXT NOT NULL,
    tax_posture TEXT NOT NULL,
    dc_role TEXT NOT NULL,
    dc_risk_score INTEGER DEFAULT 50,
    source_url TEXT NOT NULL,
    as_of TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS defense_primes (
    ticker TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    name_zh TEXT NOT NULL,
    backlog_b REAL,
    backlog_label TEXT NOT NULL,
    revenue_note TEXT NOT NULL,
    book_to_bill TEXT DEFAULT 'N/A',
    core_programs TEXT NOT NULL,
    modernization_focus TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    as_of TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS combatant_commands (
    code TEXT PRIMARY KEY,
    name_zh TEXT NOT NULL,
    hq_location TEXT NOT NULL,
    aor_summary TEXT NOT NULL,
    posture_focus TEXT NOT NULL,
    map_x INTEGER NOT NULL,
    map_y INTEGER NOT NULL,
    source_url TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timelines (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    pillar_id TEXT,
    status TEXT DEFAULT '追踪中',
    odds_label TEXT DEFAULT '',
    summary TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS timeline_nodes (
    id TEXT PRIMARY KEY,
    timeline_id TEXT NOT NULL,
    event_date TEXT NOT NULL,
    title TEXT NOT NULL,
    delta TEXT DEFAULT '',
    detail TEXT NOT NULL,
    pillar_id TEXT,
    source_name TEXT DEFAULT '',
    source_url TEXT NOT NULL,
    FOREIGN KEY (timeline_id) REFERENCES timelines(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS communities (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    platform TEXT NOT NULL,
    pillar_id TEXT NOT NULL,
    node_kind TEXT NOT NULL DEFAULT 'social' CHECK (node_kind IN ('social', 'source')),
    url TEXT NOT NULL UNIQUE,
    signal_note TEXT NOT NULL,
    tone_guide TEXT DEFAULT '',
    best_for TEXT DEFAULT '',
    activity_level TEXT DEFAULT '活跃',
    cadence TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS ingest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    source_type TEXT NOT NULL,
    pillar_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ok', 'degraded', 'failed', 'skipped')),
    items_fetched INTEGER DEFAULT 0,
    http_status INTEGER,
    latency_ms INTEGER DEFAULT 0,
    error_message TEXT DEFAULT '',
    ran_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS weekly_observations (
    id TEXT PRIMARY KEY,
    week_start TEXT NOT NULL,
    week_end TEXT NOT NULL,
    title TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    changes_json TEXT NOT NULL,
    body_zh TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_articles_pillar ON articles(pillar_id, published_at DESC);
CREATE INDEX IF NOT EXISTS idx_articles_kind ON articles(kind);
CREATE INDEX IF NOT EXISTS idx_indicators_pillar ON market_indicators(pillar_id, category);
CREATE INDEX IF NOT EXISTS idx_timeline_nodes ON timeline_nodes(timeline_id, event_date ASC);
CREATE INDEX IF NOT EXISTS idx_ingest_runs_run ON ingest_runs(run_id, ran_at DESC);
