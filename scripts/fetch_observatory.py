#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
fetch_observatory.py — Unified live RSS/Atom & FRED CSV fetcher for
美国社会全景观察（统一旗舰版）.

Features:
- Live feeds with social-topic priority and tech intake caps.
- Chinese 导读 + 摘要/全文 labeling persisted on each article.
- Weekly Chinese observation grounded in stored reports/indicators.
- Robust public FRED CSV fetch (UA fallback + ALFRED mirror).
- Dedup, FTS5 rebuild, snapshot.json / health.json export.
"""

from __future__ import annotations

import argparse
import csv
import io
import hashlib
import html
from html.parser import HTMLParser
import json
import os
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone, date
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from social_quality import (  # noqa: E402
    classify_content_form, build_guide_zh, enrich_guides_and_forms,
    generate_weekly_observation, build_topics_payload,
)
from social_capital import build_social_capital_payload  # noqa: E402
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

try:
    import feedparser  # type: ignore
except ImportError:
    feedparser = None

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "data" / "observatory.db"
SCHEMA_PATH = ROOT / "schema.sql"
PUBLIC_DATA_DIR = ROOT / "public" / "data"

# Avoid Googlebot-like UA: FRED/Akamai often returns 403 for it.
USER_AGENT = (
    "USObservatoryBot/1.0 (+https://github.com/yingsangfu/us-observatory-unified; "
    "research observatory; contact via GitHub issues)"
)
FRED_UA_CANDIDATES = [
    USER_AGENT,
    "curl/8.5.0",
    "Mozilla/5.0 (compatible; research-bot/1.0; +https://github.com/yingsangfu/us-observatory-unified)",
    "",  # urllib default
]

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "ref", "fbclid", "gclid", "ocid", "smid", "mc_cid", "mc_eid",
}

# (name, url, pillar_id, source_type)
# Tech feeds are intentionally listed but intake is capped in run_live_ingest.
LIVE_FEEDS: list[tuple[str, str, str, str]] = [
    ("Federal Reserve Press", "https://www.federalreserve.gov/feeds/press_all.xml", "fiscal", "rss"),
    ("NPR Economy", "https://feeds.npr.org/1017/rss.xml", "demographics", "rss"),
    ("Calculated Risk", "https://www.calculatedriskblog.com/feeds/posts/default?alt=rss", "finance", "rss"),
    ("U.S. DoD News", "https://www.defense.gov/DesktopModules/ArticleCS/RSS.ashx?max=10&ContentType=1&Site=945", "defense", "rss"),
    ("CleanTechnica", "https://cleantechnica.com/feed/", "energy", "rss"),
    ("LessWrong", "https://www.lesswrong.com/feed.xml?view=curated-rss", "institutions", "rss"),
    ("TechCrunch", "https://techcrunch.com/feed/", "tech", "rss"),
    ("SiliconANGLE", "https://siliconangle.com/feed/", "tech", "rss"),
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews", "tech", "rss"),
    ("Hacker News", "https://hnrss.org/frontpage", "tech", "rss"),
]

FRED_SOURCES = [
    {
        "name": "FRED HY OAS (CSV)",
        "pillar_id": "finance",
        "indicator_id": "hy_oas",
        "series_id": "BAMLH0A0HYM2",
        "urls": [
            "https://fred.stlouisfed.org/graph/fredgraph.csv?id=BAMLH0A0HYM2",
            "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=BAMLH0A0HYM2",
        ],
        "kind": "hy_oas",
    },
    {
        "name": "FRED WALCL (CSV)",
        "pillar_id": "fiscal",
        "indicator_id": "fed_walcl",
        "series_id": "WALCL",
        "urls": [
            "https://fred.stlouisfed.org/graph/fredgraph.csv?id=WALCL",
            "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id=WALCL",
        ],
        "kind": "walcl",
    },
]

SOCIAL_PILLAR_PRIORITY = {
    "demographics": 0,
    "finance": 1,
    "fiscal": 2,
    "states": 3,
    "energy": 4,
    "institutions": 5,
    "defense": 6,
    "tech": 9,
}

TOPIC_DEFS = [
    {
        "id": "housing",
        "name_zh": "住房",
        "desc": "房贷、联邦住房援助、无家可归与地方住房政策。",
        "keywords": [
            "housing", "mortgage", "房贷", "住房", "rent", "rental", "homeless",
            "hud", "foreclosure", "home price", "apartment", "住房援助",
        ],
        "indicator_ids": ["mortgage_30y"],
        "state_fields": [
            {"key": "tax_posture", "label": "税制"},
            {"key": "population_m", "label": "人口(百万)"},
            {"key": "pop_trend_note", "label": "人口变化说明"},
            {"key": "housing_note", "label": "住房", "missing": "暂缺"},
        ],
    },
    {
        "id": "immigration",
        "name_zh": "移民",
        "desc": "入境、遣返替代方案、非公民资格与相关联邦规则。",
        "keywords": [
            "immigra", "移民", "noncitizen", "removal", "border", "asylum",
            "visa", "deport", "refuge", "海关",
        ],
        "indicator_ids": ["us_pop_growth"],
        "state_fields": [
            {"key": "population_m", "label": "人口(百万)"},
            {"key": "pop_trend_note", "label": "人口变化说明"},
            {"key": "tax_posture", "label": "税制"},
            {"key": "immigration_note", "label": "移民指标", "missing": "州级移民专项指标暂缺"},
        ],
    },
    {
        "id": "healthcare",
        "name_zh": "医疗",
        "desc": "医保、Medicaid、保险补贴与公共卫生资源。",
        "keywords": [
            "health", "医疗", "medicaid", "medicare", "insurance", "hospital",
            "premium", "cdc", "药品", "医保",
        ],
        "indicator_ids": [],
        "state_fields": [
            {"key": "population_m", "label": "人口(百万)"},
            {"key": "tax_posture", "label": "税制"},
            {"key": "healthcare_note", "label": "医疗指标", "missing": "州级医疗专项指标暂缺"},
        ],
    },
    {
        "id": "education",
        "name_zh": "教育",
        "desc": "学校、学生与联邦教育政策。站内暂无专门的教育报告时，本页只显示指标与州对照。",
        "keywords": [
            "education", "教育", "school", "student", "university", "child nutrition",
            "title i", "pell", "校园",
        ],
        "indicator_ids": [],
        "state_fields": [
            {"key": "population_m", "label": "人口(百万)"},
            {"key": "tax_posture", "label": "税制"},
            {"key": "education_note", "label": "教育指标", "missing": "州级教育专项指标暂缺"},
        ],
    },
    {
        "id": "employment",
        "name_zh": "就业",
        "desc": "失业率、劳动参与、裁员与工资相关观察。",
        "keywords": [
            "employ", "失业", "就业", "labor", "job", "wage", "layoff", "payroll",
            "unemploy", "workforce", "工人",
        ],
        "indicator_ids": ["unemp_nov26"],
        "state_fields": [
            {"key": "key_industries", "label": "关键产业"},
            {"key": "gdp_tier", "label": "GDP 梯队"},
            {"key": "population_m", "label": "人口(百万)"},
            {"key": "employment_note", "label": "就业指标", "missing": "州级就业专项指标暂缺"},
        ],
    },
    {
        "id": "welfare",
        "name_zh": "福利",
        "desc": "社会保障、儿童福利、SNAP/营养援助与收入支持。",
        "keywords": [
            "welfare", "福利", "social security", "ssi", "ssdi", "snap", "nutrition",
            "child welfare", "poverty", "tanf", "补助", "救济",
        ],
        "indicator_ids": [],
        "state_fields": [
            {"key": "tax_posture", "label": "税制"},
            {"key": "population_m", "label": "人口(百万)"},
            {"key": "pop_trend_note", "label": "人口变化说明"},
            {"key": "welfare_note", "label": "福利指标", "missing": "州级福利专项指标暂缺"},
        ],
    },
]

CRS_CATALOG_URL = "https://www.everycrsreport.com/reports.csv"
CRS_SOCIAL_KEYS = (
    "child", "welfare", "housing", "immigra", "education", "health", "poverty",
    "labor", "employ", "family", "crime", "voting", "racial", "social", "income",
    "medicaid", "nutrition", "homeless", "aging", "disabilit", "census",
    "population", "worker", "wage", "medicare", "snap", "unemploy",
)

# Reserved CRS reports for the 教育 (education) and 就业 (employment) topic pages.
# The newest-16 social window is filled by newer housing/immigration/health/welfare
# reports, and several education titles (e.g. "Student Financial Aid", "Student Loans")
# do not contain a CRS_SOCIAL_KEYS word. These numbers are therefore always picked,
# regardless of date or the 16 cap, so later runs keep them stored.
CRS_RESERVED_REPORTS = {
    # education: schools, students, student aid
    "R45977": "education",
    "R41833": "education",
    "R43159": "education",
    "R45931": "education",
    "IF12519": "education",
    "R49030": "education",
    "IF13335": "education",
    "IF13253": "education",
    # employment / labor
    "IF10336": "employment",
    "R49488": "employment",
    "IF13333": "employment",
    "IN12750": "employment",
    "R49528": "employment",
}
CRS_RESERVED_TAG_ZH = {"education": "教育专题", "employment": "就业专题"}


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
    t = re.sub(r"[\s\-–—:：，,。.！!？?‘’“”\"\'()\[\]（）【】/]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def strip_html(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<script[\s\S]*?</script>", " ", text, flags=re.I)
    text = re.sub(r"<style[\s\S]*?</style>", " ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_article_date(value: str) -> date | None:
    s = (value or "").strip()
    if not s:
        return None
    for candidate in (s[:10], s[:25], s):
        try:
            if re.match(r"^\d{4}-\d{2}-\d{2}$", candidate[:10]):
                return date.fromisoformat(candidate[:10])
        except Exception:
            pass
    try:
        return parsedate_to_datetime(s).date()
    except Exception:
        return None


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    cols = {r[1] for r in conn.execute("PRAGMA table_info(articles)").fetchall()}
    if "guide_zh" not in cols:
        conn.execute("ALTER TABLE articles ADD COLUMN guide_zh TEXT DEFAULT ''")
    if "content_form" not in cols:
        conn.execute("ALTER TABLE articles ADD COLUMN content_form TEXT DEFAULT ''")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS weekly_observations (
            id TEXT PRIMARY KEY,
            week_start TEXT NOT NULL,
            week_end TEXT NOT NULL,
            title TEXT NOT NULL,
            generated_at TEXT NOT NULL,
            changes_json TEXT NOT NULL,
            body_zh TEXT NOT NULL
        )
        """
    )
    conn.commit()


