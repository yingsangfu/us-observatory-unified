#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
smoke_check.py — Automated integrity, deduplication & FTS5 check for
美国社会全景观察（统一旗舰版）.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "observatory.db"
PUBLIC_DIR = ROOT / "public"
SNAPSHOT_PATH = PUBLIC_DIR / "data" / "snapshot.json"
HEALTH_PATH = PUBLIC_DIR / "data" / "health.json"

REQUIRED_PILLARS = {
    "finance", "defense", "states", "demographics",
    "tech", "fiscal", "energy", "institutions",
}
REQUIRED_ASSETS = [
    PUBLIC_DIR / "index.html",
    PUBLIC_DIR / "manifest.json",
    PUBLIC_DIR / "sw.js",
    PUBLIC_DIR / "icon.svg",
    SNAPSHOT_PATH,
    HEALTH_PATH,
]


def fail(msg: str) -> None:
    print(f"[FAIL] {msg}", file=sys.stderr)
    raise SystemExit(1)


def norm_title(t: str) -> str:
    t = (t or "").lower()
    t = re.sub(r"[\s\-–—:：，,。.！!？?‘’“”\"'()\[\]（）【】/]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def main() -> int:
    if not DB_PATH.exists():
        fail(f"Missing database: {DB_PATH}")

    for asset in REQUIRED_ASSETS:
        if not asset.exists() or asset.stat().st_size == 0:
            fail(f"Missing or empty asset: {asset}")

    conn = sqlite3.connect(DB_PATH)
    integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        fail(f"SQLite integrity_check failed: {integrity}")

    pillar_ids = {r[0] for r in conn.execute("SELECT id FROM pillars").fetchall()}
    missing_pillars = REQUIRED_PILLARS - pillar_ids
    if missing_pillars:
        fail(f"Missing pillars: {sorted(missing_pillars)}")

    for pid in sorted(REQUIRED_PILLARS):
        cnt = conn.execute("SELECT COUNT(*) FROM articles WHERE pillar_id=?", (pid,)).fetchone()[0]
        if cnt < 2:
            fail(f"Pillar '{pid}' has too few articles: {cnt}")

    empty_ft = conn.execute("SELECT COUNT(*) FROM articles WHERE TRIM(COALESCE(full_text, '')) = ''").fetchone()[0]
    if empty_ft > 0:
        fail(f"Found {empty_ft} articles with empty full_text")

    # Strict canonical URL uniqueness check
    dup_urls = conn.execute(
        "SELECT canonical_url, COUNT(*) c FROM articles GROUP BY canonical_url HAVING c > 1"
    ).fetchall()
    if dup_urls:
        fail(f"Found duplicate canonical_urls: {dup_urls[:3]}")

    # Strict normalized title uniqueness check
    titles = [norm_title(r[0]) for r in conn.execute("SELECT title FROM articles").fetchall()]
    if len(titles) != len(set(titles)):
        fail("Found exact duplicate normalized titles in articles table")

    total_articles = conn.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
    dossiers = conn.execute("SELECT COUNT(*) FROM articles WHERE kind='dossier'").fetchone()[0]
    live_rss = conn.execute("SELECT COUNT(*) FROM articles WHERE kind='live_rss'").fetchone()[0]
    wave_imp = conn.execute("SELECT COUNT(*) FROM articles WHERE kind='wave_import'").fetchone()[0]
    states_cnt = conn.execute("SELECT COUNT(*) FROM states").fetchone()[0]
    primes_cnt = conn.execute("SELECT COUNT(*) FROM defense_primes").fetchone()[0]
    commands_cnt = conn.execute("SELECT COUNT(*) FROM combatant_commands").fetchone()[0]
    ind_cnt = conn.execute("SELECT COUNT(*) FROM market_indicators").fetchone()[0]
    tl_cnt = conn.execute("SELECT COUNT(*) FROM timelines").fetchone()[0]
    nodes_cnt = conn.execute("SELECT COUNT(*) FROM timeline_nodes").fetchone()[0]
    comm_cnt = conn.execute("SELECT COUNT(*) FROM communities").fetchone()[0]
    social_cnt = conn.execute("SELECT COUNT(*) FROM communities WHERE node_kind='social'").fetchone()[0]
    runs_cnt = conn.execute("SELECT COUNT(*) FROM ingest_runs").fetchone()[0]

    if states_cnt < 12:
        fail(f"Expected >= 12 states, got {states_cnt}")
    if primes_cnt < 5:
        fail(f"Expected >= 5 defense primes, got {primes_cnt}")
    if commands_cnt < 6:
        fail(f"Expected >= 6 combatant commands, got {commands_cnt}")
    if ind_cnt < 28:
        fail(f"Expected >= 28 market indicators, got {ind_cnt}")
    if social_cnt < 6:
        fail(f"Expected >= 6 welcoming social communities, got {social_cnt}")

    t0 = time.perf_counter()
    fts_hits = conn.execute(
        "SELECT id, title FROM articles_fts WHERE articles_fts MATCH ? LIMIT 10",
        ("NDAA OR FOMC OR ERCOT",),
    ).fetchall()
    fts_ms = (time.perf_counter() - t0) * 1000.0
    if not fts_hits:
        fail("FTS5 search returned 0 hits for baseline query")

    fts_count = conn.execute("SELECT COUNT(*) FROM articles_fts").fetchone()[0]
    if fts_count != total_articles:
        fail(f"FTS5 index out of sync: {fts_count} != {total_articles}")

    conn.close()

    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    health = json.loads(HEALTH_PATH.read_text(encoding="utf-8"))
    if len(snapshot.get("pillars", [])) != 8:
        fail("snapshot.json pillars count != 8")
    if health.get("status") not in ("ok", "degraded"):
        fail(f"health.json status unexpected: {health.get('status')}")

    # v2.1 social focus checks
    arts = snapshot.get("articles") or []
    missing_guides = [a.get("id") for a in arts if not str(a.get("guide_zh") or "").strip()]
    if len(missing_guides) > max(3, len(arts) // 10):
        fail(f"Too many articles missing guide_zh: {len(missing_guides)}")
    missing_forms = [a.get("id") for a in arts if not str(a.get("content_form") or "").strip()]
    if missing_forms:
        fail(f"Articles missing content_form: {missing_forms[:5]}")
    weekly = snapshot.get("weekly_observation") or {}
    if not weekly or len(weekly.get("changes") or []) < 5:
        fail("weekly_observation missing or has fewer than 5 changes")
    if not weekly.get("week_start") or not weekly.get("generated_at"):
        fail("weekly_observation missing week_start/generated_at")
    topics = snapshot.get("topics") or []
    topic_ids = {t.get("id") for t in topics}
    required_topics = {"housing", "immigration", "healthcare", "education", "employment", "welfare"}
    if not required_topics.issubset(topic_ids):
        fail(f"Missing topic pages: {sorted(required_topics - topic_ids)}")
    for t in topics:
        sc = t.get("state_comparison") or []
        if len(sc) < 12:
            fail(f"Topic {t.get('id')} state_comparison has {len(sc)} rows, expected >=12")
    # Homepage social emphasis is frontend-side; ensure snapshot advertises tech cap
    sf = snapshot.get("social_focus") or {}
    if int(sf.get("homepage_tech_cap") or 0) < 1:
        fail("social_focus.homepage_tech_cap missing")

    sc = snapshot.get("social_capital") or {}
    if not sc or not sc.get("themes"):
        fail("social_capital missing themes")
    if not sc.get("matrix_rows"):
        fail("social_capital missing matrix_rows")
    summ = sc.get("summary") or {}
    if int(summ.get("evidence_cells") or 0) < 1:
        fail("social_capital has no evidence cells")
    if int(summ.get("contextual_cells") or 0) < 1:
        fail("social_capital has no contextual cells")

    # Ensure index.html carries the new views
    index_html = (PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
    for token in ("renderWeeklyObservation", "renderTopics", "renderSocialCapital", "社会与资本", "中文导读", "contentFormPill", "socialRankedArticles"):
        if token not in index_html:
            fail(f"index.html missing {token}")

    print("=== smoke_check PASS ===")
    print(f"DB integrity : {integrity} ({DB_PATH.stat().st_size:,} bytes)")
    print(f"Pillars      : {len(pillar_ids)} / 8 populated")
    print(f"Articles     : {total_articles} unique ({dossiers} dossiers, {live_rss} live_rss, {wave_imp} wave_import | 0 dup | 0 empty full_text)")
    print(f"Entities     : {ind_cnt} indicators | {states_cnt} states | {primes_cnt} primes | {commands_cnt} commands | {tl_cnt} timelines / {nodes_cnt} nodes")
    print(f"Communities  : {comm_cnt} unique ({social_cnt} social nodes)")
    print(f"Ingest logs  : {runs_cnt} rows")
    print(f"FTS5 latency : {fts_ms:.2f} ms ({len(fts_hits)} hits for 'NDAA OR FOMC OR ERCOT', {fts_count} indexed)")
    print(f"Snapshot JSON: {SNAPSHOT_PATH.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
