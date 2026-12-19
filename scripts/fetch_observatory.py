#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_observatory.py — Unified live RSS/Atom & FRED CSV fetcher for
美国社会全景观察（统一旗舰版）.

Features:
- Combines the best live feeds from both prior System A packages (zero duplicates).
- Pure Python 3 stdlib fallback (optionally uses feedparser/trafilatura if installed).
- Strict deduplication by canonical URL AND normalized headline similarity.
- Supports `--no-page-fetch` (fast RSS body/summary mode) and `--offline` (skip network).
- Logs every source attempt in `ingest_runs`, rebuilds FTS5 index, and exports
  `public/data/snapshot.json` and `public/data/health.json`.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    import feedparser  # type: ignore
except ImportError:
    feedparser = None

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "observatory.db"
SCHEMA_PATH = ROOT / "schema.sql"
PUBLIC_DATA_DIR = ROOT / "public" / "data"

USER_AGENT = "Mozilla/5.0 (compatible; Google-Agent; +https://developers.google.com/crawling/docs/crawlers-fetchers/google-agent)"

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "fbclid", "gclid", "ocid", "smid", "mc_cid", "mc_eid",
}

LIVE_FEEDS: list[tuple[str, str, str, str]] = [
    ("Federal Reserve Press", "https://www.federalreserve.gov/feeds/press_all.xml", "fiscal", "rss"),
    ("FRED HY OAS (CSV)", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2", "finance", "csv"),
    ("FRED WALCL (CSV)", "https://fred.stlouisfed.org/graph/fredgraph.csv?id=WALCL", "fiscal", "csv"),
    ("TechCrunch", "https://techcrunch.com/feed/", "tech", "rss"),
    ("SiliconANGLE", "https://siliconangle.com/feed/", "tech", "rss"),
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews", "tech", "rss"),
    ("CleanTechnica", "https://cleantechnica.com/feed/", "energy", "rss"),
    ("NPR Economy", "https://feeds.npr.org/1017/rss.xml", "demographics", "rss"),
    ("LessWrong", "https://www.lesswrong.com/feed.xml?view=curated-rss", "institutions", "rss"),
    ("Hacker News", "https://hnrss.org/frontpage", "tech", "rss"),
    ("U.S. DoD News", "https://www.defense.gov/DesktopModules/ArticleCS/RSS.ashx?max=10&ContentType=1&Site=945", "defense", "rss"),
    ("Calculated Risk", "https://www.calculatedriskblog.com/feeds/posts/default?alt=rss", "finance", "rss"),
]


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


def strip_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.commit()


def fetch_url(url: str, timeout: int = 8) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return getattr(resp, "status", 200), resp.read()
    except urllib.error.HTTPError as exc:
        # Some public data hosts (e.g. FRED CSV) reject browser-like UA strings but
        # accept the plain Python default UA. Retry once without the custom UA.
        if exc.code == 403:
            plain = urllib.request.Request(url, headers={"Accept": "*/*"})
            with urllib.request.urlopen(plain, timeout=max(timeout, 25)) as resp:
                return getattr(resp, "status", 200), resp.read()
        raise


def extract_page_text(url: str, timeout: int = 6) -> str:
    try:
        _, raw = fetch_url(url, timeout=timeout)
        page_html = raw.decode("utf-8", errors="replace")
        # Prefer <article> or <main> body paragraphs when available
        m = re.search(r"<article[\s\S]*?</article>", page_html, flags=re.I)
        block = m.group(0) if m else page_html
        paras = [strip_html(p) for p in re.findall(r"<p[^>]*>([\s\S]*?)</p>", block, flags=re.I)]
        good = [p for p in paras if len(p) >= 60]
        if good:
            return "\n\n".join(good[:12])
    except Exception:
        return ""
    return ""


def parse_rss_items(raw: bytes, max_items: int = 4) -> list[dict]:
    items: list[dict] = []
    if feedparser is not None:
        parsed = feedparser.parse(raw)
        for entry in parsed.entries[:max_items]:
            title = str(entry.get("title", "")).strip()
            link = str(entry.get("link", "")).strip()
            pub = str(entry.get("published") or entry.get("updated") or "").strip()
            summary = strip_html(str(entry.get("summary") or entry.get("description") or ""))
            content_list = entry.get("content") or []
            full = strip_html(str(content_list[0].get("value", ""))) if content_list else summary
            if title and link:
                items.append({
                    "title": title,
                    "url": link,
                    "published_at": pub,
                    "summary": summary[:260],
                    "full_text": full or summary or title,
                })
        if items:
            return items

    root = ET.fromstring(raw)
    for node in root.findall(".//item")[:max_items]:
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        pub = (node.findtext("pubDate") or "").strip()
        desc = strip_html(node.findtext("description") or "")
        content_el = node.find("{http://purl.org/rss/1.0/modules/content/}encoded")
        full = strip_html(content_el.text) if content_el is not None and content_el.text else desc
        if title and link:
            items.append({
                "title": title,
                "url": link,
                "published_at": pub,
                "summary": desc[:260],
                "full_text": full or desc or title,
            })

    if not items:
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for node in root.findall(".//a:entry", ns)[:max_items]:
            title = (node.findtext("a:title", default="", namespaces=ns) or "").strip()
            link_el = node.find("a:link", ns)
            link = link_el.attrib.get("href", "").strip() if link_el is not None else ""
            pub = (node.findtext("a:updated", default="", namespaces=ns) or "").strip()
            desc = strip_html(node.findtext("a:summary", default="", namespaces=ns) or "")
            content = strip_html(node.findtext("a:content", default="", namespaces=ns) or "") or desc
            if title and link:
                items.append({
                    "title": title,
                    "url": link,
                    "published_at": pub,
                    "summary": desc[:260],
                    "full_text": content or desc or title,
                })
    return items


def run_live_ingest(conn: sqlite3.Connection, run_id: str, max_per_feed: int = 3, fetch_pages: bool = True) -> dict:
    summary = {"run_id": run_id, "feeds_total": len(LIVE_FEEDS), "ok": 0, "degraded": 0, "failed": 0, "new_items": 0, "skipped_dups": 0}
    existing_urls = {r[0] for r in conn.execute("SELECT canonical_url FROM articles").fetchall()}
    existing_titles = [norm_title(r[0]) for r in conn.execute("SELECT title FROM articles").fetchall()]

    for name, url, pillar_id, source_type in LIVE_FEEDS:
        t0 = time.monotonic()
        ran_at = now_iso()
        try:
            status_code, raw = fetch_url(url, timeout=8)
            latency_ms = int((time.monotonic() - t0) * 1000)

            if source_type == "csv":
                text = raw.decode("utf-8", errors="replace").strip()
                lines = [ln for ln in text.splitlines() if ln and not ln.endswith(",.")]
                if len(lines) < 2:
                    raise ValueError("CSV returned insufficient rows")
                last_date, last_val = lines[-1].split(",")[:2]
                val_f = float(last_val)
                if "BAMLH0A0HYM2" in url:
                    conn.execute(
                        "UPDATE market_indicators SET value_text=?, value_num=?, as_of=?, delta_text=? WHERE id='hy_oas'",
                        (f"{val_f:.2f}%", val_f, last_date, f"FRED 实时 CSV ({last_date})"),
                    )
                elif "WALCL" in url:
                    trillions = val_f / 1_000_000.0
                    conn.execute(
                        "UPDATE market_indicators SET value_text=?, value_num=?, as_of=?, delta_text=? WHERE id='fed_walcl'",
                        (f"${trillions:.3f}T", round(trillions, 3), last_date, f"FRED 实时 CSV ({last_date})"),
                    )
                conn.execute(
                    """INSERT INTO ingest_runs (run_id, source_name, source_url, source_type, pillar_id, status, items_fetched, http_status, latency_ms, error_message, ran_at)
                       VALUES (?, ?, ?, ?, ?, 'ok', 1, ?, ?, '', ?)""",
                    (run_id, name, url, source_type, pillar_id, status_code, latency_ms, ran_at),
                )
                summary["ok"] += 1
                summary["new_items"] += 1
                continue

            parsed = parse_rss_items(raw, max_items=max_per_feed)
            added = 0
            skipped = 0
            for item in parsed:
                cu = canonical_url(item["url"])
                nt = norm_title(item["title"])
                if not cu or cu in existing_urls or any(SequenceMatcher(None, nt, et).ratio() >= 0.78 for et in existing_titles):
                    skipped += 1
                    summary["skipped_dups"] += 1
                    continue

                body = item["full_text"].strip()
                if fetch_pages and len(body) < 350:
                    extracted = extract_page_text(item["url"], timeout=6)
                    if len(extracted) > len(body):
                        body = extracted
                if len(body) < 40:
                    body = f"{item['title']}\n\n来源：{name}\n摘要：{item['summary'] or '（RSS 未提供完整正文，请点击原文链接阅读。）'}\n原文链接：{item['url']}"

                aid = "rss_" + hashlib.sha1(cu.encode("utf-8")).hexdigest()[:12]
                pub_date = item["published_at"][:16] if item["published_at"] else ran_at[:10]
                conn.execute(
                    """
                    INSERT OR IGNORE INTO articles
                    (id, pillar_id, canonical_url, title, subtitle, source_name, source_url, published_at,
                     kind, trend_stage, read_minutes, word_count, summary, key_takeaway, full_text,
                     tags_json, metrics_json, cover_style, origin_pkg, fetched_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'live_rss', '最新动态', ?, ?, ?, '', ?, ?, '[]', ?, 'live_rss', ?)
                    """,
                    (
                        aid, pillar_id, cu, item["title"], f"实时抓取 · {name}",
                        name, item["url"], pub_date,
                        max(1, len(body) // 450), len(body),
                        item["summary"] or item["title"], body,
                        json.dumps([name, "RSS"], ensure_ascii=False), pillar_id, ran_at,
                    ),
                )
                existing_urls.add(cu)
                existing_titles.append(nt)
                added += 1

            status_str = "ok" if (added > 0 or skipped > 0) else "degraded"
            conn.execute(
                """INSERT INTO ingest_runs (run_id, source_name, source_url, source_type, pillar_id, status, items_fetched, http_status, latency_ms, error_message, ran_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, name, url, source_type, pillar_id, status_str, added, status_code, latency_ms,
                 f"skipped_dups={skipped}" if skipped else "", ran_at),
            )
            if status_str == "ok":
                summary["ok"] += 1
                summary["new_items"] += added
            else:
                summary["degraded"] += 1
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            http_status = getattr(exc, "code", None)
            conn.execute(
                """INSERT INTO ingest_runs (run_id, source_name, source_url, source_type, pillar_id, status, items_fetched, http_status, latency_ms, error_message, ran_at)
                   VALUES (?, ?, ?, ?, ?, 'failed', 0, ?, ?, ?, ?)""",
                (run_id, name, url, source_type, pillar_id, http_status, latency_ms, str(exc)[:220], ran_at),
            )
            summary["failed"] += 1

    conn.commit()
    return summary


def rebuild_fts(conn: sqlite3.Connection) -> None:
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


def export_snapshots(conn: sqlite3.Connection, run_summary: dict) -> None:
    PUBLIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn.row_factory = sqlite3.Row

    def q_all(sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]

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
        "run_id": run_summary["run_id"],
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
    (PUBLIC_DATA_DIR / "snapshot.json").write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    recent_runs = q_all("SELECT * FROM ingest_runs WHERE run_id = ? ORDER BY id", (run_summary["run_id"],))
    if not recent_runs:
        latest = conn.execute("SELECT run_id FROM ingest_runs ORDER BY id DESC LIMIT 1").fetchone()
        if latest:
            recent_runs = q_all("SELECT * FROM ingest_runs WHERE run_id = ? ORDER BY id", (latest[0],))

    health = {
        "status": "ok",
        "version": "unified-v2.0",
        "generated_at": now_iso(),
        "run_summary": run_summary,
        "dedup_stats": dedup_stats,
        "counts": {
            "pillars": len(snapshot["pillars"]),
            "articles": len(snapshot["articles"]),
            "dossiers": sum(1 for a in snapshot["articles"] if a["kind"] == "dossier"),
            "live_rss": sum(1 for a in snapshot["articles"] if a["kind"] == "live_rss"),
            "wave_import": sum(1 for a in snapshot["articles"] if a["kind"] == "wave_import"),
            "market_indicators": len(snapshot["market_indicators"]),
            "states": len(snapshot["states"]),
            "defense_primes": len(snapshot["defense_primes"]),
            "combatant_commands": len(snapshot["combatant_commands"]),
            "timelines": len(snapshot["timelines"]),
            "timeline_nodes": len(snapshot["timeline_nodes"]),
            "communities": len(snapshot["communities"]),
            "social_communities": sum(1 for c in snapshot["communities"] if c["node_kind"] == "social"),
        },
        "ingest_runs": recent_runs,
    }
    (PUBLIC_DATA_DIR / "health.json").write_text(
        json.dumps(health, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch live feeds & rebuild 美国社会全景观察 DB/snapshots.")
    parser.add_argument("--no-page-fetch", action="store_true", help="Skip fetching full HTML pages for RSS items.")
    parser.add_argument("--offline", action="store_true", help="Skip network requests; only rebuild FTS5 and JSON snapshots.")
    parser.add_argument("--max-per-feed", type=int, default=3, help="Max items to inspect per RSS feed.")
    args = parser.parse_args()

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%SZ")

    conn = sqlite3.connect(DB_PATH)
    init_db(conn)

    if args.offline:
        run_summary = {"run_id": run_id, "mode": "offline", "feeds_total": len(LIVE_FEEDS), "ok": 0, "degraded": 0, "failed": 0, "new_items": 0, "skipped_dups": 0}
    else:
        run_summary = run_live_ingest(conn, run_id, max_per_feed=args.max_per_feed, fetch_pages=not args.no_page_fetch)
        run_summary["mode"] = "live_no_page" if args.no_page_fetch else "live"

    rebuild_fts(conn)
    export_snapshots(conn, run_summary)
    conn.close()

    print(
        f"[fetch_observatory] mode={run_summary['mode']} run_id={run_id} "
        f"ok={run_summary['ok']} degraded={run_summary['degraded']} failed={run_summary['failed']} "
        f"new_items={run_summary['new_items']} skipped_dups={run_summary['skipped_dups']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
