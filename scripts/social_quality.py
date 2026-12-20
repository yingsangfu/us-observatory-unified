# -*- coding: utf-8 -*-
"""Chinese guides, content-form labels, weekly observation and topic matching (v2.2)."""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone, date, timedelta

import sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
try:
    from guides_zh import GUIDE_ZH_BY_ID
except ImportError:  # pragma: no cover
    GUIDE_ZH_BY_ID = {}


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_article_date(value: str):
    from email.utils import parsedate_to_datetime
    s = (value or "").strip()
    if not s:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}", s):
        try:
            return date.fromisoformat(s[:10])
        except Exception:
            pass
    try:
        return parsedate_to_datetime(s).date()
    except Exception:
        pass
    m = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})", s)
    if m:
        months = {"jan":1,"feb":2,"mar":3,"apr":4,"may":5,"jun":6,"jul":7,"aug":8,"sep":9,"oct":10,"nov":11,"dec":12}
        mo = months.get(m.group(2).lower())
        if mo:
            try:
                return date(int(m.group(3)), mo, int(m.group(1)))
            except Exception:
                return None
    return None


def _cjk_count(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text or ""))


def _is_chinese(text: str) -> bool:
    t = text or ""
    letters = len(re.findall(r"[A-Za-z]", t))
    return _cjk_count(t) >= 8 and _cjk_count(t) * 2 >= letters


def zh_date(value: str) -> str:
    d = parse_article_date(value or "")
    if not d:
        return (value or "").strip() or "日期未标注"
    return f"{d.year}年{d.month}月{d.day}日"


# ---------------------------------------------------------------- content form
# live_rss bodies that are genuinely the complete stored post (checked by hand).
LIVE_RSS_GENUINE_FULL = {
    "rss_4a616ccfef03",  # Calculated Risk blog post, complete
    "rss_6a6e29350a53",  # Calculated Risk blog post, complete
    "rss_e13b3340b797",  # Calculated Risk blog post, complete
    "rss_d28a5b66f5ed",  # Tell HN: the post itself
    "rss_dbac23fc743d",  # Tell HN: the post itself
    "rss_d8bb5bc31996",  # Show HN: the post itself
    "rss_8c49d94fbe4e",  # LessWrong full post
    "rss_fc40e16b794d",  # LessWrong full post
    "rss_1c193128a486",  # Federal Reserve press release, complete page text
}

_TRUNCATION_MARKERS = ("[continued]", "[…]", "[...]", "appeared first on", "Read the full blog post")


def classify_content_form(kind: str, full_text: str, summary: str, article_id: str = "", source_name: str = "") -> str:
    body = (full_text or "").strip()
    if kind == "data_brief":
        return "全文"
    if kind == "dossier":
        return "站内专题"
    # live_rss / wave_import: a feed excerpt is a summary unless the stored body is the article.
    if any(m in body for m in _TRUNCATION_MARKERS):
        return "摘要"
    if article_id in LIVE_RSS_GENUINE_FULL:
        return "全文"
    src = source_name or ""
    if src == "Calculated Risk" and len(body) >= 300:
        return "全文"
    if src == "LessWrong" and len(body) >= 3000:
        return "全文"
    return "摘要"


# ---------------------------------------------------------------- comparisons
# Same indicator / same series across dates. Only these may be compared.
SERIES_BY_ID = {
    "dem_02": "mortgage_30y",
    "intel_9f7bdeb8549aab48": "mortgage_30y",
}
SERIES_POINT_ZH = {
    "dem_02": "房地美 PMMS 口径的 30 年固定房贷平均利率为 7.23%（前一周 7.21%，一年前同期 6.22%）",
    "intel_9f7bdeb8549aab48": "Mortgage Research Center 口径的 30 年期常规固定房贷均值为 7.095%（较一周前下降 13 个基点，去年同期约 6.22%）",
}
# Comparisons stored inside the item itself (not a prior site record).
STORED_COMPARISON_ZH = {
    "dem_02": "条目内记载：前一周为 7.21%，一年前同期为 6.22%。",
    "intel_9f7bdeb8549aab48": "条目内记载：较一周前下降 13 个基点；去年同期约 6.22%。",
    "dem_03": "条目内记载：11 月失业率 4.0%，10 月为 4.1%，9 月为 4.2%。",
    "dem_01": "条目内记载：人口增量大幅低于此前数年，国际净移民降至历史低位；但站内没有保存此前年份的具体增量。",
}


