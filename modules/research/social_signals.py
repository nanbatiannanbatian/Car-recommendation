#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""社媒线索发现器（social_signals.py）——机器初筛，不做裁决。

借鉴 last30days-skill 的三件事（30 天窗口 / 互动量排序 / 来源可追溯），
**不搬它的代码与依赖**：不引入 yt-dlp / Node / 浏览器 cookie / API key / LLM judge。

定位（与 fetch_bili.py 一脉相承，见该文件 docstring）：
  1. 把 B 站视频与 site: 检索摘要收进**同一份可追溯线索表**；
  2. 按 `--window` 过滤时间窗，按互动量**平台内**降序（跨平台口径不同，禁止混排）；
  3. 产出**人工确认队列**——机器发现的条目在人工点开核原文前，不是证据。

三条硬边界（由 bug_regression t172 代码化，改这里会 FAIL）：
  - 互动量只决定"先看哪条"，不进任何分数、不改变 direction/weight；
  - 缺发布日期的条目不进窗口（不猜日期、不让无限旧内容混入）；
  - 本模块**不写任何体验事实库或第三方实测库**（由回归 t172 零例外守护）；
    人工确认后由 to_experience_entry() 产出**草案**，人再决定入不入库。

用法：
    python3 -m modules.research.social_signals --models "小鹏G6,特斯拉Model Y" \
        --platforms bilibili,zhihu,xiaohongshu --window 30 --out runs/_social/signals.json
    python3 -m modules.research.social_signals --selftest      # 离线纯函数自检
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path

import paths

HERE = Path(str(paths.ROOT))
DEFAULT_OUT = HERE / "runs" / "_social" / "signals.json"

WINDOW_DAYS = 30
NOTE = ("机器初筛线索：互动量只用于排序，不是产品力证据；"
        "未人工核原文并确认前，不得写入事实库、不得进 8 维打分。")
RANK_NOTE = "互动量按平台内降序；播放/点赞/赞同跨平台口径不同，禁止混排比较。"

# 平台 → 互动量字段（只取平台原生口径，缺失记 0，不跨字段臆造）
ENGAGEMENT_KEYS = {
    "bilibili": ("play", "view"),
    "zhihu": ("voteup_count", "like"),
    "xiaohongshu": ("liked_count", "like"),
    "douyin": ("digg_count", "like"),
}
SOCIAL_PLATFORMS = tuple(ENGAGEMENT_KEYS)


