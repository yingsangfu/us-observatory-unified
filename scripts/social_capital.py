#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
social_capital.py — Build 「社会与资本」 demonstration payload from stored site data.

Every number, series, quote and fact comes from market_indicators / articles /
timeline_nodes / weekly_observations already in the DB. Nothing is forecast and
no personal trade instruction is written.

Cell statuses:
  evidence   — topic already links the indicator, or a stored delta/sparkline
               documents the social-side reading
  contextual — both sides exist on the site and the pairing is economically
               meaningful, but there is no joint stored series
  none       — no stored basis for a link

Chart honesty rules (v2):
  * A sparkline whose first point equals the 「去年同期」 figure in the indicator's
    delta text is split: the year-ago value is drawn as a separate comparison,
    never as the start of the recent path.
  * A stored current value that differs from the last stored sparkline point is
    drawn as a separate marker and the mismatch is explained with stored dates.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_spark(raw: Any) -> list[float]:
    if raw is None or raw == "":
        return []
    try:
        arr = json.loads(raw) if isinstance(raw, str) else raw
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out: list[float] = []
    for v in arr:
        try:
            out.append(float(v))
        except (TypeError, ValueError):
            continue
    return out


def _fmt(v: float | None, unit: str = "") -> str:
    if v is None:
        return "—"
    s = f"{v:.3f}".rstrip("0").rstrip(".") if abs(v) < 100 else f"{v:,.2f}".rstrip("0").rstrip(".")
    return s + unit


def _unit_of(row: dict | None) -> str:
    if not row:
        return ""
    u = row.get("unit") or ""
    return "%" if u == "%" else ""


def _year_ago_from_delta(delta: str | None) -> float | None:
    if not delta:
        return None
    m = re.search(r"去年同期[约为\s]*([0-9]+(?:\.[0-9]+)?)", str(delta))
    return float(m.group(1)) if m else None


def _ind_brief(row: dict) -> dict:
    spark = _parse_spark(row.get("sparkline_json"))
    return {
        "id": row["id"],
        "label": row["label"],
        "value_text": row.get("value_text"),
        "value_num": row.get("value_num"),
        "unit": row.get("unit"),
        "delta_text": row.get("delta_text"),
        "as_of": row.get("as_of"),
        "status": row.get("status"),
        "category": row.get("category"),
        "pillar_id": row.get("pillar_id"),
        "source_name": row.get("source_name"),
        "source_url": row.get("source_url"),
        "sparkline": spark,
        "history_points": len(spark),
        "history_note": (
            f"站内保留 {len(spark)} 个历史点"
            if len(spark) >= 2
            else "历史序列不足（仅有当前点或文字对比）"
        ),
    }


MATRIX_COLUMNS: list[dict] = [
    {"id": "policy_rates", "name_zh": "利率政策", "indicator_ids": ["fed_target", "kalshi_jan27", "fed_dot_2027"]},
    {"id": "treasury", "name_zh": "国债曲线", "indicator_ids": ["ust_2y", "ust_10y", "ust_30y"]},
    {"id": "credit_vol", "name_zh": "信用与波动", "indicator_ids": ["hy_oas", "vix"]},
    {"id": "fiscal_liq", "name_zh": "财政与流动性", "indicator_ids": ["us_gross_debt", "fy26_deficit", "net_interest", "fed_walcl"]},
    {"id": "risk_assets", "name_zh": "风险资产", "indicator_ids": ["sp500", "nasdaq", "dow"]},
    {"id": "social_direct", "name_zh": "社会直连指标", "indicator_ids": ["mortgage_30y", "unemp_nov26", "us_pop_growth"]},
]

SHORT_LABELS = {
    "fed_target": "联邦基金", "kalshi_jan27": "Kalshi 1/27 加息", "fed_dot_2027": "2027 点阵图",
    "ust_2y": "2Y 美债", "ust_10y": "10Y 美债", "ust_30y": "30Y 美债",
    "hy_oas": "HY 利差", "vix": "VIX",
    "us_gross_debt": "联邦总债务", "fy26_deficit": "FY26 赤字", "net_interest": "净利息", "fed_walcl": "美联储资产",
    "sp500": "标普500", "nasdaq": "纳指", "dow": "道指",
    "mortgage_30y": "30Y 房贷", "unemp_nov26": "11月失业率", "us_pop_growth": "人口增量",
}

THEME_LINKS: list[dict] = [
    {
        "id": "housing", "name_zh": "住房",
        "evidence_indicator_ids": ["mortgage_30y"],
        "contextual_indicator_ids": ["ust_10y", "ust_30y", "fed_target", "kalshi_jan27", "fed_dot_2027", "hy_oas", "sp500"],
        "none_column_ids": [],
        "chart_ids": ["mortgage_path", "mortgage_vs_treasury", "housing_timeline", "fed_path_context"],
    },
    {
        "id": "employment", "name_zh": "就业",
        "evidence_indicator_ids": ["unemp_nov26"],
        "contextual_indicator_ids": ["hy_oas", "vix", "sp500", "nasdaq", "fed_target", "ust_2y"],
        "none_column_ids": [],
        "chart_ids": ["labor_snapshot", "credit_stress_path", "labor_supply_facts", "risk_assets_day"],
    },
    {
        "id": "immigration", "name_zh": "移民",
        "evidence_indicator_ids": ["us_pop_growth"],
        "contextual_indicator_ids": ["fy26_deficit", "us_gross_debt", "net_interest", "unemp_nov26"],
        "none_column_ids": ["risk_assets", "credit_vol"],
        "chart_ids": ["population_facts", "labor_supply_facts", "fiscal_stack"],
    },
    {
        "id": "welfare", "name_zh": "福利",
        "evidence_indicator_ids": [],
        "contextual_indicator_ids": ["net_interest", "fy26_deficit", "us_gross_debt", "fed_walcl", "ust_10y"],
        "none_column_ids": ["risk_assets", "social_direct"],
        "chart_ids": ["welfare_funding", "fiscal_stack", "fed_balance_path"],
    },
    {
        "id": "healthcare", "name_zh": "医疗",
        "evidence_indicator_ids": [],
        "contextual_indicator_ids": ["fy26_deficit", "us_gross_debt", "net_interest"],
        "none_column_ids": ["policy_rates", "treasury", "credit_vol", "risk_assets", "social_direct"],
        "chart_ids": ["healthcare_funding", "fiscal_stack"],
    },
    {
        "id": "education", "name_zh": "教育",
        "evidence_indicator_ids": [],
        "contextual_indicator_ids": ["fy26_deficit", "us_gross_debt", "us_pop_growth"],
        "none_column_ids": ["policy_rates", "treasury", "credit_vol", "risk_assets"],
        "chart_ids": ["education_funding", "student_loan_default", "population_facts", "fiscal_stack"],
    },
]