def _crs_number(tags_json: str, body: str) -> str:
    try:
        tags = json.loads(tags_json or "[]")
    except Exception:
        tags = []
    for t in tags:
        if re.fullmatch(r"[A-Z]{1,3}\d{4,6}", str(t)):
            return str(t)
    m = re.search(r"\(((?:R|RL|RS|IF|IN|LSB)\d{4,6})\)", body or "")
    return m.group(1) if m else ""


def find_prior_comparable(conn, row: dict) -> dict | None:
    """Return an earlier record of the SAME series/report, or None."""
    pub = parse_article_date(row.get("published_at") or "")
    series = SERIES_BY_ID.get(row["id"])
    candidates: list[tuple[date, dict]] = []
    if series:
        ids = [k for k, v in SERIES_BY_ID.items() if v == series and k != row["id"]]
        for cid in ids:
            r = conn.execute("SELECT id, title, published_at FROM articles WHERE id=?", (cid,)).fetchone()
            if r:
                d = parse_article_date(r[2] or "")
                if d and pub and d < pub:
                    candidates.append((d, {"id": r[0], "title": r[1], "published_at": r[2], "series": series}))
    if row.get("kind") == "data_brief":
        num = _crs_number(row.get("tags_json") or "", row.get("full_text") or "")
        if num:
            for r in conn.execute(
                "SELECT id, title, published_at, tags_json, full_text FROM articles WHERE kind='data_brief' AND id != ?",
                (row["id"],),
            ):
                if _crs_number(r[3] or "", r[4] or "") == num:
                    d = parse_article_date(r[2] or "")
                    if d and pub and d < pub:
                        candidates.append((d, {"id": r[0], "title": r[1], "published_at": r[2], "series": "crs:" + num}))
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0])
    return candidates[-1][1]


# ---------------------------------------------------------------- guides
_FALLBACK_TOPICS = [
    (("housing", "mortgage", "rent"), "住房与房贷"),
    (("immigra", "deport", "border", "asylum"), "移民"),
    (("medicaid", "medicare", "health"), "医疗与健康"),
    (("school", "student", "education", "university"), "教育"),
    (("unemploy", "layoff", "jobs", "labor", "worker"), "就业与劳动"),
    (("security", "vulnerab", "hack", "flaw", "breach", "exploit"), "网络安全"),
    (("energy", "solar", "battery", "nuclear", "grid"), "能源"),
    (("fed", "bank", "rate", "econom"), "经济与金融"),
    ((" ai ", "model", "openai", "anthropic", "claude"), "人工智能"),
]


def _fallback_topic(title: str) -> str:
    low = " " + (title or "").lower() + " "
    for keys, label in _FALLBACK_TOPICS:
        if any(k in low for k in keys):
            return label
    return "综合资讯"


def _numbers_in(text: str) -> list[str]:
    found = re.findall(r"(?:\$|€)?\d[\d,]*(?:\.\d+)?\s?(?:%|billion|million|B\b|M\b|k\b)?", text or "")
    out = []
    for f in found:
        f = f.strip()
        if f and f not in out and not re.fullmatch(r"\d{1,2}", f):
            out.append(f)
    return out[:4]


