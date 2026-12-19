#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
serve.py — Unified zero-dependency local server for 美国社会全景观察 (Port 8080).

Serves `public/` statically AND provides local SQLite APIs:
  - GET  /api/health          -> public/data/health.json
  - GET  /api/search?q=...    -> live SQLite FTS5 full-text search
  - POST /api/import          -> import Wave JSON items into observatory.db (with URL+title dedup)
  - GET  /api/export          -> download full snapshot.json backup
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from difflib import SequenceMatcher
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse, urlunparse

ROOT = Path(__file__).resolve().parent.parent
PUBLIC_DIR = ROOT / "public"
DB_PATH = ROOT / "data" / "observatory.db"
SNAPSHOT_PATH = PUBLIC_DIR / "data" / "snapshot.json"
HEALTH_PATH = PUBLIC_DIR / "data" / "health.json"

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "fbclid", "gclid", "ocid", "smid", "mc_cid", "mc_eid",
}
VALID_PILLARS = {
    "finance", "defense", "states", "demographics",
    "tech", "fiscal", "energy", "institutions",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_url(u: str) -> str:
    u = (u or "").strip()
    if not u:
        return ""
    p = urlparse(u)
    scheme = "https" if p.scheme in ("http", "https") else (p.scheme.lower() or "https")
    netloc = p.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = re.sub(r"/+", "/", p.path).rstrip("/")
    kept = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=False) if k.lower() not in TRACKING_PARAMS]
    kept.sort()
    return urlunparse((scheme, netloc, path, "", urlencode(kept), ""))