# ---------------------------------------------------------------------------
# Stored social facts. Each fact is shown only if its anchor text is still
# present in the stored article, so later refreshes cannot display a stale claim.
# ---------------------------------------------------------------------------
SOCIAL_FACTS: dict[str, list[dict]] = {
    "housing": [
        {"article_id": "dem_02", "anchor": "7.23%", "label_zh": "30 年固定房贷（房地美 PMMS）", "value_text": "7.23%", "value_num": 7.23, "unit": "%",
         "note_zh": "2026-12-10；文中记载前一周 7.21%，一年前同期 6.22%"},
        {"article_id": "dem_02", "anchor": "6.51%", "label_zh": "15 年固定房贷", "value_text": "6.51%", "value_num": 6.51, "unit": "%",
         "note_zh": "2026-12-10；文中记载一年前为 5.54%"},
        {"article_id": "intel_9f7bdeb8549aab48", "anchor": "7.095%", "label_zh": "30 年常规固定房贷（Mortgage Research Center）", "value_text": "7.095%", "value_num": 7.095, "unit": "%",
         "note_zh": "2026-12-17；较一周前 -13bp"},
        {"article_id": "intel_9f7bdeb8549aab48", "anchor": "7.246%", "label_zh": "30 年大额 Jumbo 房贷", "value_text": "7.246%", "value_num": 7.246, "unit": "%",
         "note_zh": "2026-12-17；较一周前 -12bp"},
        {"article_id": "intel_9f7bdeb8549aab48", "anchor": "6.582%", "label_zh": "30 年 FHA 贷款", "value_text": "6.582%", "value_num": 6.582, "unit": "%",
         "note_zh": "2026-12-17；较一周前 -10bp"},
        {"article_id": "intel_9f7bdeb8549aab48", "anchor": "670", "label_zh": "每贷款 10 万美元的本息月供", "value_text": "接近 670 美元以上", "value_num": None, "unit": "",
         "note_zh": "按当前 30 年期常规利率计算，不含房产税与房屋保险"},
        {"article_id": "crs_afef59c26956", "anchor": "increased 30%", "label_zh": "联邦住房援助支出（过去二十年，通胀调整后）", "value_text": "+30%", "value_num": None, "unit": "",
         "note_zh": "CRS R49536：同期占联邦总支出的比重下降约 27%，租赁援助套数/券数减少约 4%"},
        {"article_id": "crs_5836cc42a72a", "anchor": "$167 million and $218 million", "label_zh": "非公民资格拟议规则的补贴成本估计", "value_text": "每年 +1.67 亿至 2.18 亿美元", "value_num": None, "unit": "",
         "note_zh": "CRS R49531 引 HUD 估计；合规成本估计为 1700 万至 3300 万美元"},
    ],
    "employment": [
        {"article_id": "dem_03", "anchor": "4.2%", "label_zh": "失业率：9 月 → 10 月 → 11 月", "value_text": "4.2% → 4.1% → 4.0%", "value_num": None, "unit": "",
         "note_zh": "BLS 住户调查；11 月失业人数减少 20 万至 686.8 万人"},
        {"article_id": "dem_03", "anchor": "61.8%", "label_zh": "劳动参与率", "value_text": "61.8%", "value_num": 61.8, "unit": "%", "note_zh": "11 月微降"},
        {"article_id": "dem_03", "anchor": "994", "label_zh": "康卡斯特 WARN 裁员", "value_text": "994 个岗位", "value_num": 994, "unit": "",
         "note_zh": "自 12 月 31 日起在四个州；公司表示将另行新增 1,100 余个不同技能结构的岗位"},
        {"article_id": "crs_0b689e9870a8", "anchor": "464", "label_zh": "失业补偿平均每周津贴（2025 财年估计）", "value_text": "464 美元", "value_num": 464, "unit": "",
         "note_zh": "CRS IF10336：平均每周申领 190 万件，平均领取 15.4 周，新增受益人 540 万"},
    ],
    "immigration": [
        {"article_id": "dem_01", "anchor": "508,000", "label_zh": "2026 全美人口净增", "value_text": "略低于 508,000 人", "value_num": 508, "unit": "",
         "note_zh": "Census Vintage 2026；截至 12 月 15 日人口钟约 343,068,922 人"},
        {"article_id": "dem_01", "anchor": "-59,737", "label_zh": "加州 2026 年净国际移民", "value_text": "-59,737 人", "value_num": -59737, "unit": "",
         "note_zh": "移民流入骤降与存量外流叠加"},
        {"article_id": "crs_1443b9bebd7c", "anchor": "2.7 million", "label_zh": "国际净移民：2024 → 2025", "value_text": "270 万 → 130 万", "value_num": None, "unit": "",
         "note_zh": "CRS IN12750 引人口普查局估计"},
        {"article_id": "crs_1443b9bebd7c", "anchor": "19.1%", "label_zh": "外国出生劳动者占劳动力比重（2025）", "value_text": "19.1%", "value_num": 19.1, "unit": "%", "note_zh": "CRS IN12750"},
    ],
    "welfare": [
        {"article_id": "crs_0143763fb3e8", "anchor": "$223 billion", "label_zh": "SSDI + SSI 联邦现金待遇（2025 估计）", "value_text": "约 2230 亿美元", "value_num": 223, "unit": "十亿美元",
         "note_zh": "平均约 1230 万残疾受益人及 90 万残疾工人的非残疾家属"},
        {"article_id": "crs_0143763fb3e8", "anchor": "71.2 million", "label_zh": "社会保障月度受益人（2026 年 5 月）", "value_text": "超过 7120 万人", "value_num": 71.2, "unit": "百万",
         "note_zh": "约 1.85 亿人（约 94% 的劳动者）在社保覆盖的岗位工作"},
        {"article_id": "crs_66b294c409b7", "anchor": "$39.6 billion", "label_zh": "州儿童福利机构支出（州 FY2024）", "value_text": "396 亿美元", "value_num": 39.6, "unit": "十亿美元",
         "note_zh": "约 60% 来自非联邦来源"},
        {"article_id": "crs_66b294c409b7", "anchor": "$10.1 billion", "label_zh": "Title IV-E 联邦支持（FY2026 估计）", "value_text": "101 亿美元", "value_num": 10.1, "unit": "十亿美元",
         "note_zh": "强制性、开放式、永久性授权"},
        {"article_id": "crs_6c628bcbe52b", "anchor": "25,560", "label_zh": "2027 年退休收入审查豁免额", "value_text": "25,560 美元", "value_num": 25560, "unit": "",
         "note_zh": "达到退休年龄当年适用较高门槛 67,920 美元"},
    ],
    "healthcare": [
        {"article_id": "crs_d2c3b953693a", "anchor": "almost $67 billion", "label_zh": "2023 纳税年度预付保费税收抵免", "value_text": "近 670 亿美元", "value_num": 67, "unit": "十亿美元",
         "note_zh": "约 960 万份税表显示收到预付抵免"},
        {"article_id": "crs_d2c3b953693a", "anchor": "nearly $60 billion", "label_zh": "2023 纳税年度实际申领的保费税收抵免", "value_text": "近 600 亿美元", "value_num": 60, "unit": "十亿美元",
         "note_zh": "约 890 万份税表，即实际符合资格的纳税家庭"},
        {"article_id": "crs_d2c3b953693a", "anchor": "4.3%", "label_zh": "2027 年收入为贫困线 150% 者的保费自付比例", "value_text": "4.3%", "value_num": 4.3, "unit": "%",
         "note_zh": "收入为贫困线 250% 者为 8.66%（基准计划）"},
    ],
    "education": [
        {"article_id": "crs_c68b9a4388ad", "anchor": "1.038", "label_zh": "公立中小学总收入（2024 财年）", "value_text": "1.038 万亿美元", "value_num": 1038, "unit": "十亿美元",
         "note_zh": "2002 财年为 4195 亿美元；大部分来自州和地方"},
        {"article_id": "crs_f55c8efdd5dc", "anchor": "289", "label_zh": "ESEA 各项目 2026 财年拨款", "value_text": "289 亿美元", "value_num": 28.9, "unit": "十亿美元", "note_zh": "CRS R45977"},
        {"article_id": "crs_a35445aa302b", "anchor": "156", "label_zh": "IDEA 2026 财年拨款（含补充拨款）", "value_text": "156 亿美元", "value_num": 15.6, "unit": "十亿美元",
         "note_zh": "约 95% 用于 B 部分；超过 800 万名 3 至 21 岁残疾儿童接受服务"},
        {"article_id": "crs_fd982ee91373", "anchor": "1.6", "label_zh": "联邦直接学生贷款未偿余额", "value_text": "1.6 万亿美元", "value_num": 1600, "unit": "十亿美元",
         "note_zh": "截至 2026 财年第三季度末，涉及 3830 万人；2027 财年预计新发放 836 亿美元"},
        {"article_id": "crs_32ac83538739", "anchor": "7,395", "label_zh": "2026-2027 学年最高佩尔助学金", "value_text": "7,395 美元", "value_num": 7395, "unit": "",
         "note_zh": "劳动力佩尔每年约支持 19 万名受助者，年度成本超过 3 亿美元"},
    ],
}


def _load_articles(conn: sqlite3.Connection) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT id, title, kind, content_form, published_at, guide_zh, full_text, source_name FROM articles"
    ).fetchall()
    return {r["id"]: dict(r) for r in rows}


def _facts_for(theme_id: str, articles: dict[str, dict]) -> list[dict]:
    out = []
    for f in SOCIAL_FACTS.get(theme_id, []):
        a = articles.get(f["article_id"])
        if not a:
            continue
        blob = (a.get("full_text") or "") + " " + (a.get("guide_zh") or "")
        if f["anchor"] not in blob:
            continue
        out.append({k: v for k, v in f.items() if k != "anchor"} | {
            "article_title": a.get("title"), "published_at": a.get("published_at"),
        })
    return out