def parse_pubdate(value, now: dt.date | None = None) -> dt.date | None:
    """解析发布日期：unix 秒 / YYYY-MM-DD / YYYY-MM / ISO datetime；解析不了返回 None（不猜）。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return dt.datetime.fromtimestamp(float(value)).date()
        except (ValueError, OSError, OverflowError):
            return None
    s = str(value).strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = re.match(r"^(\d{4})-(\d{1,2})$", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), 1)  # 月粒度取月初，标注在 source_note
        except ValueError:
            return None
    return None


def within_window(pub: dt.date | None, now: dt.date | None = None,
                  days: int = WINDOW_DAYS) -> bool:
    """缺日期一律 False——没有日期就不能声称'近 30 天'。"""
    if pub is None:
        return False
    now = now or dt.date.today()
    return 0 <= (now - pub).days <= days


def engagement_of(item: dict, platform: str) -> tuple[int, str]:
    """取平台原生互动量，返回 (数值, 口径名)；找不到返回 (0, 'unknown')。"""
    keys = ENGAGEMENT_KEYS.get(platform, ())
    metrics = item.get("metrics") or {}
    for k in keys:
        v = item.get(k, metrics.get(k))
        if v is None:
            continue
        try:
            return max(0, int(v)), k
        except (TypeError, ValueError):
            continue
    return 0, "unknown"


def normalize_signal(raw: dict, platform: str, model: str,
                     now: dt.date | None = None) -> dict:
    """把采集结果压成统一可追溯字段；缺 url 的条目直接丢弃（无来源不可核）。"""
    url = str(raw.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return {}
    pub = parse_pubdate(raw.get("pubdate") or raw.get("date") or raw.get("published"))
    eng, kind = engagement_of(raw, platform)
    note = []
    if not pub:
        note.append("发布日期缺失，未纳入时间窗")
    if isinstance(raw.get("date"), str) and re.match(r"^\d{4}-\d{1,2}$", raw["date"].strip()):
        note.append("仅月粒度，日期取月初")
    if "site:" in str(raw.get("query") or ""):
        note.append("搜索摘要、未验证原文")
    return {
        "platform": platform,
        "model": model,
        "title": str(raw.get("title") or "").strip()[:200],
        "url": url,
        "author": str(raw.get("author") or raw.get("publisher") or "").strip(),
        "pubdate": pub.isoformat() if pub else None,
        "in_window": within_window(pub, now),
        "engagement": eng,
        "engagement_kind": kind,
        "source_note": "；".join(note) or "机器初筛，待人工核原文",
        "confirmed": False,
    }


def rank_signals(signals: list[dict]) -> list[dict]:
    """平台内按互动量降序；跨平台不混排（按平台名排序后分组输出）。"""
    by_platform: dict[str, list[dict]] = {}
    for s in signals:
        by_platform.setdefault(s.get("platform", ""), []).append(s)
    out = []
    for platform in sorted(by_platform):
        group = sorted(by_platform[platform], key=lambda x: -int(x.get("engagement") or 0))
        for i, s in enumerate(group, 1):
            s["platform_rank"] = i  # 只标注组内位次，不做跨组分值
        out.extend(group)
    return out


def build_report(signals: list[dict], now: dt.date | None = None,
                 days: int = WINDOW_DAYS) -> dict:
    now = now or dt.date.today()
    ranked = rank_signals([s for s in signals if s])
    return {
        "note": NOTE,
        "rank_note": RANK_NOTE,
        "generated": now.isoformat(),
        "window_days": days,
        "signal_count": len(ranked),
        "in_window_count": sum(1 for s in ranked if s.get("in_window")),
        "missing_date_count": sum(1 for s in ranked if not s.get("pubdate")),
        "signals": ranked,
    }


def to_experience_entry(signal: dict, claim: str, dimension: str,
                        source_type: str = "up_review") -> dict | None:
    """人工确认后的**草案**（不落库）。缺来源/claim/维度或超窗返回 None。"""
    allowed_dims = {"adas", "control", "cabin", "powertrain"}
    allowed_types = {"independent_test", "up_review", "owner_report", "vendor_claim"}
    if not signal or dimension not in allowed_dims or source_type not in allowed_types:
        return None
    if not signal.get("in_window") or not str(signal.get("url") or "").startswith("http"):
        return None
    claim = str(claim or "").strip()
    if len(claim) < 8:
        return None
    return {
        "model": signal.get("model"),
        "dimension": dimension,
        "kind": "social_signal_candidate",
        "platform": signal.get("platform"),
        "url": signal["url"],
        "date": signal.get("pubdate"),
        "source_type": source_type,
        "claim": claim,
        "direction": None,  # 人工判定，机器不填
        "weight": None,     # 人工判定，机器不填
        "condition": "机器初筛草案：须人工核原文、定方向/权重后方可入库",
    }


def collect(models: list[str], platforms: list[str], keywords: list[str],
            per: int = 5, days: int = WINDOW_DAYS) -> list[dict]:
    """调用 research/ 内既有网络函数采集；不在此模块直接联网。"""
    from modules.research import fetch_bili as FB
    from modules.research import researcher as R

    cfg_path = HERE / "modules" / "research" / "config.json"
    cfg = json.load(open(cfg_path, encoding="utf-8")) if cfg_path.exists() else {}
    backend = (cfg.get("research") or {}).get("backend", "bing")
    sites = R.load_sites(cfg)
    now = dt.date.today()
    out = []
    for model in models:
        for platform in platforms:
            if platform not in SOCIAL_PLATFORMS:
                continue
            for kw in keywords:
                try:
                    if platform == "bilibili":
                        raws = FB.search(model, kw, order="pubdate")[:per]
                    else:
                        meta = sites.get(platform) or {}
                        domain = meta.get("domain", "")
                        q = f"{model} {kw} site:{domain}" if domain else f"{model} {kw}"
                        raws = R.search_via_site(q, domain, max(2, per), backend)
                        for r in raws:
                            r["query"] = q
                except Exception as e:
                    print(f"  [skip] {model}×{platform}×{kw}: {type(e).__name__}", file=sys.stderr)
                    continue
                for raw in raws:
                    sig = normalize_signal(raw, platform, model, now)
                    if sig:
                        out.append(sig)
    return out


def _selftest() -> None:
    """离线纯函数自检：四项边界 + 反向注入。"""
    today = dt.date(2026, 11, 29)
    raw = {"title": "G6 实测", "url": "https://www.bilibili.com/video/BV1",
           "author": "UP", "play": 12345, "pubdate": "2026-11-20"}
    s = normalize_signal(raw, "bilibili", "小鹏G6", today)
    assert s["in_window"] and s["engagement"] == 12345
    assert within_window(parse_pubdate("2026-10-01"), today, 30) is False
    assert within_window(parse_pubdate(None), today, 30) is False
    assert normalize_signal({"title": "无链接"}, "bilibili", "x", today) == {}
    assert engagement_of({"voteup_count": 9}, "zhihu") == (9, "voteup_count")
    ranked = rank_signals([dict(s, platform="zhihu", engagement=999), s])
    assert [x["platform"] for x in ranked] == ["bilibili", "zhihu"], "跨平台混排"
    assert to_experience_entry(s, "城市NOA通过率95%", "adas") is not None
    assert to_experience_entry(s, "太短", "adas") is None
    assert to_experience_entry(dict(s, in_window=False), "足够长度的结论文字", "adas") is None
    # 反向注入：篡改日期/来源后，草案必须被拒（证明不是固定输出）
    assert to_experience_entry(dict(s, url=""), "足够长度的结论文字", "adas") is None
    report = build_report([s], today, 30)
    assert report["signal_count"] == 1 and report["in_window_count"] == 1
    print("[selftest] social_signals 纯函数 12 项通过（含反向注入）")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models", default="", help="逗号分隔车型")
    ap.add_argument("--platforms", default="bilibili,zhihu,xiaohongshu", help="逗号分隔平台")
    ap.add_argument("--keywords", default="实测评测,缺点,底盘", help="逗号分隔检索词")
    ap.add_argument("--window", type=int, default=WINDOW_DAYS, help="近 N 天窗口（默认 30）")
    ap.add_argument("--per", type=int, default=5, help="每组最多取 N 条")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出 JSON 路径")
    ap.add_argument("--selftest", action="store_true", help="离线纯函数自检，不联网")
    a = ap.parse_args()
    if a.selftest:
        _selftest()
        return
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    platforms = [p.strip() for p in a.platforms.split(",") if p.strip()]
    keywords = [k.strip() for k in a.keywords.split(",") if k.strip()]
    if not models:
        ap.error("--models 不能为空（--selftest 除外）")
    report = build_report(collect(models, platforms, keywords, a.per, a.window), days=a.window)
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    json.dump(report, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(f"[ok] {report['signal_count']} 条线索（窗内 {report['in_window_count']}）→ {out}")
    print(f"[{len(report['signals'])} 条中 {report['in_window_count']} 条在近 {a.window} 天窗口]")
    print(NOTE)


if __name__ == "__main__":
    main()