def build_guide_zh(row: dict, prior: dict | None) -> str:
    kind = row.get("kind") or ""
    form = row.get("content_form") or classify_content_form(kind, row.get("full_text") or "", row.get("summary") or "", row.get("id") or "", row.get("source_name") or "")
    title = re.sub(r"\s+", " ", (row.get("title") or "").strip())
    summary = re.sub(r"\s+", " ", (row.get("summary") or "").strip())
    source = (row.get("source_name") or "").strip() or "站内存档"
    when = zh_date(row.get("published_at") or "")
    body = row.get("full_text") or ""
    aid = row.get("id") or ""

    desc = GUIDE_ZH_BY_ID.get(aid, "").strip()
    title_is_zh = _is_chinese(title)
    if not desc:
        if title_is_zh:
            desc = f"本站专题《{title}》。" + (summary if _is_chinese(summary) else "")
        else:
            topic = _fallback_topic(title)
            nums = _numbers_in(title + " " + summary)
            desc = f"这是{source}于{when}发布的一条{topic}内容。"
            if nums:
                desc += "标题或摘要中出现的数字：" + "、".join(nums) + "。"
            desc += "本站暂未撰写该条的详细中文说明。"
    cover = "讲什么：" + desc
    if not title_is_zh:
        cover += f"（原文标题：{title}）"

    body_lang = "中文" if _is_chinese(body[:2000]) else "英文"
    if form == "摘要":
        evidence = f"依据：{source}，{when}。站内保存的是摘要，不是全文"
    elif form == "全文":
        evidence = f"依据：{source}，{when}。正文保存在本站，可直接阅读"
    else:
        evidence = f"依据：{source}，{when}。这是本站整理的专题解读，正文保存在本站"
    evidence += f"；保存的正文为{body_lang}。" if body_lang == "英文" else "。"

    if prior:
        p_title = re.sub(r"\s+", " ", prior.get("title") or "")
        p_when = zh_date(prior.get("published_at") or "")
        prev = SERIES_POINT_ZH.get(prior["id"], "")
        cur = SERIES_POINT_ZH.get(aid, "")
        change = f"与上周相比：站内有同一指标的较早记录《{p_title}》（{p_when}）"
        if prev and cur:
            change += f"：较早记录为{prev}；本条为 {cur}。两处来源口径不同，只作同一指标不同日期的对照。"
        else:
            change += "，为同一报告的较早版本，可对照阅读。"
    else:
        change = "与上周相比：暂无上周可比记录。"
        extra = STORED_COMPARISON_ZH.get(aid)
        if extra:
            change += extra
    return f"{cover}\n{evidence}\n{change}"


def enrich_guides_and_forms(conn) -> dict:
    rows = conn.execute(
        """SELECT id, pillar_id, title, summary, full_text, source_name, published_at, kind,
                  COALESCE(tags_json,'[]')
           FROM articles"""
    ).fetchall()
    updated = 0
    for r in rows:
        row = {
            "id": r[0], "pillar_id": r[1], "title": r[2], "summary": r[3], "full_text": r[4],
            "source_name": r[5], "published_at": r[6], "kind": r[7], "tags_json": r[8],
        }
        form = classify_content_form(row["kind"], row["full_text"], row["summary"], row["id"], row["source_name"])
        row["content_form"] = form
        prior = find_prior_comparable(conn, row)
        guide = build_guide_zh(row, prior)
        conn.execute("UPDATE articles SET content_form=?, guide_zh=? WHERE id=?", (form, guide, row["id"]))
        updated += 1
    conn.commit()
    return {"updated": updated}


# ---------------------------------------------------------------- weekly observation
def _ind(conn, ind_id: str):
    return conn.execute(
        "SELECT id, label, value_text, delta_text, as_of, status, source_name FROM market_indicators WHERE id=?",
        (ind_id,),
    ).fetchone()


def _art(conn, aid: str):
    return conn.execute(
        "SELECT id, title, published_at, source_name, content_form FROM articles WHERE id=?", (aid,)
    ).fetchone()