def _cell_status(theme: dict, col: dict, indicators: dict[str, dict]) -> dict:
    evid = set(theme["evidence_indicator_ids"])
    ctx = set(theme["contextual_indicator_ids"])
    col_ids = [i for i in col["indicator_ids"] if i in indicators]
    evid_hit = [i for i in col_ids if i in evid]
    ctx_hit = [i for i in col_ids if i in ctx]

    def readings(ids: list[str]) -> list[dict]:
        out = []
        for i in ids:
            r = indicators[i]
            spark = _parse_spark(r.get("sparkline_json"))
            note = ""
            if i == "hy_oas" and spark and r.get("value_num") is not None and abs(spark[-1] - float(r["value_num"])) > 1e-9:
                note = f"序列末点 {_fmt(spark[-1], '%')}，与当前值不同"
            if i == "mortgage_30y":
                ya = _year_ago_from_delta(r.get("delta_text"))
                if ya is not None:
                    note = f"去年同期 {_fmt(ya, '%')}"
            out.append({
                "id": i,
                "short": SHORT_LABELS.get(i, r["label"]),
                "value_text": r.get("value_text"),
                "delta_text": r.get("delta_text"),
                "as_of": r.get("as_of"),
                "note_zh": note,
            })
        return out

    if col["id"] in theme.get("none_column_ids", []) and not evid_hit:
        return {"status": "none", "label_zh": "无存储依据", "note_zh": "该主题与此列指标在站内没有可并列的存证。",
                "indicator_ids": [], "readings": []}
    if evid_hit:
        return {"status": "evidence", "label_zh": "有存证联结",
                "note_zh": "主题页已挂接该指标，或指标自带社会侧文字对比/短序列。",
                "indicator_ids": evid_hit, "readings": readings(evid_hit)}
    if ctx_hit:
        return {"status": "contextual", "label_zh": "语境配对",
                "note_zh": "两侧数据都在站内，经济上可对照，但没有联合时间序列或相关系数。",
                "indicator_ids": ctx_hit, "readings": readings(ctx_hit)}
    return {"status": "none", "label_zh": "无存储依据", "note_zh": "未定义可展示的联结。", "indicator_ids": [], "readings": []}


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------
def _mortgage_chart(indicators: dict, nodes: list[dict], articles: dict) -> dict | None:
    m = indicators.get("mortgage_30y")
    if not m:
        return None
    spark = _parse_spark(m.get("sparkline_json"))
    unit = "%"
    year_ago = _year_ago_from_delta(m.get("delta_text"))
    recent = list(spark)
    separated = False
    if year_ago is not None and spark and abs(spark[0] - year_ago) < 1e-9:
        recent = spark[1:]
        separated = True

    # Stored dated readings (timeline nodes + stored dossiers) used only to label
    # points whose value is written with a date elsewhere on the site.
    dated: list[tuple[float, str, str]] = []
    for n in nodes:
        if n.get("timeline_id") != "fed_tightening_2026":
            continue
        for mm in re.finditer(r"([0-9]+\.[0-9]+)%", (n.get("title") or "")):
            dated.append((float(mm.group(1)), n.get("event_date") or "", "时间线：" + (n.get("title") or "")))
    pts = []
    for idx, v in enumerate(recent):
        label = "日期未存"
        src = ""
        for dv, dd, ds in dated:
            if abs(dv - v) < 1e-9:
                label, src = dd, ds
                break
        pts.append({"value": v, "label_zh": label, "dated": label != "日期未存", "source_zh": src,
                    "order": idx + 1})
    undated = sum(1 for p in pts if not p["dated"])
    cur = m.get("value_num")
    cur_in_path = cur is not None and any(abs(float(cur) - p["value"]) < 1e-9 for p in pts)
    bp = None
    if year_ago is not None and cur is not None:
        bp = round((float(cur) - year_ago) * 100)
    path_change_bp = round((pts[-1]["value"] - pts[0]["value"]) * 100) if len(pts) >= 2 else None
    return {
        "id": "mortgage_path",
        "title_zh": "30 年房贷：去年同期对照 与 近期路径（分开画）",
        "kind": "mortgage_split",
        "theme_ids": ["housing"],
        "unit": unit,
        "year_ago": ({"value": year_ago, "label_zh": "去年同期", "source_zh": "指标备注「" + str(m.get("delta_text")) + "」"}
                     if separated else None),
        "current": {"value": cur, "value_text": m.get("value_text"), "as_of": m.get("as_of"),
                    "label_zh": "站内当前值（" + str(m.get("source_name") or "") + "）", "in_path": cur_in_path},
        "year_gap_bp": bp,
        "recent_points": pts,
        "recent_change_bp": path_change_bp,
        "raw_sparkline": spark,
        "caveat_zh": (
            ("存储序列为 " + json.dumps(spark) + "。第一个数 " + _fmt(spark[0], "%") +
             " 与指标备注中的「去年同期」相同，是一年前的对照值，不是近期路径的上一个点，因此单独画成对照，不连进折线。"
             if separated else "存储序列按原样绘制。")
            + (f" 近期路径共 {len(pts)} 点，其中 {undated} 个点的日期站内没有保存，只按存储顺序排列。" if pts else "")
            + ("" if cur_in_path else f" 站内当前值 {m.get('value_text')}（{m.get('as_of')}，{m.get('source_name')}）不在近期路径的点里，单独标出。")
            + " 12 月 17 日的 7.095% 来自 Mortgage Research Center 口径，与房地美 PMMS 口径不同。"
        ),
    }


def _history_chart(indicators: dict, iid: str, nodes: list[dict], title: str, theme_ids: list[str]) -> dict | None:
    x = indicators.get(iid)
    if not x:
        return None
    spark = _parse_spark(x.get("sparkline_json"))
    cur = x.get("value_num")
    unit = _unit_of(x)
    # Treat rounding (24.6 vs 24.61) as the same reading.
    mismatch = bool(spark) and cur is not None and abs(float(cur) - spark[-1]) > max(0.0051, abs(float(cur)) * 0.002)
    explain = ""
    if mismatch:
        # look for a stored timeline node that dates the last sparkline value
        hit = None
        for n in nodes:
            txt = (n.get("title") or "") + " " + (n.get("detail") or "")
            if _fmt(spark[-1]) in txt and ("OAS" in txt or "利差" in txt or x["label"][:3] in txt):
                hit = n
                break
        explain = (
            f"存储历史序列的末点是 {_fmt(spark[-1], unit)}，而站内当前值是 {x.get('value_text')}（{x.get('as_of')}，{x.get('source_name')}）。"
        )
        if hit:
            explain += f" 站内时间线 {hit.get('event_date')} 的节点写着「{hit.get('detail')}」，说明 {_fmt(spark[-1], unit)} 是更早一天的读数。"
        explain += " 因此图上把历史序列和当前值分开标，不把序列末点当作最新读数。序列各点的日期站内没有逐点保存。"
    pts = [{"value": v, "label_zh": f"历史第 {i+1} 点", "order": i + 1} for i, v in enumerate(spark)]
    change = None
    if len(spark) >= 2:
        change = round(spark[-1] - spark[0], 3)
    return {
        "id": iid + "_history",
        "title_zh": title,
        "kind": "history_vs_current",
        "theme_ids": theme_ids,
        "unit": unit,
        "indicator_id": iid,
        "label": x["label"],
        "points": pts,
        "history_change": change,
        "current": {"value": cur, "value_text": x.get("value_text"), "as_of": x.get("as_of"),
                    "source_name": x.get("source_name"), "mismatch": mismatch},
        "delta_text": x.get("delta_text"),
        "caveat_zh": (explain if mismatch else
                      f"存储历史序列 {len(spark)} 点，末点与站内当前值一致或接近；各点日期站内没有逐点保存。")
        + (f" 指标备注：{x.get('delta_text')}。" if x.get("delta_text") else ""),
    }


def _facts_chart(cid: str, title: str, facts: list[dict], theme_ids: list[str], caveat: str) -> dict | None:
    if not facts:
        return None
    return {"id": cid, "title_zh": title, "kind": "fact_bars", "theme_ids": theme_ids,
            "facts": facts, "caveat_zh": caveat}