def fetch_url(url: str, timeout: int = 8, headers: dict | None = None) -> tuple[int, bytes]:
    hdrs = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if headers:
        hdrs.update(headers)
    # Allow explicitly clearing UA for urllib default.
    if headers is not None and "User-Agent" in headers and headers["User-Agent"] == "":
        hdrs.pop("User-Agent", None)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return getattr(resp, "status", 200), resp.read()


def fetch_url_with_fallback(url: str, timeout: int = 8) -> tuple[int, bytes]:
    try:
        return fetch_url(url, timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code != 403:
            raise
        plain = urllib.request.Request(url, headers={"Accept": "*/*"})
        with urllib.request.urlopen(plain, timeout=max(timeout, 25)) as resp:
            return getattr(resp, "status", 200), resp.read()


def extract_page_text(url: str, timeout: int = 6) -> str:
    try:
        _, raw = fetch_url_with_fallback(url, timeout=timeout)
        page_html = raw.decode("utf-8", errors="replace")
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


def parse_fred_csv(raw: bytes) -> tuple[str, float]:
    text = raw.decode("utf-8", errors="replace").strip()
    lines = [ln for ln in text.splitlines() if ln and not ln.lower().startswith("<")]
    # Skip header; walk from end for last numeric observation.
    for ln in reversed(lines[1:]):
        parts = ln.split(",")
        if len(parts) < 2:
            continue
        last_date, last_val = parts[0].strip(), parts[1].strip()
        if not last_val or last_val == ".":
            continue
        return last_date, float(last_val)
    raise ValueError("CSV returned insufficient numeric rows")


def fetch_fred_series(src: dict, timeout: int = 30) -> tuple[int, bytes, str]:
    """Return (http_status, raw_bytes, used_url). Tries official + ALFRED mirrors and several UAs."""
    api_key = os.environ.get("FRED_API_KEY", "").strip()
    urls = list(src["urls"])
    if api_key:
        urls.append(
            "https://api.stlouisfed.org/fred/series/observations"
            f"?series_id={src['series_id']}&file_type=csv&sort_order=desc&limit=30&api_key={api_key}"
        )
    last_err: Exception | None = None
    last_status = None
    for url in urls:
        for ua in FRED_UA_CANDIDATES:
            headers = {"Accept": "text/csv,text/plain,*/*", "Accept-Language": "en-US,en;q=0.8"}
            if ua:
                headers["User-Agent"] = ua
            else:
                headers["User-Agent"] = ""
            try:
                status, raw = fetch_url(url, timeout=timeout, headers=headers)
                # Basic sanity: CSV-ish body
                head = raw[:80].decode("utf-8", errors="replace").lower()
                if "observation_date" in head or "date," in head or src["series_id"].lower() in head:
                    return status, raw, url
                # API CSV may use different header
                if raw.count(b",") >= 2 and b"<html" not in raw[:200].lower():
                    return status, raw, url
                last_err = ValueError(f"unexpected body from {url}")
            except urllib.error.HTTPError as exc:
                last_status = exc.code
                last_err = exc
                continue
            except Exception as exc:
                last_err = exc
                continue
    if last_err:
        if isinstance(last_err, urllib.error.HTTPError):
            raise last_err
        raise RuntimeError(str(last_err))
    raise RuntimeError(f"FRED fetch failed status={last_status}")


def apply_fred_value(conn: sqlite3.Connection, src: dict, last_date: str, val_f: float, used_url: str) -> None:
    if src["kind"] == "hy_oas":
        conn.execute(
            """UPDATE market_indicators
               SET value_text=?, value_num=?, as_of=?, delta_text=?, status='verified', source_url=?
               WHERE id=?""",
            (f"{val_f:.2f}%", val_f, last_date, f"FRED 实时 CSV ({last_date})", used_url.split("?")[0], src["indicator_id"]),
        )
    elif src["kind"] == "walcl":
        trillions = val_f / 1_000_000.0
        conn.execute(
            """UPDATE market_indicators
               SET value_text=?, value_num=?, as_of=?, delta_text=?, status='verified', source_url=?
               WHERE id=?""",
            (f"${trillions:.3f}T", round(trillions, 3), last_date, f"FRED 实时 CSV ({last_date})", used_url.split("?")[0], src["indicator_id"]),
        )


def mark_fred_failed(conn: sqlite3.Connection, src: dict, err: str) -> None:
    # Keep last stored value; only mark source failed.
    conn.execute(
        """UPDATE market_indicators
           SET status='failed', delta_text=?
           WHERE id=?""",
        (f"抓取失败，保留上次数值 · {err[:120]}", src["indicator_id"]),
    )


def run_fred_ingest(conn: sqlite3.Connection, run_id: str) -> dict:
    summary = {"ok": 0, "failed": 0, "details": []}
    for src in FRED_SOURCES:
        t0 = time.monotonic()
        ran_at = now_iso()
        primary_url = src["urls"][0]
        try:
            status_code, raw, used_url = fetch_fred_series(src)
            last_date, val_f = parse_fred_csv(raw)
            apply_fred_value(conn, src, last_date, val_f, used_url)
            latency_ms = int((time.monotonic() - t0) * 1000)
            conn.execute(
                """INSERT INTO ingest_runs (run_id, source_name, source_url, source_type, pillar_id, status, items_fetched, http_status, latency_ms, error_message, ran_at)
                   VALUES (?, ?, ?, 'csv', ?, 'ok', 1, ?, ?, ?, ?)""",
                (run_id, src["name"], used_url, src["pillar_id"], status_code, latency_ms, f"series={src['series_id']}", ran_at),
            )
            summary["ok"] += 1
            summary["details"].append({"name": src["name"], "status": "ok", "as_of": last_date, "value": val_f, "url": used_url})
            print(f"[fred] ok {src['name']} as_of={last_date} value={val_f} via {used_url}")
        except Exception as exc:
            latency_ms = int((time.monotonic() - t0) * 1000)
            http_status = getattr(exc, "code", None)
            mark_fred_failed(conn, src, str(exc))
            conn.execute(
                """INSERT INTO ingest_runs (run_id, source_name, source_url, source_type, pillar_id, status, items_fetched, http_status, latency_ms, error_message, ran_at)
                   VALUES (?, ?, ?, 'csv', ?, 'failed', 0, ?, ?, ?, ?)""",
                (run_id, src["name"], primary_url, src["pillar_id"], http_status, latency_ms, str(exc)[:220], ran_at),
            )
            summary["failed"] += 1
            summary["details"].append({"name": src["name"], "status": "failed", "error": str(exc)[:220]})
            print(f"[fred] failed {src['name']}: {exc}")
    conn.commit()
    return summary


def feed_item_limit(pillar_id: str, default_max: int) -> int:
    if pillar_id == "tech":
        return min(1, default_max)
    if pillar_id in ("demographics", "finance", "fiscal"):
        return max(default_max, 3)
    return default_max


def run_live_ingest(conn: sqlite3.Connection, run_id: str, max_per_feed: int = 3, fetch_pages: bool = True) -> dict:
    summary = {
        "run_id": run_id,
        "feeds_total": len(LIVE_FEEDS) + len(FRED_SOURCES),
        "ok": 0,
        "degraded": 0,
        "failed": 0,
        "new_items": 0,
        "skipped_dups": 0,
    }

    fred_summary = run_fred_ingest(conn, run_id)
    summary["ok"] += fred_summary["ok"]
    summary["failed"] += fred_summary["failed"]
    summary["new_items"] += fred_summary["ok"]
    summary["fred"] = fred_summary

    existing_urls = {r[0] for r in conn.execute("SELECT canonical_url FROM articles").fetchall()}
    existing_titles = [norm_title(r[0]) for r in conn.execute("SELECT title FROM articles").fetchall()]

    for name, url, pillar_id, source_type in LIVE_FEEDS:
        t0 = time.monotonic()
        ran_at = now_iso()
        item_limit = feed_item_limit(pillar_id, max_per_feed)
        try:
            status_code, raw = fetch_url_with_fallback(url, timeout=8)
            latency_ms = int((time.monotonic() - t0) * 1000)
            parsed = parse_rss_items(raw, max_items=item_limit)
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
                    body = (
                        f"{item['title']}\n\n来源：{name}\n"
                        f"摘要：{item['summary'] or '（RSS 未提供完整正文。）'}\n"
                        f"说明：正文摘要已保存在本站；未抓取到可转载全文。"
                    )

                form = classify_content_form("live_rss", body, item["summary"] or "", "rss_" + hashlib.sha1(cu.encode("utf-8")).hexdigest()[:12], name)
                aid = "rss_" + hashlib.sha1(cu.encode("utf-8")).hexdigest()[:12]
                pub_date = item["published_at"][:16] if item["published_at"] else ran_at[:10]
                guide = build_guide_zh(
                    {
                        "title": item["title"],
                        "summary": item["summary"] or item["title"],
                        "full_text": body,
                        "source_name": name,
                        "published_at": pub_date,
                        "kind": "live_rss",
                        "content_form": form,
                    },
                    None,
                )
                tags = [name, "RSS"]
                if form == "摘要":
                    tags.append("摘要")
                conn.execute(
                    """
                    INSERT OR IGNORE INTO articles
                    (id, pillar_id, canonical_url, title, subtitle, source_name, source_url, published_at,
                     kind, trend_stage, read_minutes, word_count, summary, key_takeaway, full_text,
                     tags_json, metrics_json, cover_style, origin_pkg, fetched_at, guide_zh, content_form)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'live_rss', '最新动态', ?, ?, ?, '', ?, ?, '[]', ?, 'live_rss', ?, ?, ?)
                    """,
                    (
                        aid, pillar_id, cu, item["title"], f"实时抓取 · {name}",
                        name, item["url"], pub_date,
                        max(1, len(body) // 450), len(body),
                        item["summary"] or item["title"], body,
                        json.dumps(tags, ensure_ascii=False), pillar_id, ran_at, guide, form,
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
                 f"skipped_dups={skipped};limit={item_limit}" if skipped else f"limit={item_limit}", ran_at),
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
        """
        SELECT * FROM articles
        ORDER BY
          CASE WHEN pillar_id='tech' THEN 1 ELSE 0 END,
          CASE kind WHEN 'data_brief' THEN 0 WHEN 'dossier' THEN 1 WHEN 'wave_import' THEN 2 ELSE 3 END,
          published_at DESC
        """
    ):
        row["tags"] = json.loads(row.pop("tags_json") or "[]")
        row["metrics"] = json.loads(row.pop("metrics_json") or "[]")
        articles.append(row)

    meta_rows = {r["key"]: r["value"] for r in q_all("SELECT key, value FROM meta")}
    dedup_stats = json.loads(meta_rows.get("dedup_stats", "{}")) if meta_rows.get("dedup_stats") else {}
    weekly = json.loads(meta_rows["weekly_observation"]) if meta_rows.get("weekly_observation") else None
    if not weekly:
        wrow = conn.execute(
            "SELECT id, week_start, week_end, title, generated_at, changes_json, body_zh FROM weekly_observations ORDER BY generated_at DESC LIMIT 1"
        ).fetchone()
        if wrow:
            weekly = dict(wrow)
            weekly["changes"] = json.loads(weekly.pop("changes_json") or "[]")

    # topics need non-Row connection helpers; use current conn
    topics = build_topics_payload(conn)
    social_capital = build_social_capital_payload(conn)

    social_counts = {
        "total": len(articles),
        "tech": sum(1 for a in articles if a["pillar_id"] == "tech"),
        "non_tech": sum(1 for a in articles if a["pillar_id"] != "tech"),
        "summary_labeled": sum(1 for a in articles if a.get("content_form") == "摘要"),
        "fulltext_labeled": sum(1 for a in articles if a.get("content_form") == "全文"),
    }

    snapshot = {
        "generated_at": now_iso(),
        "version": "unified-v2.2-social-capital",
        "run_id": run_summary["run_id"],
        "dedup_stats": dedup_stats,
        "social_focus": {
            "priority_pillars": ["demographics", "finance", "fiscal", "states", "energy", "institutions", "defense", "tech"],
            "homepage_tech_cap": 2,
            "counts": social_counts,
        },
        "weekly_observation": weekly,
        "topics": topics,
        "social_capital": social_capital,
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
        "version": "unified-v2.2-social-capital",
        "generated_at": now_iso(),
        "run_summary": run_summary,
        "dedup_stats": dedup_stats,
        "social_capital": {
            "evidence_cells": (social_capital.get("summary") or {}).get("evidence_cells"),
            "contextual_cells": (social_capital.get("summary") or {}).get("contextual_cells"),
            "theme_count": (social_capital.get("summary") or {}).get("theme_count"),
        },
        "social_focus": snapshot["social_focus"],
        "weekly_observation": {
            "id": (weekly or {}).get("id"),
            "week_start": (weekly or {}).get("week_start"),
            "week_end": (weekly or {}).get("week_end"),
            "generated_at": (weekly or {}).get("generated_at"),
            "changes_count": len((weekly or {}).get("changes") or []),
        },
        "counts": {
            "pillars": len(snapshot["pillars"]),
            "articles": len(snapshot["articles"]),
            "dossiers": sum(1 for a in snapshot["articles"] if a["kind"] == "dossier"),
            "live_rss": sum(1 for a in snapshot["articles"] if a["kind"] == "live_rss"),
            "wave_import": sum(1 for a in snapshot["articles"] if a["kind"] == "wave_import"),
            "data_brief": sum(1 for a in snapshot["articles"] if a["kind"] == "data_brief"),
            "market_indicators": len(snapshot["market_indicators"]),
            "states": len(snapshot["states"]),
            "defense_primes": len(snapshot["defense_primes"]),
            "combatant_commands": len(snapshot["combatant_commands"]),
            "timelines": len(snapshot["timelines"]),
            "timeline_nodes": len(snapshot["timeline_nodes"]),
            "communities": len(snapshot["communities"]),
            "topics": len(topics),
            "guides": sum(1 for a in snapshot["articles"] if (a.get("guide_zh") or "").strip()),
        },
        "fred": run_summary.get("fred"),
        "ingest_runs": recent_runs,
    }
    failed = sum(1 for r in recent_runs if r.get("status") == "failed")
    # Keep overall health ok when the DB/snapshot rebuilt; per-source failures stay in ingest_runs / fred.
    if failed and recent_runs and failed == len(recent_runs):
        health["status"] = "degraded"
    health["failed_sources"] = failed
    (PUBLIC_DATA_DIR / "health.json").write_text(
        json.dumps(health, ensure_ascii=False, indent=2), encoding="utf-8"
    )


class _HTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ("p", "h1", "h2", "h3", "h4", "li", "br", "div", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self.skip:
            self.skip -= 1
        if tag in ("p", "h1", "h2", "h3", "h4", "li", "div"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def html_to_text(raw: str) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(raw)
    text = html.unescape("".join(parser.parts))
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def ingest_local_reads(conn: sqlite3.Connection, run_id: str, limit: int = 16) -> dict:
    """Store public-domain CRS reports so they can be read on this site."""
    ran_at = now_iso()
    added = 0
    updated = 0
    status = "ok"
    error = ""
    http_status = 0
    t0 = time.monotonic()
    try:
        http_status, raw = fetch_url_with_fallback(CRS_CATALOG_URL, timeout=40)
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8", errors="replace"))))
        rows.sort(key=lambda r: r.get("latestPubDate") or "", reverse=True)
        picked = []
        for row in rows:
            pub = row.get("latestPubDate") or ""
            if pub < "2026-09-01":
                break
            title = (row.get("title") or "").strip()
            html_path = (row.get("latestHTML") or "").strip()
            number = (row.get("number") or "").strip()
            if not title or not html_path or not number:
                continue
            low = title.lower()
            if not any(k in low for k in CRS_SOCIAL_KEYS):
                continue
            picked.append(row)
            if len(picked) >= limit:
                break

        # Always include the reserved education/employment reports (any date).
        picked_numbers = {(r.get("number") or "").strip() for r in picked}
        reserved_missing = []
        for number in CRS_RESERVED_REPORTS:
            if number in picked_numbers:
                continue
            match = next(
                (r for r in rows
                 if (r.get("number") or "").strip() == number
                 and (r.get("title") or "").strip()
                 and (r.get("latestHTML") or "").strip()),
                None,
            )
            if match is None:
                reserved_missing.append(number)
                continue
            picked.append(match)
            picked_numbers.add(number)
        if reserved_missing:
            print(f"[local-read] reserved reports not in catalog: {reserved_missing}")

        existing_titles = {
            norm_title(r[0]): r[1]
            for r in conn.execute("SELECT title, canonical_url FROM articles").fetchall()
        }
        for row in picked:
            number = row["number"].strip()
            title = row["title"].strip()
            html_url = "https://www.everycrsreport.com/" + row["latestHTML"].lstrip("/")
            stable_url = f"https://www.everycrsreport.com/reports/{number}.html"
            try:
                _, page = fetch_url_with_fallback(html_url, timeout=30)
                body = html_to_text(page.decode("utf-8", errors="replace"))
            except Exception as exc:
                print(f"[local-read] skip {number}: {exc}")
                continue
            if len(body) < 800:
                continue
            summary = re.sub(r"\s+", " ", body)[:220]
            aid = "crs_" + hashlib.sha1(number.encode("utf-8")).hexdigest()[:12]
            pub = (row.get("latestPubDate") or ran_at)[:10]
            form = "全文"
            guide = build_guide_zh(
                {
                    "title": title,
                    "summary": summary,
                    "full_text": body,
                    "source_name": "Congressional Research Service",
                    "published_at": pub,
                    "kind": "data_brief",
                    "content_form": form,
                },
                None,
            )
            current = conn.execute(
                "SELECT id, full_text FROM articles WHERE canonical_url = ?",
                (stable_url,),
            ).fetchone()
            if current:
                if current[1] != body:
                    conn.execute(
                        """UPDATE articles SET title=?, summary=?, full_text=?, published_at=?,
                           word_count=?, read_minutes=?, fetched_at=?, guide_zh=?, content_form=? WHERE id=?""",
                        (title, summary, body, pub, len(body), max(1, len(body) // 900), ran_at, guide, form, current[0]),
                    )
                    updated += 1
                else:
                    conn.execute(
                        "UPDATE articles SET guide_zh=?, content_form=? WHERE id=?",
                        (guide, form, current[0]),
                    )
                continue
            nt = norm_title(title)
            if nt in existing_titles and existing_titles[nt] != stable_url:
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO articles
                (id, pillar_id, canonical_url, title, subtitle, source_name, source_url, published_at,
                 kind, trend_stage, read_minutes, word_count, summary, key_takeaway, full_text,
                 tags_json, metrics_json, cover_style, origin_pkg, fetched_at, guide_zh, content_form)
                VALUES (?, 'demographics', ?, ?, ?, 'Congressional Research Service', ?, ?,
                        'data_brief', '本地全文', ?, ?, ?, ?, ?, ?, '[]', 'demographics', 'crs-local-read', ?, ?, ?)
                """,
                (
                    aid, stable_url, title, f"美国国会研究服务处 · {number}",
                    stable_url, pub,
                    max(1, len(body) // 900), len(body),
                    summary,
                    "公开研究报告，正文已保存在本站，可直接阅读。",
                    body,
                    json.dumps(
                        ["社会研究", "免费长文", "本地阅读", "全文", number]
                        + ([CRS_RESERVED_TAG_ZH[CRS_RESERVED_REPORTS[number]]] if number in CRS_RESERVED_REPORTS else []),
                        ensure_ascii=False,
                    ),
                    ran_at, guide, form,
                ),
            )
            existing_titles[nt] = stable_url
            added += 1
        conn.commit()
    except Exception as exc:
        status = "failed"
        error = str(exc)[:300]
        print(f"[local-read] failed: {exc}")

    latency_ms = int((time.monotonic() - t0) * 1000)
    conn.execute(
        """INSERT INTO ingest_runs (run_id, source_name, source_url, source_type, pillar_id, status, items_fetched, http_status, latency_ms, error_message, ran_at)
           VALUES (?, ?, ?, 'html', 'demographics', ?, ?, ?, ?, ?, ?)""",
        (run_id, "CRS local reads", CRS_CATALOG_URL, status, added + updated, http_status or None, latency_ms, error, ran_at),
    )
    conn.commit()
    return {"added": added, "updated": updated, "status": status}


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch live feeds & rebuild 美国社会全景观察 DB/snapshots.")
    parser.add_argument("--no-page-fetch", action="store_true", help="Skip fetching full HTML pages for RSS items.")
    parser.add_argument("--offline", action="store_true", help="Skip network requests; only rebuild guides/FTS5/JSON.")
    parser.add_argument("--max-per-feed", type=int, default=3, help="Max items to inspect per RSS feed (tech capped to 1).")
    args = parser.parse_args()

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%SZ")

    conn = sqlite3.connect(DB_PATH)
    ensure_schema(conn)

    if args.offline:
        run_summary = {
            "run_id": run_id,
            "mode": "offline",
            "feeds_total": len(LIVE_FEEDS) + len(FRED_SOURCES),
            "ok": 0,
            "degraded": 0,
            "failed": 0,
            "new_items": 0,
            "skipped_dups": 0,
        }
    else:
        run_summary = run_live_ingest(conn, run_id, max_per_feed=args.max_per_feed, fetch_pages=not args.no_page_fetch)
        run_summary["mode"] = "live_no_page" if args.no_page_fetch else "live"
        local = ingest_local_reads(conn, run_id)
        run_summary["local_reads_added"] = local["added"]
        run_summary["local_reads_updated"] = local["updated"]

    guides = enrich_guides_and_forms(conn)
    run_summary["guides_updated"] = guides["updated"]
    weekly = generate_weekly_observation(conn)
    run_summary["weekly_observation_id"] = weekly["id"]

    rebuild_fts(conn)
    export_snapshots(conn, run_summary)
    conn.close()

    print(
        f"[fetch_observatory] mode={run_summary['mode']} run_id={run_id} "
        f"ok={run_summary['ok']} degraded={run_summary['degraded']} failed={run_summary['failed']} "
        f"new_items={run_summary['new_items']} skipped_dups={run_summary['skipped_dups']} "
        f"guides={run_summary.get('guides_updated', 0)} weekly={weekly['id']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