def generate_weekly_observation(conn) -> dict:
    today = datetime.now(timezone.utc).date()
    week_start = today - timedelta(days=today.weekday())
    week_end = week_start + timedelta(days=6)
    changes: list[dict] = []

    def add(theme, title, detail, etype, eid, etitle):
        changes.append({
            "theme": theme, "title_zh": title, "detail_zh": detail,
            "evidence_type": etype, "evidence_id": eid, "evidence_title": etitle,
        })

    # 1 住房：同一指标两个日期
    m = _ind(conn, "mortgage_30y")
    a_old = _art(conn, "dem_02")
    a_new = _art(conn, "intel_9f7bdeb8549aab48")
    if m and a_old and a_new:
        add(
            "住房",
            "30 年期房贷利率仍在 7% 以上，一周内小幅回落",
            "站内指标「30 年固定房贷利率」为 " + m[2] + "（房地美 PMMS，" + zh_date(m[4]) + "），备注为「" + (m[3] or "") + "」。"
            "站内 12 月 17 日专题记录 Mortgage Research Center 口径的 30 年期常规固定房贷均值为 7.095%，较一周前下降 13 个基点，去年同期约 6.22%。"
            "两处来源口径不同，但都显示利率比去年同期高约一个百分点，较一周前略有回落。",
            "indicator", m[0], m[1],
        )

    # 2 就业
    u = _ind(conn, "unemp_nov26")
    if u:
        add(
            "就业",
            "11 月失业率降至 " + u[2],
            "站内指标「" + u[1] + "」为 " + u[2] + "（" + u[6] + "，" + zh_date(u[4]) + "），备注为「" + (u[3] or "") + "」。"
            "站内就业专题同时记录，康卡斯特宣布自 12 月 31 日起在四个州裁减 994 个岗位，说明总量失业率下降的同时仍有结构性裁员。",
            "indicator", u[0], u[1],
        )

    # 3 人口 / 移民
    p = _ind(conn, "us_pop_growth")
    if p:
        add(
            "人口与移民",
            "2026 年全美人口仅增约 50.8 万，国际净移民降至历史低位",
            "站内指标「" + p[1] + "」为 " + p[2] + "（" + p[6] + "，" + zh_date(p[4]) + "），备注为「" + (p[3] or "") + "」。"
            "站内 Census 解读记录，加利福尼亚州 2026 年净国际移民为 -59,737 人。站内没有保存上一年的人口增量数值，因此这里只说明当前记录所显示的放缓。",
            "indicator", p[0], p[1],
        )

    # 4 福利：儿童福利 CRS
    cw = _art(conn, "crs_66b294c409b7")
    if cw:
        add(
            "福利",
            "儿童福利：2025 财年约 17.5 万名儿童和青少年进入寄养",
            "依据站内保存的国会研究服务处报告《儿童福利：目标、联邦项目与资金》（原文 Child Welfare: Purposes, Federal Programs, and Funding，"
            + zh_date(cw[2]) + " 更新）：2024 财年儿童保护机构筛查了涉及 770 万名儿童的虐待或忽视指控；2025 财年约 17.5 万名儿童和青少年进入寄养，"
            "进入寄养的相关情形中，忽视占 55%，照料者药物滥用占 29%。站内没有该报告的上一版本，暂无可比的上周记录。",
            "article", cw[0], cw[1],
        )

    # 5 福利 / 营养：USDA 拟议规则
    nu = _art(conn, "crs_1cec3462b2a5")
    if nu:
        add(
            "福利",
            "儿童营养项目：农业部 12 月 4 日提出更新学校餐营养标准",
            "依据站内保存的国会研究服务处简报（" + zh_date(nu[2]) + "）：美国农业部 2026 年 12 月 4 日发布拟议规则，"
            "拟让全国学校午餐、早餐等儿童营养项目的营养标准与最新版《美国人膳食指南》对齐；评论期为 60 天，部分政策拟从 2027–2028 学年开始。"
            "规则尚在征求意见阶段，站内暂无上周可比记录。",
            "article", nu[0], nu[1],
        )

    # Fill from stored indicators if something is missing; never invent.
    for ind_id, theme in [("fed_target", "利率"), ("hy_oas", "信用"), ("fed_walcl", "流动性")]:
        if len(changes) >= 5:
            break
        r = _ind(conn, ind_id)
        if r:
            add(theme, f"{r[1]}为 {r[2]}", f"站内指标「{r[1]}」为 {r[2]}（{r[6]}，{zh_date(r[4])}），备注为「{r[3] or '无'}」。暂无上周可比记录。", "indicator", r[0], r[1])
    while len(changes) < 5:
        add("说明", "本周可串联的站内证据不足", "当前库内可核对的条目不足五条，不作臆造。", "none", "", "")
    changes = changes[:5]

    lines = [f"{i+1}. 【{c['theme']}】{c['title_zh']}：{c['detail_zh']}" for i, c in enumerate(changes)]
    body = (
        f"覆盖周次：{week_start.isoformat()} 至 {week_end.isoformat()}。\n"
        "以下五条均依据本站已保存的指标、专题和国会研究服务处报告。有站内可比数据的写明变化；没有的注明暂无上周可比记录。\n\n"
        + "\n\n".join(lines)
    )
    obs = {
        "id": f"week_{week_start.isoformat()}_{week_end.isoformat()}",
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "title": "本周美国社会观察：五条变化",
        "generated_at": now_iso(),
        "changes": changes,
        "body_zh": body,
    }
    conn.execute(
        """INSERT OR REPLACE INTO weekly_observations
        (id, week_start, week_end, title, generated_at, changes_json, body_zh)
        VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (obs["id"], obs["week_start"], obs["week_end"], obs["title"], obs["generated_at"], json.dumps(changes, ensure_ascii=False), body),
    )
    conn.execute(
        "INSERT OR REPLACE INTO meta (key, value, updated_at) VALUES ('weekly_observation', ?, ?)",
        (json.dumps(obs, ensure_ascii=False), now_iso()),
    )
    conn.commit()
    return obs


# ---------------------------------------------------------------- topics
TOPIC_ARTICLE_IDS = {
    "housing": ["crs_afef59c26956", "crs_5836cc42a72a", "dem_02", "intel_9f7bdeb8549aab48"],
    "immigration": ["crs_cf232550c36e", "crs_cf87ab118f42", "crs_5836cc42a72a", "dem_01"],
    "healthcare": ["crs_d2c3b953693a", "crs_8ae7531d752d", "crs_0c8b79a37e71"],
    "education": [
        "crs_f55c8efdd5dc", "crs_a35445aa302b", "crs_6b54f1356b0f", "crs_fd982ee91373",
        "crs_c68b9a4388ad", "crs_df40ad352161", "crs_a2721991676e", "crs_32ac83538739",
    ],
    "employment": [
        "dem_03", "crs_0b689e9870a8", "crs_8593212ca72d", "crs_42e2c09848f4",
        "crs_1443b9bebd7c", "crs_46fc18f1ba86",
    ],
    "welfare": ["crs_66b294c409b7", "crs_0143763fb3e8", "crs_6c628bcbe52b", "crs_1cec3462b2a5"],
}
# Title-only patterns for items added later. Word boundaries avoid substring false hits.
TOPIC_TITLE_PATTERNS = {
    "housing": [r"\bhousing\b", r"\bmortgage", r"\brent(al|s)?\b", r"homeless", r"\bhud\b", r"foreclosure", r"home price", r"房贷", r"住房", r"房租"],
    "immigration": [r"immigra", r"noncitizen", r"\bdeport", r"\basylum", r"\brefugee", r"\bvisa", r"\bborder\b", r"移民", r"遣返"],
    "healthcare": [r"medicaid", r"medicare", r"health insurance", r"health care", r"healthcare", r"\bhospital", r"premium tax credit", r"医保", r"医疗", r"医疗保险"],
    "education": [r"\beducation\b", r"\bschools?\b", r"\bstudents?\b", r"universit", r"\bcollege", r"\bpell\b", r"title i\b", r"教育", r"学校", r"学生"],
    "employment": [r"unemploy", r"\bjobs report\b", r"\blayoffs?\b", r"\bpayroll", r"\blabor market\b", r"\bwages?\b", r"失业率", r"就业", r"裁员"],
    "welfare": [r"\bwelfare\b", r"social security", r"\bssdi\b", r"\bssi\b", r"\bsnap\b", r"child nutrition", r"\btanf\b", r"\bpoverty\b", r"food stamp", r"福利", r"社会保障", r"营养援助"],
}
# Timelines attached only when relevant. The Fed tightening timeline tracks mortgage rates.
TOPIC_TIMELINE_IDS = {
    "housing": ["fed_tightening_2026"],
    "immigration": [],
    "healthcare": [],
    "education": [],
    "employment": [],
    "welfare": [],
}


def _topic_match(topic_id: str, aid: str, title: str) -> bool:
    if aid in TOPIC_ARTICLE_IDS.get(topic_id, []):
        return True
    # Reviewed items not in the allow-list stay out; patterns only catch other items.
    reviewed = {x for ids in TOPIC_ARTICLE_IDS.values() for x in ids}
    if aid in reviewed and aid not in TOPIC_ARTICLE_IDS.get(topic_id, []):
        # allow cross-listing only via explicit lists
        return False
    low = (title or "").lower()
    return any(re.search(p, low) for p in TOPIC_TITLE_PATTERNS.get(topic_id, []))


def build_topics_payload(conn) -> list[dict]:
    articles = conn.execute(
        "SELECT id, title, summary, pillar_id, kind, published_at, content_form, guide_zh FROM articles"
    ).fetchall()
    timelines = {r[0]: r for r in conn.execute("SELECT id, title, pillar_id, summary FROM timelines").fetchall()}
    nodes: dict[str, list] = {}
    for r in conn.execute("SELECT timeline_id, event_date, title FROM timeline_nodes ORDER BY event_date"):
        nodes.setdefault(r[0], []).append({"event_date": r[1], "title": r[2]})
    indicators = {
        r[0]: dict(zip(["id", "label", "value_text", "as_of", "status", "pillar_id", "category", "delta_text"], r))
        for r in conn.execute(
            "SELECT id, label, value_text, as_of, status, pillar_id, category, delta_text FROM market_indicators"
        )
    }
    state_cols = [d[0] for d in conn.execute("SELECT * FROM states LIMIT 1").description]
    states = [dict(zip(state_cols, r)) for r in conn.execute("SELECT * FROM states ORDER BY population_m DESC")]

    topics = []
    from fetch_observatory import TOPIC_DEFS
    for td in TOPIC_DEFS:
        matched = []
        for a in articles:
            if _topic_match(td["id"], a[0], a[1]):
                matched.append({
                    "id": a[0], "title": a[1], "summary": a[2], "pillar_id": a[3], "kind": a[4],
                    "published_at": a[5], "content_form": a[6],
                })
        order = {aid: i for i, aid in enumerate(TOPIC_ARTICLE_IDS.get(td["id"], []))}
        matched.sort(key=lambda x: (order.get(x["id"], 99), 0 if x["kind"] == "data_brief" else 1 if x["kind"] == "dossier" else 2))

        inds = [indicators[i] for i in td["indicator_ids"] if i in indicators]
        related_timelines = []
        for tid in TOPIC_TIMELINE_IDS.get(td["id"], []):
            tl = timelines.get(tid)
            if tl:
                related_timelines.append({"id": tl[0], "title": tl[1], "summary": tl[3], "nodes": nodes.get(tl[0], [])})

        state_rows = []
        for s in states:
            cells = []
            for field in td["state_fields"]:
                key = field["key"]
                if key not in s or s.get(key) in (None, ""):
                    cells.append({"label": field["label"], "value": field.get("missing") or "暂缺", "missing": True})
                else:
                    val = s.get(key)
                    cells.append({"label": field["label"], "value": val, "missing": False})
            state_rows.append({"code": s["code"], "name_zh": s["name_zh"], "region": s["region"], "cells": cells})

        topics.append({
            "id": td["id"],
            "name_zh": td["name_zh"],
            "desc": td["desc"],
            "articles": matched,
            "indicators": inds,
            "timelines": related_timelines,
            "timeline_status": "已关联" if related_timelines else "暂无相关时间线",
            "state_comparison": state_rows,
        })
    return topics