def _build_charts(indicators: dict, nodes: list[dict], articles: dict, facts: dict[str, list[dict]],
                  theme_id: str, chart_ids: list[str]) -> list[dict]:
    charts: list[dict] = []
    for cid in chart_ids:
        c = None
        if cid == "mortgage_path":
            c = _mortgage_chart(indicators, nodes, articles)
        elif cid == "mortgage_vs_treasury":
            m, t10, t30 = indicators.get("mortgage_30y"), indicators.get("ust_10y"), indicators.get("ust_30y")
            if m and t10:
                bars = [{"id": "mortgage_30y", "label": "30Y 房贷", "value_num": m.get("value_num"), "value_text": m.get("value_text"), "as_of": m.get("as_of")}]
                ya = _year_ago_from_delta(m.get("delta_text"))
                if ya is not None:
                    bars.append({"id": "mortgage_year_ago", "label": "30Y 房贷·去年同期", "value_num": ya, "value_text": _fmt(ya, "%"), "as_of": "去年同期", "ghost": True})
                bars.append({"id": "ust_10y", "label": "10Y 国债", "value_num": t10.get("value_num"), "value_text": t10.get("value_text"), "as_of": t10.get("as_of")})
                if t30:
                    bars.append({"id": "ust_30y", "label": "30Y 国债", "value_num": t30.get("value_num"), "value_text": t30.get("value_text"), "as_of": t30.get("as_of")})
                gaps = {}
                if m.get("value_num") is not None:
                    gaps["vs_10y_bp"] = round((float(m["value_num"]) - float(t10["value_num"])) * 100)
                    if t30 and t30.get("value_num") is not None:
                        gaps["vs_30y_bp"] = round((float(m["value_num"]) - float(t30["value_num"])) * 100)
                as_ofs = {b["as_of"] for b in bars if b.get("as_of") and b["as_of"] != "去年同期"}
                c = {"id": cid, "title_zh": "房贷与国债收益率：当前水平对照", "kind": "level_bars", "theme_ids": ["housing"],
                     "bars": bars, "gaps": gaps,
                     "caveat_zh": "不同指标的当前水平并排，不是利差时间序列。"
                     + (f" 日期：{' / '.join(sorted(as_ofs))}。" if as_ofs else "")
                     + (" 日期不完全相同，水平差只作示意。" if len(as_ofs) > 1 else "")}
        elif cid == "housing_timeline":
            items = []
            for n in nodes:
                if n.get("timeline_id") == "fed_tightening_2026":
                    items.append({"event_date": n.get("event_date"), "title": n.get("title"), "detail": n.get("detail")})
            if items:
                c = {"id": cid, "title_zh": "站内时间线：紧缩、房贷与信用", "kind": "timeline_strip", "theme_ids": ["housing"],
                     "items": items, "caveat_zh": "节点文字按站内原文列出；节点之间的日期不等于指标序列各点的日期。"}
        elif cid == "fed_path_context":
            cards = [_ind_brief(indicators[i]) for i in ("fed_target", "kalshi_jan27", "fed_dot_2027") if i in indicators]
            if cards:
                c = {"id": cid, "title_zh": "政策利率与加息概率（融资成本背景）", "kind": "policy_cards",
                     "theme_ids": ["housing", "employment"], "cards": cards,
                     "caveat_zh": "联邦基金为区间文本；Kalshi 与点阵图为单点概率/中位数，站内没有历史折线。"}
        elif cid == "labor_snapshot":
            u = indicators.get("unemp_nov26")
            if u:
                months = []
                a = articles.get("dem_03")
                txt = (a or {}).get("full_text") or ""
                mm = re.search(r"11 月全美失业率为 ([0-9.]+)%（较 10 月的 ([0-9.]+)% 和 9 月的 ([0-9.]+)%", txt)
                if mm:
                    months = [{"label_zh": "9 月", "value": float(mm.group(3))},
                              {"label_zh": "10 月", "value": float(mm.group(2))},
                              {"label_zh": "11 月", "value": float(mm.group(1))}]
                c = {"id": cid, "title_zh": "失业率：站内文字记载的三个月", "kind": "labor_months", "theme_ids": ["employment"],
                     "point": _ind_brief(u), "months": months,
                     "caveat_zh": ("9 月与 10 月数值来自站内就业专题正文的文字记载，不是另存的月度序列。" if months
                                   else "失业率只有当前值与文字环比，无法画多期折线。")}
        elif cid == "credit_stress_path":
            subs = []
            hy = _history_chart(indicators, "hy_oas", nodes, "高收益债利差（HY OAS）：存储历史与当前值", ["employment", "housing"])
            vix = _history_chart(indicators, "vix", nodes, "VIX 波动率：存储历史与当前值", ["employment"])
            subs = [s for s in (hy, vix) if s]
            if subs:
                c = {"id": cid, "title_zh": "信用利差与波动率", "kind": "history_group", "theme_ids": ["employment", "housing"],
                     "charts": subs,
                     "caveat_zh": "HY OAS 与 VIX 各有短序列，可看存储历史的方向；它们与失业率没有对齐的共同时间轴，不能叠成因果图。"}
        elif cid == "labor_supply_facts":
            fl = [f for f in facts.get("immigration", []) if f["article_id"] == "crs_1443b9bebd7c"]
            a = articles.get("crs_1443b9bebd7c")
            g = (a or {}).get("guide_zh") or ""
            extra = []
            mm = re.search(r"1 月的 (-?[0-9.]+)% 降至 9 月的 (-?[0-9.]+)%", g)
            if mm:
                extra.append({"label_zh": "劳动力 12 个月增长率", "value_text": f"1 月 {mm.group(1)}% → 9 月 {mm.group(2)}%", "note_zh": "CRS IN12750 引 BLS；报告称可能部分源于 2026 年数据技术调整"})
            mm = re.search(r"每月约 ([0-9.]+) 万人.*?降至 ([0-9.]+) 万人、2026 年少于 ([0-9.]+) 万人", g)
            if mm:
                extra.append({"label_zh": "「盈亏平衡」就业增长（美联储研究）", "value_text": f"2023-2024 约 {mm.group(1)} 万/月 → 2025 年 {mm.group(2)} 万 → 2026 年少于 {mm.group(3)} 万", "note_zh": "因此就业增长偏低不一定意味着就业市场走弱"})
            mm = re.search(r"低 ([0-9.]+) 个百分点.*?低 ([0-9.]+) 个百分点", g)
            if mm:
                extra.append({"label_zh": "CBO：未来十年潜在 GDP 增速", "value_text": f"比 1950-2025 年平均低 {mm.group(1)} 个百分点", "note_zh": f"主要因为潜在劳动力增速预计每年低 {mm.group(2)} 个百分点"})
            rows = [{"label_zh": f["label_zh"], "value_text": f["value_text"], "note_zh": f["note_zh"]} for f in fl] + extra
            if rows:
                c = {"id": cid, "title_zh": "劳动力供给放缓：站内报告记载的数字", "kind": "fact_list",
                     "theme_ids": ["employment", "immigration"], "rows": rows,
                     "caveat_zh": "来源：CRS IN12750《A Slowdown in U.S. Labor Supply Growth》（2026-10-30）的中文导读。"}
        elif cid == "risk_assets_day":
            bars = []
            for iid in ("sp500", "nasdaq", "dow", "russell2000"):
                x = indicators.get(iid)
                if x:
                    bars.append({"id": iid, "label": x["label"], "value_text": x.get("value_text"), "delta_text": x.get("delta_text"), "as_of": x.get("as_of")})
            if bars:
                c = {"id": cid, "title_zh": "股指：当前点位与当日涨跌", "kind": "delta_rows", "theme_ids": ["employment"],
                     "rows": bars, "caveat_zh": "站内股指没有保存历史序列，只有当前点位和当日涨跌文字；罗素 2000 的日期与其他三者不同。"}
        elif cid == "population_facts":
            fl = [{"label_zh": f["label_zh"], "value_text": f["value_text"], "note_zh": f["note_zh"]} for f in facts.get("immigration", [])]
            if fl:
                c = {"id": cid, "title_zh": "人口与移民：站内记载的数字", "kind": "fact_list",
                     "theme_ids": ["immigration", "education"], "rows": fl,
                     "caveat_zh": "人口增量为年度估算；站内没有保存此前年份的全国增量，也没有州级住房或工资的对应序列。"}
        elif cid == "_population_facts_unused":
            fl = facts.get("immigration", [])
            c = _facts_chart(cid, "人口与移民：站内记载的数字", fl, ["immigration", "education"],
                             "人口增量为年度估算；站内没有保存此前年份的全国增量，也没有州级住房或工资的对应序列。")
        elif cid == "fiscal_stack":
            items = []
            for iid, label in [("us_gross_debt", "联邦总债务"), ("fy26_deficit", "FY26 赤字"), ("net_interest", "净利息支出")]:
                x = indicators.get(iid)
                if x:
                    items.append({"id": iid, "label": label, "value_text": x.get("value_text"), "value_num": x.get("value_num"),
                                  "delta_text": x.get("delta_text"), "as_of": x.get("as_of")})
            if items:
                c = {"id": cid, "title_zh": "财政背景：债务 / 赤字 / 利息", "kind": "fiscal_stack",
                     "theme_ids": ["welfare", "healthcare", "immigration", "education"], "items": items,
                     "caveat_zh": "均为存量或年度规模描述，不是日频行情；用于理解长期利率的财政背景。"}
        elif cid == "fed_balance_path":
            c = _history_chart(indicators, "fed_walcl", nodes, "美联储资产负债表：存储历史与当前值", ["welfare"])
        elif cid == "welfare_funding":
            c = _facts_chart(cid, "福利项目规模：站内报告记载的金额", [f for f in facts.get("welfare", []) if f.get("unit") == "十亿美元"], ["welfare"],
                             "金额来自各篇 CRS 报告正文或中文导读，年份口径不同，只作规模参照，不相加。")
        elif cid == "healthcare_funding":
            c = _facts_chart(cid, "医疗补贴规模：站内报告记载的金额", [f for f in facts.get("healthcare", []) if f.get("unit") == "十亿美元"], ["healthcare"],
                             "来源：CRS R44425 正文（2023 纳税年度数据）。站内没有医保保费或医疗板块行情指标。")
        elif cid == "education_funding":
            fl = [f for f in facts.get("education", []) if f.get("value_num") and f["article_id"] != "crs_32ac83538739"]
            c = _facts_chart(cid, "教育资金规模：站内报告记载的金额（十亿美元）", fl, ["education"],
                             "口径不同：公立学校总收入为 2024 财年，ESEA 与 IDEA 为 2026 财年拨款，学生贷款为未偿余额。只作规模参照。")
        elif cid == "student_loan_default":
            a = articles.get("crs_a2721991676e")
            g = (a or {}).get("guide_zh") or ""
            mm = re.search(r"违约率从 2025 财年第三季度的 ([0-9.]+)%（([0-9]+) 万借款人）升至下一季度的 ([0-9.]+)%（([0-9]+) 万）", g)
            if mm:
                c = {"id": cid, "title_zh": "联邦学生贷款违约率：相邻两个季度", "kind": "two_step", "theme_ids": ["education"],
                     "steps": [
                         {"label_zh": "2025 财年第三季度", "value": float(mm.group(1)), "value_text": mm.group(1) + "%", "note_zh": mm.group(2) + " 万借款人"},
                         {"label_zh": "下一季度", "value": float(mm.group(3)), "value_text": mm.group(3) + "%", "note_zh": mm.group(4) + " 万借款人"},
                     ],
                     "caveat_zh": "来源：CRS IF13335 中文导读。报告称学生贷款逾期可使信用分下降超过 150 分；站内没有对应的消费信贷利差序列。"}
        if c:
            charts.append(c)
    if theme_id:
        charts = [c for c in charts if theme_id in c.get("theme_ids", [])]
    return charts