def norm_title(t: str) -> str:
    t = (t or "").lower()
    t = re.sub(r"[\s\-–—:：，,。.！!？?‘’“”\"'()\[\]（）【】/]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def rebuild_fts_and_snapshot(conn: sqlite3.Connection) -> dict:
    conn.execute("DELETE FROM articles_fts")
    rows = conn.execute(
        "SELECT id, pillar_id, title, summary, key_takeaway, full_text, source_name, tags_json FROM articles"
    ).fetchall()
    conn.executemany(
        """
        INSERT INTO articles_fts (id, pillar_id, title, summary, key_takeaway, full_text, source_name, tags_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()

    conn.row_factory = sqlite3.Row

    def q_all(sql: str) -> list[dict]:
        return [dict(r) for r in conn.execute(sql).fetchall()]

    articles = []
    for row in q_all(
        "SELECT * FROM articles ORDER BY CASE WHEN kind='dossier' THEN 0 WHEN kind='wave_import' THEN 1 ELSE 2 END, published_at DESC"
    ):
        row["tags"] = json.loads(row.pop("tags_json") or "[]")
        row["metrics"] = json.loads(row.pop("metrics_json") or "[]")
        articles.append(row)

    meta_rows = {r["key"]: r["value"] for r in q_all("SELECT key, value FROM meta")}
    dedup_stats = json.loads(meta_rows.get("dedup_stats", "{}")) if meta_rows.get("dedup_stats") else {}

    snapshot = {
        "generated_at": now_iso(),
        "version": "unified-v2.0",
        "dedup_stats": dedup_stats,
        "pillars": q_all("SELECT * FROM pillars ORDER BY order_index"),
        "market_indicators": q_all("SELECT * FROM market_indicators"),
        "states": q_all("SELECT * FROM states ORDER BY population_m DESC"),
        "defense_primes": q_all("SELECT * FROM defense_primes ORDER BY backlog_b DESC"),
        "combatant_commands": q_all("SELECT * FROM combatant_commands"),
        "timelines": q_all("SELECT * FROM timelines"),
        "timeline_nodes": q_all("SELECT * FROM timeline_nodes ORDER BY event_date ASC"),
        "communities": q_all("SELECT * FROM communities ORDER BY CASE WHEN node_kind='social' THEN 0 ELSE 1 END, name"),
        "articles": articles,
    }
    SNAPSHOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return snapshot


class ObservatoryHandler(SimpleHTTPRequestHandler):
    def _send_json(self, payload: object, status: int = 200) -> None:
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            if HEALTH_PATH.exists():
                self._send_json(json.loads(HEALTH_PATH.read_text(encoding="utf-8")))
            else:
                self._send_json({"status": "missing_health"}, status=503)
            return

        if parsed.path == "/api/export":
            if SNAPSHOT_PATH.exists():
                raw = SNAPSHOT_PATH.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="us-observatory-backup.json"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            else:
                self._send_json({"error": "snapshot.json not found"}, status=404)
            return

        if parsed.path == "/api/search":
            qs = parse_qs(parsed.query)
            q = (qs.get("q", [""])[0] or "").strip()
            if not DB_PATH.exists():
                self._send_json({"query": q, "results": [], "error": "observatory.db missing"}, status=500)
                return
            conn = sqlite3.connect(DB_PATH)
            conn.row_factory = sqlite3.Row
            try:
                if not q:
                    rows = conn.execute(
                        "SELECT id, pillar_id, title, source_name, published_at, kind, trend_stage, summary FROM articles ORDER BY published_at DESC LIMIT 30"
                    ).fetchall()
                else:
                    try:
                        rows = conn.execute(
                            """
                            SELECT a.id, a.pillar_id, a.title, a.source_name, a.published_at, a.kind, a.trend_stage, a.summary
                            FROM articles_fts f
                            JOIN articles a ON a.id = f.id
                            WHERE articles_fts MATCH ?
                            ORDER BY rank
                            LIMIT 30
                            """,
                            (q,),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        like = f"%{q}%"
                        rows = conn.execute(
                            """
                            SELECT id, pillar_id, title, source_name, published_at, kind, trend_stage, summary
                            FROM articles
                            WHERE title LIKE ? OR summary LIKE ? OR full_text LIKE ? OR key_takeaway LIKE ?
                            ORDER BY published_at DESC
                            LIMIT 30
                            """,
                            (like, like, like, like),
                        ).fetchall()
                results = [dict(r) for r in rows]
            finally:
                conn.close()
            self._send_json({"query": q, "engine": "sqlite-fts5", "count": len(results), "results": results})
            return

        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/api/import":
            self._send_json({"error": "Not found"}, status=404)
            return

        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length).decode("utf-8", errors="replace")
        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            self._send_json({"error": f"Invalid JSON: {exc}"}, status=400)
            return

        items = payload.get("articles") if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
        if not isinstance(items, list):
            self._send_json({"error": "Expected JSON array or {articles: [...]}"}, status=400)
            return

        conn = sqlite3.connect(DB_PATH)
        inserted = 0
        skipped_dup = 0
        try:
            existing_urls = {r[0] for r in conn.execute("SELECT canonical_url FROM articles").fetchall()}
            existing_titles = [norm_title(r[0]) for r in conn.execute("SELECT title FROM articles").fetchall()]
            ts = now_iso()

            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    continue
                raw_url = str(item.get("url") or item.get("source_url") or f"https://local.wave/{hashlib.sha1(title.encode()).hexdigest()[:12]}").strip()
                cu = canonical_url(raw_url)
                nt = norm_title(title)
                if cu in existing_urls or any(SequenceMatcher(None, nt, et).ratio() >= 0.80 for et in existing_titles):
                    skipped_dup += 1
                    continue

                pillar_id = str(item.get("pillar_id") or "tech").strip()
                if pillar_id not in VALID_PILLARS:
                    pillar_id = "tech"
                full_text = str(item.get("full_text") or item.get("summary") or title).strip()
                summary = str(item.get("summary") or full_text[:220]).strip()
                aid = "wave_" + hashlib.sha1(f"{cu}|{idx}".encode("utf-8")).hexdigest()[:12]
                tags = item.get("tags") if isinstance(item.get("tags"), list) else ["增量导入"]

                conn.execute(
                    """
                    INSERT INTO articles
                    (id, pillar_id, canonical_url, title, subtitle, source_name, source_url, published_at,
                     kind, trend_stage, read_minutes, word_count, summary, key_takeaway, full_text,
                     tags_json, metrics_json, cover_style, origin_pkg, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'wave_import', ?, ?, ?, ?, ?, ?, ?, '[]', ?, 'wave_import', ?)
                    """,
                    (
                        aid, pillar_id, cu, title,
                        str(item.get("subtitle") or "增量波次导入"),
                        str(item.get("source_name") or "Wave Import"),
                        raw_url,
                        str(item.get("published_at") or ts[:10]),
                        str(item.get("trend_stage") or "新导入"),
                        max(1, len(full_text) // 450),
                        len(full_text),
                        summary,
                        str(item.get("key_takeaway") or ""),
                        full_text,
                        json.dumps(tags, ensure_ascii=False),
                        pillar_id,
                        ts,
                    ),
                )
                existing_urls.add(cu)
                existing_titles.append(nt)
                inserted += 1

            conn.commit()
            if inserted:
                rebuild_fts_and_snapshot(conn)
        finally:
            conn.close()

        self._send_json({"status": "ok", "inserted": inserted, "skipped_duplicates": skipped_dup})


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve 美国社会全景观察（统一旗舰版）locally.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    handler = functools.partial(ObservatoryHandler, directory=str(PUBLIC_DIR))
    server = ThreadingHTTPServer((args.host, args.port), handler)
    print(f"美国社会全景观察（统一版）已启动: http://{args.host}:{args.port}")
    print(f"健康检查: http://{args.host}:{args.port}/api/health")
    print(f"全文检索: http://{args.host}:{args.port}/api/search?q=NDAA")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