def _yield_curve(indicators: dict) -> dict | None:
    ids = ["ust_1y", "ust_2y", "ust_5y", "ust_10y", "ust_30y"]
    pts = []
    for iid in ids:
        x = indicators.get(iid)
        if not x or x.get("value_num") is None:
            continue
        pts.append({"id": iid, "label": iid.replace("ust_", "").upper(), "value_num": x["value_num"],
                    "value_text": x.get("value_text"), "as_of": x.get("as_of")})
    if len(pts) < 3:
        return None
    as_ofs = {p["as_of"] for p in pts if p.get("as_of")}
    return {"id": "yield_curve", "title_zh": "美债收益率曲线（当前）", "kind": "yield_curve", "points": pts,
            "caveat_zh": "曲线由站内各期限当前值连成。" + (f" 日期：{' / '.join(sorted(as_ofs))}。" if as_ofs else "")}


# ---------------------------------------------------------------------------
# Demonstration text — built from stored values at generation time.
# ---------------------------------------------------------------------------
def _v(indicators: dict, iid: str, field: str = "value_text") -> str:
    x = indicators.get(iid) or {}
    return str(x.get(field) or "—")


def _demo_sections(theme_id: str, ind: dict, facts: dict, nodes: list[dict], charts: list[dict]) -> list[dict]:
    F = {f["label_zh"]: f for fl in facts.values() for f in fl}
    tl = {n.get("event_date") + "|" + (n.get("title") or "")[:6]: n for n in nodes if n.get("timeline_id") == "fed_tightening_2026"}
    mchart = next((c for c in charts if c["id"] == "mortgage_path"), None)
    secs: list[dict] = []

    def S(title, paras):
        secs.append({"title_zh": title, "paragraphs_zh": [p for p in paras if p]})

    if theme_id == "housing":
        recent = (mchart or {}).get("recent_points") or []
        path_txt = " → ".join(_fmt(p["value"], "%") for p in recent)
        S("一、站内记下的社会变化", [
            f"住房主题在站内有两类记录。一类是价格记录：站内指标「{_v(ind,'mortgage_30y','label')}」为 {_v(ind,'mortgage_30y')}（{_v(ind,'mortgage_30y','source_name')}，{_v(ind,'mortgage_30y','as_of')}），备注「{_v(ind,'mortgage_30y','delta_text')}」。站内专题《30 年固定房贷利率 7.23%》还记载前一周为 7.21%、15 年期为 6.51%（一年前 5.54%），并写道高利率「加剧有房与无房代际分层」。",
            "另一类是 12 月 17 日专题《全美中产账本切片》：Mortgage Research Center 口径下，30 年期常规固定房贷均值 7.095%（较一周前 -13bp），大额 Jumbo 7.246%，FHA 6.582%，VA 6.650%，USDA 6.996%。文中估算，按当前 30 年期常规利率，每贷款 10 万美元的本息月供接近 670 美元以上（不含房产税与房屋保险），并记载不少二手房库存积压地区的卖方主动提供利率买断补贴或成交折扣。",
            "制度层面，CRS《Overview of Federal Housing Assistance》（2026-12-14）记载，过去二十年联邦住房援助支出按通胀调整后增加 30%，但占联邦总支出的比重下降约 27%，租赁援助套数/券数减少约 4%。CRS《Noncitizen Eligibility for Federal Housing Programs》（2026-12-15）记载，HUD 估计拟议规则的补贴成本每年增加 1.67 亿至 2.18 亿美元。州对照表中的分州住房数据目前全部暂缺，本页不补造。",
        ])
        S("二、旁边摆着哪些市场数字", [
            f"利率政策：联邦基金利率区间 {_v(ind,'fed_target')}（{_v(ind,'fed_target','as_of')}，备注「{_v(ind,'fed_target','delta_text')}」）；Kalshi 对 1 月 27 日加息 25bp 的定价 {_v(ind,'kalshi_jan27')}（{_v(ind,'kalshi_jan27','as_of')}，备注「{_v(ind,'kalshi_jan27','delta_text')}」）；2027 年点阵图中位数 {_v(ind,'fed_dot_2027')}（备注「{_v(ind,'fed_dot_2027','delta_text')}」）。",
            f"国债：2Y {_v(ind,'ust_2y')}（{_v(ind,'ust_2y','delta_text')}），10Y {_v(ind,'ust_10y')}（{_v(ind,'ust_10y','delta_text')}），30Y {_v(ind,'ust_30y')}（{_v(ind,'ust_30y','delta_text')}），日期均为 {_v(ind,'ust_10y','as_of')}。信用：HY OAS 当前值 {_v(ind,'hy_oas')}（{_v(ind,'hy_oas','as_of')}）。股指：标普 500 {_v(ind,'sp500')}，当日 {_v(ind,'sp500','delta_text')}（{_v(ind,'sp500','as_of')}）。",
        ])
        S("三、这些数字在站内记录里怎么动", [
            (f"房贷的存储序列是 {json.dumps((mchart or {}).get('raw_sparkline'))}。其中第一个数 6.22 是「去年同期」，不是近期的上一个点；把它画成折线起点，会把一年的差距误看成最近的一次跳升。拆开以后：与去年同期相比，当前值高出约 {(mchart or {}).get('year_gap_bp')} 个基点；近期路径 {path_txt} 则是从高位小幅回落，首末相差约 {abs((mchart or {}).get('recent_change_bp') or 0)} 个基点。近期路径中除末点（时间线记为 2026-12-17）外，其余各点的日期站内没有保存。"
             if mchart else ""),
            f"时间线给出了带日期的背景：2026-08-18 联邦总债务突破 40 万亿美元；2026-12-09 FOMC 一致加息 25bp 至 4.00%–4.25%，点阵图把 2027 年中位数上调至 4.6%；2026-12-10 房贷 7.23%；2026-12-15 记录「全美房贷连续 4 日微调（约 7.14%）」；2026-12-17 记录 30 年期房贷均值小幅回落至 7.095%。站内当前值 7.23% 的日期是 12 月 10 日，而序列末点 7.095% 对应 12 月 17 日的另一口径，两者不能当成同一个读数的前后变化。",
            f"国债一侧只有文字变化：2Y 与 30Y 的备注都写「较 12/10」回落或微降。房贷当前值 {_v(ind,'mortgage_30y')} 与 10Y {_v(ind,'ust_10y')} 的水平差可以并排看到，但两者日期不同（{_v(ind,'mortgage_30y','as_of')} 与 {_v(ind,'ust_10y','as_of')}），只能作示意。",
        ])
        S("四、为什么这对积累投资与变现知识有意义", [
            "住房是居民资产负债表里最大的一项，房贷利率同时影响三件事：买房家庭的月供、已有低息贷款家庭是否愿意换房，以及卖方为促成交易付出的折扣。站内专题把这写成「换房阶梯」被冻结、卖方提供利率买断。对做知识积累的人来说，这意味着房贷利率是连接利率政策、居民消费能力和房地产相关收入的一个可反复核对的读数。",
            "把去年同期对照和近期路径分开，价值在于区分两种不同的信息：一年尺度上融资成本抬高了一个台阶，这决定了购房能力和成交活跃度的背景；近期几周的小幅回落，则说明高位内部仍有波动。把两者混成一条线，会让人误判变化发生的时间。",
            "站内同时存了政策利率、加息概率、点阵图和国债收益率，它们是理解房贷定价背景的材料。本站没有把它们与房贷做同步回归，所以这里展示的是「同一时期各自的位置」，而不是证明谁导致了谁。",
        ])
        S("五、接下来继续记录什么", [
            "每次更新记下：房贷当前值及其口径（房地美 PMMS 或 Mortgage Research Center）、去年同期值、10Y/30Y 国债、Kalshi 加息概率和点阵图中位数；把同一口径的读数按日期追加，逐步形成真正带日期的近期序列。",
            "同时留意站内是否出现成交量、库存、租金或分州房价数据。州对照表的住房栏目前暂缺，补上以后才能看不同州的分化。本页只列观察项，不构成买卖指令。",
        ])
    elif theme_id == "employment":
        S("一、站内记下的社会变化", [
            f"站内指标「{_v(ind,'unemp_nov26','label')}」为 {_v(ind,'unemp_nov26')}（{_v(ind,'unemp_nov26','source_name')}，{_v(ind,'unemp_nov26','as_of')}），备注「{_v(ind,'unemp_nov26','delta_text')}」。就业专题正文记载：9 月 4.2%、10 月 4.1%、11 月 4.0%，11 月失业人数减少 20 万至 686.8 万人，短期失业人数下降 25.3 万至 191.7 万人。",
            "同一篇专题记载微观层面的分化：康卡斯特按多州 WARN 备案自 12 月 31 日起在四个州裁减 994 个岗位，公开原因指向压扁管理层级并在客服体系扩大部署 AI 智能体，同时表示将另行新增 1,100 余个不同技能结构的岗位。专题把这概括为结构性重置，而不是全面衰退式失速。正文还注明，11 月非农净增 -6,000 人未在抓取的摘要中直接列出，属于待核验口径。",
            "制度背景：CRS《The Fundamentals of Unemployment Compensation》记载 2025 财年估计平均每周申领 190 万件、平均每周津贴 464 美元、平均领取 15.4 周；CRS《A Slowdown in U.S. Labor Supply Growth》记载劳动力供给增长放缓。",
        ])
        S("二、旁边摆着哪些市场数字", [
            f"信用与波动：HY OAS 当前值 {_v(ind,'hy_oas')}（{_v(ind,'hy_oas','as_of')}），存储历史序列 {json.dumps(_parse_spark((ind.get('hy_oas') or {}).get('sparkline_json')))}；VIX {_v(ind,'vix')}（{_v(ind,'vix','as_of')}），备注「{_v(ind,'vix','delta_text')}」，存储序列 {json.dumps(_parse_spark((ind.get('vix') or {}).get('sparkline_json')))}。",
            f"利率：联邦基金 {_v(ind,'fed_target')}；2Y 美债 {_v(ind,'ust_2y')}（{_v(ind,'ust_2y','delta_text')}）。股指：标普 500 {_v(ind,'sp500')}（{_v(ind,'sp500','delta_text')}）、纳指 {_v(ind,'nasdaq')}（{_v(ind,'nasdaq','delta_text')}）、道指 {_v(ind,'dow')}（{_v(ind,'dow','delta_text')}），日期 {_v(ind,'sp500','as_of')}。",
        ])
        S("三、这些数字在站内记录里怎么动", [
            "失业率在专题记载的三个月里逐月小降：4.2% → 4.1% → 4.0%。这是文字记载，不是另存的月度序列。",
            f"HY OAS 的存储历史从 3.28 逐步升到末点 3.91，但站内当前值是 {_v(ind,'hy_oas')}（{_v(ind,'hy_oas','as_of')}）。时间线 12 月 17 日的节点写「高收益债 OAS 走阔至 3.91% (12/15)」，说明 3.91 是 12 月 15 日的读数。所以历史序列显示此前在走阔，而最新存下的当前值低于序列末点；图上两者分开标。",
            "VIX 存储序列从 17.8 升到 24.6，与当前值 24.61 基本一致，方向是上行；备注另记 12/17 盘中约 23.6。股指只有当日涨跌，没有历史序列，不能据此描述趋势。",
        ])
        S("四、为什么这对积累投资与变现知识有意义", [
            "就业数据决定居民收入和消费能力，也是利率政策判断的核心输入。站内记录显示总量失业率在低位小降，但劳动力供给本身在放缓：CRS 引人口普查局估计国际净移民从 2024 年峰值 270 万降至 2025 年 130 万，并引美联储研究称「盈亏平衡」就业增长在 2026 年少于每月 1 万人。这意味着同样的就业增长数字，在劳动力供给不同的时期含义不同。",
            "信用利差和波动率是市场对风险的定价。把它们和就业放在同一屏，是为了积累「社会侧读数」与「市场侧定价」各自的变化记录。当前站内两类信号的方向并不一致：失业率小降，VIX 存储序列上行，HY OAS 历史走阔但最新值回落。这本身就是值得记录的分歧，而不是可以合并成一个结论的信号。",
            "结构性裁员记录（如康卡斯特）提示，总量平稳之下行业与岗位结构可能在变。对关注变现的人，这类记录有助于识别哪些行业的人力成本和技能需求在变化，但站内只有个案，不能外推为行业趋势。",
        ])
        S("五、接下来继续记录什么", [
            "每月记录失业率、参与率、失业人数，并尽量保存非农就业的可核验数值；同时记录 HY OAS 与 VIX 的当前值和日期，注意区分序列末点与当前值。",
            "记录新的 WARN 裁员备案和 CRS 关于劳动力供给的更新。站内目前没有工资增速、职位空缺或消费者支出的指标，补上后才能把就业与消费、企业收入连起来。",
        ])
    elif theme_id == "immigration":
        S("一、站内记下的社会变化", [
            f"站内指标「{_v(ind,'us_pop_growth','label')}」为 {_v(ind,'us_pop_growth')}（{_v(ind,'us_pop_growth','as_of')}），备注「{_v(ind,'us_pop_growth','delta_text')}」。专题《Census 2026 报告解读》记载，2026 年全美总人口净增略低于 508,000 人，截至 12 月 15 日人口钟约 343,068,922 人；加州 2026 年净国际移民为 -59,737 人；佛罗里达与得克萨斯人口分别为 2,346 万与 3,171 万。",
            "CRS 简报记载遣返之外的离境方式（自愿离境、自愿返回），以及第三国遣返协议：第二届特朗普政府已与三十多个国家达成此类协议。CRS 住房报告记载非公民获得联邦住房项目资格的行政变化。",
        ])
        S("二、旁边摆着哪些市场数字", [
            f"财政：联邦总债务 {_v(ind,'us_gross_debt')}（{_v(ind,'us_gross_debt','delta_text')}），FY26 赤字 {_v(ind,'fy26_deficit')}（{_v(ind,'fy26_deficit','delta_text')}），净利息 {_v(ind,'net_interest')}（{_v(ind,'net_interest','delta_text')}）。就业：11 月失业率 {_v(ind,'unemp_nov26')}。",
            "站内没有与移民直接对应的风险资产或信用利差依据，矩阵中这两格留空。",
        ])
        S("三、这些数字在站内记录里怎么动", [
            "人口与移民没有存下此前年份的全国增量，导读也写明「站内没有保存此前年份的具体增量」。CRS IN12750 提供了一个可比点：国际净移民从 2024 年峰值 270 万人降至 2025 年 130 万人。",
            "财政数字是规模描述：债务在 2026-08-18 突破 40 万亿美元，净利息史上首次破万亿、同比 +8%。它们没有与人口数据对齐的时间序列。",
        ])
        S("四、为什么这对积累投资与变现知识有意义", [
            "人口增量决定劳动力供给、住房需求和消费人口的长期底座。站内专题提出两层含义：一是劳动力供给池不再大幅扩容，有助于解释经济放缓时失业率仍在 4.0% 低位；二是建筑、医疗护理与造船等劳动密集型行业的工资粘性。这是站内作者的解读，本页照录为待验证的观点，而不是已证明的关系。",
            "CRS 引国会预算办公室预测，未来十年潜在 GDP 增速将比 1950-2025 年平均水平低 1.2 个百分点，主要因为潜在劳动力增速预计每年低 1 个百分点。对长期投资判断来说，潜在增速是估值和利率中枢讨论的背景变量，值得和财政利息支出一起长期记录。",
            "州际差异（加州净国际移民为负，佛州、得州规模居前）提示，人口变化对地方住房、劳动力和税基的影响可能分化。站内州对照表已有人口与趋势备注，可以作为按州积累的起点。",
        ])
        S("五、接下来继续记录什么", [
            "每年记录人口增量、国际净移民和主要州的净迁移；记录失业率与劳动力增长率，观察劳动力供给放缓是否延续。",
            "记录净利息与赤字规模，观察长期财政背景。不要把「移民低位」直接读成某一资产的涨跌信号。",
        ])
    elif theme_id == "welfare":
        S("一、站内记下的社会变化", [
            "福利主题以 CRS 报告全文为主。SSDI 与 SSI 报告记载：2025 年两者合计支付约 2230 亿美元联邦现金待遇，平均约 1230 万残疾受益人；2026 年 5 月社会保障向超过 7120 万受益人支付月度待遇。",
            "儿童福利简报记载：州儿童福利机构在州 FY2024 支出 396 亿美元，约 60% 来自非联邦来源；FY2026 联邦 Title IV-E 支持估计 101 亿美元；2025 财年约 17.5 万名儿童进入寄养。退休收入审查简报记载 2027 年豁免额 25,560 美元。学校餐营养标准拟议规则于 2026 年 12 月 4 日发布，评论期 60 天。",
        ])
        S("二、旁边摆着哪些市场数字", [
            f"财政：联邦总债务 {_v(ind,'us_gross_debt')}，FY26 赤字 {_v(ind,'fy26_deficit')}，净利息 {_v(ind,'net_interest')}（{_v(ind,'net_interest','delta_text')}）。流动性：美联储资产负债表 {_v(ind,'fed_walcl')}（{_v(ind,'fed_walcl','as_of')}）。利率：10Y 美债 {_v(ind,'ust_10y')}。",
        ])
        S("三、这些数字在站内记录里怎么动", [
            f"美联储资产负债表的存储序列为 {json.dumps(_parse_spark((ind.get('fed_walcl') or {}).get('sparkline_json')))}，逐点下降，当前值 {_v(ind,'fed_walcl')}。序列各点日期未逐点保存。",
            "福利项目金额来自不同年份口径的报告，站内没有它们的逐年序列，因此只能看规模，不能看变化速度。",
        ])
        S("四、为什么这对积累投资与变现知识有意义", [
            "福利与社会保障是联邦支出中规模最大的长期承诺之一，而净利息是与之竞争财政空间的项目。把福利项目规模和净利息、赤字放在一起，是为了记录「财政约束」这个长期背景：利息支出上升时，各类支出之间的分配更容易成为政策议题。",
            "福利规则变化也直接影响家庭现金流，例如退休收入审查的豁免额、学生贷款之外的收入支持。对关注消费的人，这些是理解低收入和退休家庭可支配收入的制度材料。",
            "站内没有福利支出与债券市场的联合序列，因此这里的联系是财政语境上的并列，不是量化关系。",
        ])
        S("五、接下来继续记录什么", [
            "记录净利息、赤字和总债务的更新；记录社会保障信托基金、SSDI/SSI 的年度报告数据；记录学校餐和儿童福利规则的最终版本。",
            "如果以后接入福利支出的年度序列，再比较它与利息支出的相对变化。",
        ])
    elif theme_id == "healthcare":
        S("一、站内记下的社会变化", [
            "医疗主题目前有三篇 CRS 报告全文。保费税收抵免报告记载：2023 纳税年度约 960 万份税表显示收到预付抵免，合计近 670 亿美元；约 890 万份税表实际申领近 600 亿美元。报告还给出 2027 年的自付比例示例：收入为贫困线 150% 的个人需将收入的 4.3% 用于基准计划保费，250% 者为 8.66%。",
            "另两篇分别汇集 Medicaid 参保数据来源，以及帮助老年人和残障人士获得医疗与长期服务的资源。Medicaid 参保人数本身没有存入站内指标。",
        ])
        S("二、旁边摆着哪些市场数字", [
            f"只能并列财政背景：FY26 赤字 {_v(ind,'fy26_deficit')}（{_v(ind,'fy26_deficit','delta_text')}），联邦总债务 {_v(ind,'us_gross_debt')}，净利息 {_v(ind,'net_interest')}。站内没有医保保费、医院成本或医疗板块股价指标，矩阵中其余格子留空。",
        ])
        S("三、这些数字在站内记录里怎么动", [
            "报告给出的是 2023 纳税年度的抵免金额，站内没有其他年度的同一数据，无法描述补贴规模的变化。财政数字同样是当期规模。",
        ])
        S("四、为什么这对积累投资与变现知识有意义", [
            "保费税收抵免决定了在交易平台投保家庭的实际保费负担，也是联邦医疗补贴支出的一部分。报告中的自付比例表说明，收入相对贫困线的位置直接决定家庭要承担的保费比例；抵免规则变化会改变这部分家庭的可支配资金。",
            "把近 670 亿美元的预付抵免与约 2 万亿美元的 FY26 赤字放在同一屏，可以看到医疗补贴在联邦财政中的量级，但两者年份和口径不同，不能直接相除得出结论。",
            "对积累知识而言，当前价值是建立医疗政策与财政之间的档案：规则、资格、金额和日期。医疗行业的市场数据需要以后补充。",
        ])
        S("五、接下来继续记录什么", [
            "记录保费税收抵免规则在 2027 年及以后的变化、Medicaid 参保数据，以及赤字中医疗相关支出的口径。",
            "若接入医疗板块或保险公司的市场数据，再把政策变化与市场读数并列。",
        ])
    elif theme_id == "education":
        S("一、站内记下的社会变化", [
            "教育主题有八篇公开报告。资金规模：公立中小学总收入 2024 财年为 1.038 万亿美元，大部分来自州和地方，联邦资金全国平均一般不到年收入的 10%；ESEA 各项目 2026 财年拨款合计 289 亿美元；IDEA 2026 财年拨款 156 亿美元。",
            "学生贷款：联邦直接贷款截至 2026 财年第三季度末未偿余额 1.6 万亿美元，涉及 3830 万人；违约率从 2025 财年第三季度的 12%（530 万借款人）升至下一季度的 19%（880 万）。拨款节奏：2025 财年部分提前拨款未在 7 月 1 日拨出，此后《2026 年综合拨款法》要求可供使用之日即拨付。劳动力佩尔助学金 2026 年 7 月 1 日生效，最高佩尔 7,395 美元。",
        ])
        S("二、旁边摆着哪些市场数字", [
            f"可并列的背景：FY26 赤字 {_v(ind,'fy26_deficit')}，联邦总债务 {_v(ind,'us_gross_debt')}，人口增量 {_v(ind,'us_pop_growth')}。站内没有学费、学生贷款利率或州教育预算的行情指标。",
        ])
        S("三、这些数字在站内记录里怎么动", [
            "公立学校总收入从 2002 财年 4195 亿美元增至 2024 财年 1.038 万亿美元（名义值），这是报告记载的长期变化。学生贷款违约率在相邻两个季度从 12% 升至 19%，是站内教育材料中最明确的短期恶化记录。",
        ])
        S("四、为什么这对积累投资与变现知识有意义", [
            "学生贷款违约会影响借款人的信用记录：报告称逾期可使信用分下降超过 150 分，负面信息还可能进入住房部门的 CAIVRS 数据库。信用受损会影响借款人获得车贷、房贷和消费信贷的能力，因此学生贷款违约是观察居民消费信用的一个窗口。站内没有对应的消费信贷数据，这里只记录这个机制。",
            "教育资金主要来自州和地方，联邦拨款节奏的变化会影响学区和相关服务商的现金流时间。人口增量放缓则是长期入学人数的背景。",
            "劳动力佩尔把资助扩展到短期职业培训，并要求结业后就业率等质量标准，这与劳动力供给放缓的背景相关，可作为技能培训政策和劳动力供给之间的长期观察点。",
        ])
        S("五、接下来继续记录什么", [
            "记录学生贷款违约率和逾期率的后续季度数据、联邦教育拨款是否按时拨付、劳动力佩尔的实际受助人数。",
            "若接入消费信贷或州教育预算数据，再与这些记录并列比较。",
        ])
    return secs


def build_social_capital_payload(conn: sqlite3.Connection) -> dict:
    conn.row_factory = sqlite3.Row
    ind_rows = [dict(r) for r in conn.execute("SELECT * FROM market_indicators").fetchall()]
    indicators = {r["id"]: r for r in ind_rows}
    articles = _load_articles(conn)

    from social_quality import TOPIC_TIMELINE_IDS, build_topics_payload
    topics = {t["id"]: t for t in build_topics_payload(conn)}

    nodes = [dict(r) for r in conn.execute(
        "SELECT timeline_id, event_date, title, detail, pillar_id FROM timeline_nodes ORDER BY event_date").fetchall()]

    facts = {tid: _facts_for(tid, articles) for tid in [t["id"] for t in THEME_LINKS]}

    matrix_rows, theme_details = [], []
    evidence_count = contextual_count = none_count = 0

    for theme in THEME_LINKS:
        topic = topics.get(theme["id"], {})
        cells = []
        for col in MATRIX_COLUMNS:
            cell = _cell_status(theme, col, indicators)
            cell["column_id"] = col["id"]
            cell["column_name_zh"] = col["name_zh"]
            cells.append(cell)
            if cell["status"] == "evidence":
                evidence_count += 1
            elif cell["status"] == "contextual":
                contextual_count += 1
            else:
                none_count += 1

        evid_inds = [_ind_brief(indicators[i]) for i in theme["evidence_indicator_ids"] if i in indicators]
        ctx_inds = [_ind_brief(indicators[i]) for i in theme["contextual_indicator_ids"] if i in indicators]

        arts = topic.get("articles") or []
        art_briefs = []
        for a in arts[:10]:
            full = articles.get(a.get("id"), {})
            guide = full.get("guide_zh") or ""
            first = guide.split("\n")[0].replace("讲什么：", "").strip()
            art_briefs.append({
                "id": a.get("id"), "title": a.get("title"), "content_form": a.get("content_form"),
                "published_at": a.get("published_at"), "kind": a.get("kind"),
                "guide_brief_zh": first[:260],
            })
        related_nodes = []
        for tid in TOPIC_TIMELINE_IDS.get(theme["id"], []):
            related_nodes.extend([n for n in nodes if n.get("timeline_id") == tid])

        charts = _build_charts(indicators, nodes, articles, facts, theme["id"], theme["chart_ids"])
        demo = _demo_sections(theme["id"], indicators, facts, nodes, charts)

        shown_numbers = []
        for ind in evid_inds + ctx_inds:
            shown_numbers.append({
                "id": ind["id"], "label": ind["label"], "value_text": ind["value_text"],
                "delta_text": ind["delta_text"], "as_of": ind["as_of"], "history_points": ind["history_points"],
                "link_type": "evidence" if ind["id"] in theme["evidence_indicator_ids"] else "contextual",
            })

        theme_details.append({
            "id": theme["id"], "name_zh": theme["name_zh"], "desc": topic.get("desc") or "",
            "social_facts": facts.get(theme["id"], []),
            "demo_sections": demo,
            "demo_chars": sum(len(p) for s in demo for p in s["paragraphs_zh"]),
            "evidence_indicators": evid_inds, "contextual_indicators": ctx_inds,
            "articles": art_briefs, "article_count": len(arts),
            "timelines": topic.get("timelines") or [], "timeline_nodes": related_nodes[:12],
            "charts": charts, "shown_numbers": shown_numbers, "matrix_cells": cells,
            "state_comparison_note_zh": (
                "州对照表在「社会主题」页；住房栏目前全部暂缺，本页不补造分州住房数据。"
                if theme["id"] == "housing" else "州级专项指标多处暂缺，本页只用全国已存指标与报告做对照。"),
        })
        matrix_rows.append({
            "theme_id": theme["id"], "name_zh": theme["name_zh"],
            "evidence_n": sum(1 for c in cells if c["status"] == "evidence"),
            "contextual_n": sum(1 for c in cells if c["status"] == "contextual"),
            "none_n": sum(1 for c in cells if c["status"] == "none"),
            "cells": [{
                "column_id": c["column_id"], "status": c["status"], "label_zh": c["label_zh"],
                "indicator_ids": c.get("indicator_ids") or [], "readings": c.get("readings") or [],
            } for c in cells],
        })

    overview_charts: list[dict] = []
    for cid in ["mortgage_path", "mortgage_vs_treasury", "credit_stress_path", "labor_snapshot",
                "fiscal_stack", "fed_balance_path", "education_funding", "student_loan_default"]:
        overview_charts.extend(_build_charts(indicators, nodes, articles, facts, "", [cid]))
    seen, uniq = set(), []
    for c in overview_charts:
        if c["id"] in seen:
            continue
        seen.add(c["id"])
        uniq.append(c)
    overview_charts = uniq
    yc = _yield_curve(indicators)
    if yc:
        overview_charts.insert(1, yc)

    strip_ids = ["mortgage_30y", "unemp_nov26", "us_pop_growth", "ust_10y", "fed_target", "hy_oas", "net_interest", "kalshi_jan27"]
    key_strip = []
    for i in strip_ids:
        if i not in indicators:
            continue
        b = _ind_brief(indicators[i])
        spark = b["sparkline"]
        ya = _year_ago_from_delta(b.get("delta_text"))
        b["spark_year_ago_separated"] = bool(i == "mortgage_30y" and ya is not None and spark and abs(spark[0] - ya) < 1e-9)
        b["spark_display"] = spark[1:] if b["spark_year_ago_separated"] else spark
        b["spark_note_zh"] = ""
        if b["spark_year_ago_separated"]:
            b["spark_note_zh"] = f"小图只画近期路径；首个存储点 {_fmt(ya, '%')} 是去年同期，未画入"
        if spark and b.get("value_num") is not None and abs(spark[-1] - float(b["value_num"])) > 1e-9 and i != "mortgage_30y":
            b["spark_note_zh"] = f"序列末点 {_fmt(spark[-1])}，当前值 {b['value_text']}（{b['as_of']}）"
        key_strip.append(b)

    return {
        "generated_at": now_iso(),
        "version": "social-capital-v2",
        "title_zh": "社会与资本",
        "subtitle_zh": "为自己的知识积累与投资判断而做：把站内已存的社会变化、市场指标和报告数字放在同一屏，逐个主题演示它们的联系与边界——不虚构相关，不写个人交易指令。",
        "legend": [
            {"status": "evidence", "label_zh": "有存证联结", "desc_zh": "主题已挂接指标，或指标自带社会侧对比/短序列。"},
            {"status": "contextual", "label_zh": "语境配对", "desc_zh": "两侧都在库里、经济上可对照，但没有联合序列。"},
            {"status": "none", "label_zh": "无存储依据", "desc_zh": "站内尚无足够数据支撑这一格，格子留空。"},
        ],
        "summary": {
            "theme_count": len(theme_details),
            "matrix_cells": evidence_count + contextual_count + none_count,
            "evidence_cells": evidence_count,
            "contextual_cells": contextual_count,
            "none_cells": none_count,
            "indicators_used": len({i for t in THEME_LINKS for i in t["evidence_indicator_ids"] + t["contextual_indicator_ids"] if i in indicators}),
            "series_with_history": sum(1 for i in indicators.values() if len(_parse_spark(i.get("sparkline_json"))) >= 2),
            "social_facts": sum(len(v) for v in facts.values()),
        },
        "key_strip": key_strip,
        "matrix_columns": [{"id": c["id"], "name_zh": c["name_zh"]} for c in MATRIX_COLUMNS],
        "matrix_rows": matrix_rows,
        "overview_charts": overview_charts,
        "themes": theme_details,
        "reading_guide_zh": [
            "矩阵每格直接写出站内存储的数值，右上角小标记表示存证（绿）、语境（琥珀）；没有依据的格子留空。",
            "房贷图把「去年同期」对照与近期路径分开画；HY OAS 图把存储历史与当前值分开标。",
            "每个主题详页左侧是社会证据与长篇演示，右侧是对应的市场图；演示分五段：社会变化、市场数字、数字怎么动、为什么有意义、继续记录什么。",
            "所有演示只使用站内已存数据，不预测收益，不写个人仓位或交易指令。",
        ],
    }
