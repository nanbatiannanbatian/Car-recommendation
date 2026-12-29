#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配置驱动打分（spec_score.py）——把「看参数给个分」变成「按规则算个分」。

为什么要它：
  现在的七维分数是人看着配置表给的。同一台车，换个人会给出不同的分，
  而且无法反驳——「你说智驾 8.4，凭什么是 8.4？」这个问题没法回答。
  配置驱动打分把每维拆成可核对的加减项：有激光雷达 +2，没有 +0，
  800V +1.0，400V +0，谁都能按同一张表复算出同一个数。

设计原则：
  1 每一维 = 基线 + 若干加减项，每项都写明触发条件与分值
  2 参数缺失不是 0 分，而是**该维标记插补**并降置信度——缺数据不等于差
  3 输出「算出来的分」与「人工给的分」并列，差异超过 0.5 的必须解释

它的局限必须写在报告里：
  参数只能覆盖到「能查到的部分」。轴距、悬架形式、芯片型号这类信息
  在公开页面上并不总是齐全，缺的部分只能插补，插补的维度不构成结论。

用法：
    python3 spec_score.py --specs specs.json --candidates cands.json
    python3 spec_score.py --specs specs.json --candidates cands.json --out cmp.md
"""
import argparse
import json
import math
import os
import re
import statistics
import sys

DIMS = ["adas", "powertrain", "space", "control", "safety", "value", "cabin"]

# ---------------------------------------------------------------- 电芯能力分级
# 2026-11-22：电芯加分不再用硬编码三品牌白名单（宁德/弗迪/比亚迪 = 一线 +0.7，
# 其余一律二线 +0.2）。白名单把亿纬锂能这类头部企业系统性低估——
# 亿纬 2025 年圆柱电池出货量全国第一、大圆柱累计装车超 9 万台、宝马新世代首发
# 供应商；而宁德在大圆柱路线上布局相对滞后。「圆柱产线比宁德强」在圆柱路线上成立，
# 不能被一个静态白名单判死。
#
# 改法：判「电芯企业能力档位」+「该条技术路线上的档位」，取两者更高。
# 依据与来源全在 categories/cell_tier.json（可核验、可质疑）。
_CELL_TIER_CACHE: dict | None = None

TIER_ORDER = {"unknown": 0, "tier3": 1, "tier2": 2, "tier1": 3}


def _load_cell_tier() -> dict:
    global _CELL_TIER_CACHE
    if _CELL_TIER_CACHE is None:
        import paths
        p = str(paths.cat("cell_tier.json"))
        try:
            with open(p, encoding="utf-8") as f:
                _CELL_TIER_CACHE = json.load(f)
        except (OSError, ValueError):
            _CELL_TIER_CACHE = {"company_tier": {}, "route_rules": {},
                                "tier_points": {}, "form_hints": {}, "alias": {}}
    return _CELL_TIER_CACHE


def _norm_cell(s: str) -> str:
    return str(s or "").replace("（", "(").replace("）", ")").strip()


def cell_tier_of(cell_brand: str, route_hint: str | None = None) -> dict:
    """按「电芯企业能力 + 技术路线能力」判档位。

    cell_brand : 电芯品牌原文（可能是混装多家的组合，如「国轩高科/亿纬动力/中创新航」）
    route_hint : 已知的电池形态/体系线索（如「大圆柱」「磷酸铁锂」），可为空

    返回 {tier, points, text, brand, route}：
      tier   tier1 / tier2 / tier3 / unknown
      points 加分值（unknown = 0，且该车在该项不参与打分）
      text   展示文本（写明按哪条依据判的，可复核）
    """
    lib = _load_cell_tier()
    raw = _norm_cell(cell_brand)
    if not raw or "未披露" in raw or "待核" in raw:
        return {"tier": "unknown", "points": 0.0, "text": "", "brand": "", "route": ""}

    alias = lib.get("alias") or {}
    company = lib.get("company_tier") or {}
    # 混装（multi_batch）时取**各品牌中最高档**——混装不等于差，
    # 但也不能因为其中一家是头部就把整车当头部（取最高而非平均，见下）
    names = [n.strip() for n in re.split(r"[/、,，;；+＋\s]+", raw) if n.strip()]
    best_tier = "unknown"
    best_name = ""
    for n in names:
        key = n
        for a, target in alias.items():
            if a in n:
                key = target
                break
        rec = company.get(key)
        if not rec:
            # 别名兜底：品牌名里含已知企业名
            for cname in company:
                if cname in n:
                    rec = company[cname]
                    key = cname
                    break
        if not rec:
            continue
        t = rec.get("tier") or "unknown"
        if TIER_ORDER.get(t, 0) > TIER_ORDER.get(best_tier, 0):
            best_tier, best_name = t, key
    if best_tier == "unknown":
        # 有品牌但不在能力表里（小厂/新势力自研）→ unknown：不加分也不扣分
        return {"tier": "unknown", "points": 0.0,
                "text": f"电芯「{raw}」不在能力分级表内，不加分不扣分",
                "brand": raw, "route": ""}

    # 技术路线判定：显式 hint 优先，否则从品牌原文里的形态词推断
    route = ""
    rr = lib.get("route_rules") or {}
    hints = lib.get("form_hints") or {}
    probe = f"{route_hint or ''} {raw}"
    for word, r in hints.items():
        if word in probe and r in rr:
            route = r
            break
    # 路线档位：该路线第一梯队里有没有本车实际用的品牌
    route_tier = "unknown"
    if route:
        first = set((rr.get(route) or {}).get("tier1_brands") or [])
        for n in names:
            key = n
            for a, target in alias.items():
                if a in n:
                    key = target
                    break
            if key in first or n in first:
                route_tier = "tier1"
                break
    final = best_tier
    basis = f"{best_name} 企业档位 {best_tier}"
    if route and route_tier == "tier1" and TIER_ORDER[route_tier] > TIER_ORDER[best_tier]:
        final = route_tier
        basis = f"{best_name} 在「{route}」路线为头部（路线档位优先）"
    elif route:
        basis += f"（{route} 路线）"
    pts = (lib.get("tier_points") or {}).get(final, 0.0)
    label = {"tier1": "头部", "tier2": "主流", "tier3": "追赶"}.get(final, "")
    return {"tier": final, "points": float(pts),
            "text": f"{label}电芯 {basis} +{pts:g}",
            "brand": best_name, "route": route}


def _n(x, default=None):
    try:
        return float(x) if x is not None else default
    except (TypeError, ValueError):
        return default


# 智驾硬件规则增量上限（v10.15.2 · 审计 P0-2，2026-11-22）
# 原规则硬件满打满算 +5.2（激光雷达1.6+算力2.0+城区1.2+高速0.4），基线5.0→10.2，
# 意味着「看配置单就能满分」。J.D. Power 2026 TXI：执行指数四年首降、
# 「不稳定/不准确」占抱怨48%、智驾投诉同比大增——市场共识已从堆料转向可用性。
# 现把硬件总幅度压到 ADAS_HW_CAP=+2.0（仅作能力上限参考），可用性证据走 experience_score。
ADAS_HW_CAP = 2.0


def score_adas(s):
    """智驾：硬件决定上限（±2.0封顶），软件可用性才是主证据（experience_score）。"""
    base, why = 5.0, []
    lidar = s.get("adas_lidar")
    if lidar is True or (isinstance(lidar, (int, float)) and lidar >= 1):
        why.append("激光雷达 +1.6（硬件上限项）")
    tops = _n(s.get("adas_tops"))
    if tops is not None:
        if tops >= 400:
            why.append(f"{tops:g}TOPS +2.0（硬件上限项）")
        elif tops >= 200:
            why.append(f"{tops:g}TOPS +1.5（硬件上限项）")
    if s.get("adas_city_noa") is True:
        why.append("城区 NOA +1.2（硬件上限项）")
    if s.get("adas_highway_noa") is True:
        why.append("高速 NOA +0.4（硬件上限项）")
    # 硬件项合计按封顶计入（能力上限，不等于可用性结论）
    hw_raw = 0.0
    if lidar is True or (isinstance(lidar, (int, float)) and lidar >= 1):
        hw_raw += 1.6
    if tops is not None:
        hw_raw += 2.0 if tops >= 400 else (1.5 if tops >= 200 else (0.9 if tops >= 100 else (0.4 if tops >= 40 else 0)))
    if s.get("adas_city_noa") is True:
        hw_raw += 1.2
    if s.get("adas_highway_noa") is True:
        hw_raw += 0.4
    hw = min(ADAS_HW_CAP, hw_raw)
    if hw_raw > 0:
        base += hw
        why.append(f"硬件上限项合计 {hw_raw:g}，封顶计入 +{hw:g}（可用性靠实测证据另行调整）")
    else:
        why.append("无智驾硬件参数，仅基线 5.0")
    return base, why


# ---------------------------------------------------------------- 三电阈值配置
# v10.25.0 根因改造（2026-11-22 用户「彻底改，动打分阈值，根因改」）：
#   六组分档原为硬编码裸数字，改一次要动代码+回归+文档且无法审计当前生效版本。
#   现收敛到 categories/powertrain_rules.json 唯一可写源，带业内依据与来源。
#   配置缺失时回退 _FALLBACK_RULES（与配置同值），保证离线/新装包不崩。
_PT_RULES_CACHE: dict | None = None
_FALLBACK_RULES = {
    "voltage": {"bands": [{"min_v": 900, "points": 0.6}, {"min_v": 800, "points": 0.4}], "default": 0.0},
    "charge": {"bands": [{"max_min": 8, "points": 1.4}, {"max_min": 12, "points": 1.1},
                         {"max_min": 18, "points": 0.7}, {"max_min": 25, "points": 0.3},
                         {"max_min": 35, "points": 0.0}], "over_35": -0.4},
    "kwh": {"bands": [{"min_kwh": 90, "points": 0.6}, {"min_kwh": 75, "points": 0.45},
                      {"min_kwh": 65, "points": 0.3}, {"min_kwh": 55, "points": 0.15}], "under_45": -0.3},
    "range": {"bands": [{"min_km": 700, "points": 0.6}, {"min_km": 600, "points": 0.4}], "under_500": -0.4},
    "power_kw": {"bands": [{"min_kw": 300, "points": 0.8}, {"min_kw": 240, "points": 0.5},
                           {"min_kw": 200, "points": 0.25}], "default": 0.0},
    "cooling": {"exact": {"液冷": 0.3, "直冷": 0.2}, "other_known": -0.2},
}


def _pt_cfg() -> dict:
    """读三电规则表全文（含 rules 与顶层 group_delta_cap），失败回退内置。"""
    global _PT_RULES_CACHE
    if _PT_RULES_CACHE is None:
        try:
            import paths
            with open(str(paths.cat("powertrain_rules.json")), encoding="utf-8") as f:
                _PT_RULES_CACHE = json.load(f) or {}
        except (OSError, ValueError, ImportError):
            _PT_RULES_CACHE = {"rules": _FALLBACK_RULES}
    return _PT_RULES_CACHE


def _pt_rules() -> dict:
    """读三电阈值规则（rules 段），兼容旧版「缓存直接放 rules」注入，失败回退内置同值。"""
    cfg = _pt_cfg()
    rules = cfg.get("rules")
    if isinstance(rules, dict) and rules:
        return rules
    if any(k in cfg for k in _FALLBACK_RULES):
        return cfg
    return _FALLBACK_RULES


def _band_points(value: float, bands: list, key: str, cmp: str = "min"):
    """按有序 bands 取首个命中档 (points, label)。cmp=min 降序匹配>=，max 升序匹配<=。"""
    for b in bands:
        thr = b.get(key)
        if thr is None:
            continue
        if (cmp == "min" and value >= thr) or (cmp == "max" and value <= thr):
            return float(b.get("points", 0.0)), b.get("label", "")
    return None


# 同一硬件事实只许计一次的「单一账本」分组（v10.73）。
# 补能能力：800V 平台是快充的使能条件，两者不是两份收益；只允许计一次。
SINGLE_CREDIT_GROUPS = {"补能": ("快充", "高压平台")}


def charging_credit(t: float | None, vv: float | None, R: dict) -> dict:
    """补能能力的唯一出口（v10.73 结构性防双计）。

    这是快充分与平台分**唯一**的产生地，别处不许再对 charge/platform_v 加分。
    不变式（代码层面强制，不靠注释）：快充时间与平台电压同时存在时，
    平台分必为 0.0 —— 同一份「补能硬件」只许贡献一次。
    """
    charge_pts = charge_label = None
    if t is not None:
        cr = R.get("charge") or {}
        hit = _band_points(t, cr.get("bands") or [], "max_min", "max")
        if hit:
            charge_pts, charge_label = float(hit[0]), hit[1]
        else:
            charge_pts, charge_label = float(cr.get("over_35", -0.4)), ">35min"
    plat_raw, plat_label = 0.0, ""
    if vv is not None:
        hit = _band_points(vv, (R.get("voltage") or {}).get("bands") or [], "min_v", "min")
        plat_raw, plat_label = hit if hit else (
            float((R.get("voltage") or {}).get("default", 0.0)), "")
    plat_pts = None if vv is None else (0.0 if t is not None else plat_raw)
    return {"charge_pts": charge_pts, "charge_label": charge_label,
            "plat_pts": plat_pts, "plat_raw": plat_raw, "plat_label": plat_label}


def check_single_credit(parts: list) -> str | None:
    """单一账本校验：同组内多于一项拿到正分 → 返回违规说明（否则 None）。

    在 powertrain_parts 出口强制调用；另由 score_audit/回归复用，
    保证以后谁新增「平台加分」「补能二次加分」都会当场报错而不是静默双计。
    """
    vals = {name: float(pts) for name, pts, _txt in parts}
    for group, members in SINGLE_CREDIT_GROUPS.items():
        credited = [m for m in members if vals.get(m, 0.0) > 0]
        if len(credited) > 1:
            detail = ", ".join(f"{m}={vals[m]:g}" for m in credited)
            return f"同一硬件双计：{group}组内 {'+'.join(credited)} 同时计分（{detail}）"
    return None


# ---------------------------------------------------------------- 新规则覆盖率闸门
# v10.82.0：新增「电控集成度（18合1/能量域）」与「前备箱容积」两项规则，
# 但全榜结构化覆盖尚低（frunk 7/28≈25%、edrive 1/28≈4%）。
# 按「缺数据 ≠ 差」纪律，若此刻启用，只会给少数补采字段的车加分，实质是
# 单车定制口径。故设覆盖率闸门 ≥60% 才启用计分，当前仅结构化采集与披露。
NEW_RULE_COVERAGE_MIN = 0.60
# key: (结构化字段, 三电分组, 目标维度)。每字段独立判定覆盖率——
# 避免「某车采到了某项就加分」的单车定制口径；edrive/frunk 保留旧键兼容。
NEW_RULE_FIELDS = {
    "edrive": ("edrive_integration_n", "电控", "powertrain"),
    "frunk": ("frunk_l", "空间", "space"),
    "max_torque": ("max_torque_nm", "电机", "powertrain"),
    "max_rpm": ("max_rpm", "电机", "powertrain"),
    "rated_power": ("rated_power_kw", "电机", "powertrain"),
    "edrive_eff": ("edrive_efficiency_pct", "电控", "powertrain"),
    "sic_inverter": ("sic_inverter", "电控", "powertrain"),
    "active_cooling": ("active_cooling", "电控", "powertrain"),
}


def new_rule_gate(cands: list[dict], trims_db: dict | None = None,
                  min_coverage: float = NEW_RULE_COVERAGE_MIN) -> dict:
    """返回各新规则项的启用布尔 + coverage 明细 + enabled_rules 集合。"""
    if trims_db is None:
        try:
            from modules.engine import trim_board as _TB
            trims_db = _TB.load_trims()
        except Exception:
            trims_db = {}
    models = [c.get("model") for c in (cands or []) if c.get("model")]
    n = len(models)
    rules = _pt_rules()
    cov = {}
    for key, (field, group, dim) in NEW_RULE_FIELDS.items():
        have = 0
        for m in models:
            entry = trims_db.get(m) or {}
            if any((t or {}).get(field) is not None for t in (entry.get("trims") or [])):
                have += 1
        ratio = have / n if n else 0.0
        threshold = float((rules.get(key) or {}).get("min_coverage") or min_coverage)
        cov[key] = {"field": field, "group": group, "dim": dim,
                    "have": have, "n": n, "ratio": round(ratio, 4),
                    "min_coverage": threshold, "enabled": (n > 0 and ratio >= threshold)}
    enabled = frozenset(k for k, v in cov.items() if v["enabled"])
    return {**{k: v["enabled"] for k, v in cov.items()},
            "coverage": cov, "enabled_rules": sorted(enabled)}


def _enabled_set(new_rules) -> frozenset:
    """把 new_rules 归一为启用项集合：True=全开，False/None=全关，集合/字典=按其键。"""
    if new_rules is True:
        return frozenset(NEW_RULE_FIELDS)
    if not new_rules:
        return frozenset()
    if isinstance(new_rules, dict):
        return frozenset(k for k, v in new_rules.items() if v)
    return frozenset(new_rules)


def _band_rule_parts(s: dict, key: str, field: str, item_name: str,
                     band_key: str, val_label: str) -> list[tuple]:
    """按 powertrain_rules.json 的 bands 生成单项规则分（只奖高规格，低值中性）。"""
    val = _n(s.get(field))
    if val is None:
        return []
    cfg = _pt_rules().get(key) or {}
    hit = _band_points(val, cfg.get("bands") or [], band_key, "min")
    pts, label = hit if hit else (float(cfg.get("default", 0.0)), "够用规格不扣分")
    return [(item_name, float(pts), f"{val:g}{val_label} {label} +{pts:g}")]


def motor_new_parts(s: dict, enabled=frozenset()) -> list[tuple]:
    """电机组新规则项：峰值扭矩 / 最大转速 / 额定（持续）功率。"""
    out: list[tuple] = []
    if "max_torque" in enabled:
        out.extend(_band_rule_parts(s, "max_torque", "max_torque_nm",
                                    "峰值扭矩", "min_nm", "N·m"))
    if "max_rpm" in enabled:
        out.extend(_band_rule_parts(s, "max_rpm", "max_rpm",
                                    "最大转速", "min_rpm", "rpm"))
    if "rated_power" in enabled:
        out.extend(_band_rule_parts(s, "rated_power", "rated_power_kw",
                                    "额定功率", "min_kw", "kW"))
    return out


def edrive_parts(s: dict, enabled=frozenset()) -> list[tuple]:
    """电控组新规则项：电驱效率 / SiC / 主动散热 / 集成度（集成度置末，兼容旧断言）。"""
    out: list[tuple] = []
    if "edrive_eff" in enabled:
        out.extend(_band_rule_parts(s, "edrive_eff", "edrive_efficiency_pct",
                                    "电驱效率", "min_pct", "%"))
    if "sic_inverter" in enabled and s.get("sic_inverter") is True:
        out.append(("SiC电控", 0.2, "SiC 碳化硅电控 +0.2"))
    if "active_cooling" in enabled and s.get("active_cooling") is True:
        out.append(("主动散热", 0.2, "电驱主动散热/持续高功率不衰减 +0.2"))
    if "edrive" in enabled:
        n = _n(s.get("edrive_integration_n"))
        if n is not None:
            er = _pt_rules().get("edrive") or {}
            hit = _band_points(n, er.get("bands") or [], "min_n", "min")
            pts, label = hit if hit else (float(er.get("default", 0.0)), "常规集成")
            out.append(("电控集成", float(pts), f"{n:g}合1 {label} +{pts:g}"))
    return out


def frunk_parts(s: dict) -> list[tuple]:
    """前备箱容积规则项（与后备厢分列，同属装载空间）。"""
    v = _n(s.get("frunk_l"))
    if v is None:
        return []
    if v >= 150:
        pts, label = 0.25, "≥150L 大容积前备箱"
    elif v >= 80:
        pts, label = 0.15, "≥80L 前备箱"
    elif v >= 40:
        pts, label = 0.08, "≥40L 前备箱"
    else:
        pts, label = 0.0, "<40L 前备箱"
    return [("前备箱", pts, f"前备箱 {v:g}L {label} +{pts:g}")]


def powertrain_parts(s, new_rules: bool = False):
    """三电各加减项的**分解**（规则唯一出处，score_powertrain 与 rule_adjust 共用）。

    返回 [(项名, 分值, 展示文本)]。**参数缺失的项不出现**——这样 rule_adjust
    可以逐项做「该项有数据的车」的中位锚点：缺某一项的车在该项上既不加分
    也不扣分（缺数据 ≠ 差），不会因为没采到电压就被判三电弱。

    六组分档阈值全部来自 categories/powertrain_rules.json（v10.25.0 配置化）。
    """
    R = _pt_rules()
    parts = []
    # ── 补能（快充 + 高压平台）：走 charging_credit 单一出口 ──────────────
    # 【v10.73 双计修正（用户 2026-11-25「小鹏G6 三电为什么这么高」，随后追加
    #  「用代码层面修改确保以后不出错」）】
    # 800V 是快充能力的**使能条件**，不是独立收益——本文件第 367 行注释自己就写着
    # "800V 高压平台只是使能条件"。旧版却把"平台档 +0.4"与"快充 12min +1.1"
    # 同时计分：G6 一台 800V+5C 的车在同一硬件事实上拿 1.5 分，是 BUG-096 同类双计。
    # 现在分与文案都只在 charging_credit 里产生，出口再跑 check_single_credit 硬校验；
    # 有快充 → 平台必 0 分（只披露）；无快充 → 平台作补能代理计分（缺数据 ≠ 差）。
    t = _n(s.get("charge_10_80_min"))
    vv = _n(s.get("platform_v"))
    if vv is None and s.get("platform_800v") is True:
        vv = 800.0  # 只有布尔时按 800V 处理（旧单测/外部兼容）
    cc = charging_credit(t, vv, R)
    if t is not None and cc["charge_pts"] is not None:
        parts.append(("快充", cc["charge_pts"], f"10–80% {t:g}min {cc['charge_label']} +{cc['charge_pts']:g}"))
    if vv is not None and cc["plat_pts"] is not None:
        if t is not None:
            parts.append(("高压平台", float(cc["plat_pts"]),
                          f"{vv:g}V {cc['plat_label']} 不计分（快充已单列，同一硬件不双计）"))
        else:
            parts.append(("高压平台", cc["plat_pts"],
                          f"{vv:g}V {cc['plat_label']} +{cc['plat_pts']:g}（无快充数据，作补能代理）"))
    cell = str(s.get("cell_brand") or "")
    ct = cell_tier_of(cell, s.get("cell_route"))
    if ct["tier"] != "unknown":
        parts.append(("电芯", ct["points"], ct["text"]))
    # ── 电池容量（2026-11-22 新增，用户诉求；v10.15.2 去双计修正）────────────
    # 用户原话：「启源电池更好…电池度数又高，是不是在三电上需要去分开来」。
    # 此前三电规则里**电池度数完全缺席**（只有续航 km），于是「大电池」这个
    # 纯电车最核心的硬件差异不体现在分数上。
    #
    # 【v10.15.2 双计修正】原实现用 kWh/万元（kwh/price），但：
    #   · kWh/万元 已含 1/price 分母，经 rule_adjust 榜内中位锚相对化后，
    #     与 value 维「同榜中位价差」（低价加分）**同向** → 低价大电池车被奖两次。
    #   · 三电维应反映「电池硬件素质」= 绝对度数；跨价位可比性由 rule_adjust 的
    #     榜内中位锚解决（同一榜里比，不需要再除价格）。
    # 现在改为绝对 kWh 分档，kWh/万元 仍在页面作为「每万元买多少度电」披露列
    # （board_v2.kwh_per_wan 不动）——打分归打分，披露归披露，各司其职。
    kwh = _n(s.get("kwh"))
    if kwh is not None:
        kr = R.get("kwh") or {}
        hit = _band_points(kwh, kr.get("bands") or [], "min_kwh", "min")
        if hit:
            pts, label = hit
        elif kwh < 45:
            pts, label = float(kr.get("under_45", -0.3)), "<45kWh"
        else:
            pts, label = 0.0, "45–55kWh"
        parts.append(("电池容量", pts, f"{kwh:g}kWh {label} +{pts:g}（绝对电量，硬件素质）"))
    rg = _n(s.get("range_km"))
    if rg is not None:
        rr = R.get("range") or {}
        hit = _band_points(rg, rr.get("bands") or [], "min_km", "min")
        if hit:
            pts, label = hit
        elif rg < 500:
            pts, label = float(rr.get("under_500", -0.4)), "<500km"
        else:
            pts = None  # 500–600 中性：不加不扣也不进组（不参与该项中位锚）
        if pts is not None:
            parts.append(("续航", pts, f"{rg:g}km {label} +{pts:g}"))
    # ── 电机功率（2026-11-22 新增，用户诉求「三电=电池+电机+电控，别只看电池」）──
    # 【为什么加】此前三电规则 6 项全是电池，电机/电控零专属因子，实测功率与
    # 当前三电分相关系数仅 +0.03（完全没进分）——三电名不副实。
    # 【为什么用分档而不是连续 kW】业内共识（GB/T 18488 及多家横评）：峰值功率
    # 只维持约 10s、水分约 70%，真正该看的是额定功率/效率MAP/最高转速，但那些
    # 字段本池覆盖 0/20。峰值功率是唯一 20/20 覆盖的电机参数，故只作**硬件规格
    # 参考项**：用粗分档避免 10kW 差异制造噪音，分值经 rule_adjust 逐项中位锚
    # （α=0.5）后自然落在 ±0.4，不主导三电、与「去堆料」纪律一致。
    # 【为何不与零百双计】零百在操控维（v10.15.2 已降权），功率进三电后会通过
    # rule_adjust 与零百产生弱相关奖励（功率~零百 −0.846）；这是「电机硬件」在
    # 三电、「动力表现」在操控的分工，分值都压得很低（合计影响 <0.5 分），属可接受
    # 的交叉，不是同一事实奖两次（历史 BUG-096 类的全额双计）。
    kw = _n(s.get("max_power_kw"))
    if kw is not None:
        # 【v10.23 根因修正 · 2026-11-22】原分档对 <170kW 一律 −0.4，导致
        #「记得全的吃亏」：比亚迪秦MAX(100kW)/海豹06EV/秦L/银河A7(160kW)、
        # 极狐贝塔S3(159kW) 这些家用够用的车被扣分，而极氪007GT/特斯拉Model 3
        # 因 trims 未采 max_power_kw 这项直接缺席、不参与中位锚（中性）。
        # 这与本项设立初衷自相矛盾——上面注释已写明「峰值功率水分 70%、只作
        # 硬件规格参考项」，既然只是参考，就**只奖高规格、不罚够用功率**：
        # 低功率 = 0（中性），高功率仍给正分，保留「硬件上限项」的区分度。
        # 业内依据：GB/T 18488 与多家横评共识——峰值只维持约 10s，家用车
        # 160kW 零百七秒级完全够用，功率低不构成产品缺陷；真正该看额定功率/
        # 效率 MAP 本池 0/20 覆盖，既无数据就不能据峰值低倒扣。
        pr = R.get("power_kw") or {}
        hit = _band_points(kw, pr.get("bands") or [], "min_kw", "min")
        pts, label = hit if hit else (float(pr.get("default", 0.0)), "够用功率不扣分")
        parts.append(("电机功率", pts, f"{kw:g}kW {label} +{pts:g}（电机硬件规格参考）"))
    # 电池冷却方式（2026-11-22 接入；v10.20.2 修正方向）：液冷 +0.3 > 直冷 +0.2。
    # 【为什么反转】初版按「直冷换热效率高 20–50%、适配超快充」给直冷更高分，
    # 但①快充速度已由「快充时间」项单独计分（10–80% min 分档），再给直冷加分
    # 属同一事实二次计价；②冷却项真正独立的价值是均温性/可靠性/成熟度/低温加热，
    # 这几项液冷占优（均温 ±2℃、供应链成熟、PTC/热泵加热方便、可模块化维修），
    # 直冷均温难/密封要求高/多整体更换，且中高端渗透率液冷 60%+ 为绝对主流。
    # 行业共识「液冷稳、直冷快、无绝对优劣」，故直冷仍保留正分（主流合格方案），
    # 只按独立价值让液冷略高；风冷基本退出主流仍扣分。
    cool = str(s.get("battery_cooling") or "")
    if cool:
        exact = (R.get("cooling") or {}).get("exact") or {}
        matched = next((k for k in exact if k in cool), None)
        if matched:
            pts = float(exact[matched])
            parts.append(("冷却", pts, f"{matched} +{pts:g}"))
        else:
            pts = float((R.get("cooling") or {}).get("other_known", -0.2))
            parts.append(("冷却", pts, f"{cool} {pts:g}"))
    # v10.83.0：电机/电控新规则项按「分字段覆盖率闸门」逐项追加；
    # new_rules=True 表示全开（兼容旧单测），传 enabled_rules 集合则只启用达标项。
    _en = _enabled_set(new_rules)
    parts.extend(motor_new_parts(s, _en))
    parts.extend(edrive_parts(s, _en))
    # 【出口强制校验】同一硬件只许计一次：谁把平台分/快充分改成同时为正，
    # 这里立刻抛错（而不是静默生成一个虚高的三电分）。
    _viol = check_single_credit(parts)
    if _viol:
        raise RuntimeError(f"三电规则双计违规（代码错误，非数据问题）：{_viol}")
    return parts


def powertrain_single_credit_audit(specs: list) -> dict:
    """批量体检：逐配置跑 powertrain_parts 的单一账本校验（供 score_audit/门禁）。

    返回 {"checked": n, "violations": [], "platform_proxy": n, "platform_muted": n}
    —— platform_proxy=无快充数据、平台作代理计分的配置数；
       platform_muted=有快充数据、平台被置 0 的配置数（应远大于 0，否则保护失效）。
    """
    out = {"checked": 0, "violations": [], "platform_proxy": 0, "platform_muted": 0}
    for s in specs or []:
        if not isinstance(s, dict):
            continue
        parts = powertrain_parts(s)   # 双计会在此 raise
        out["checked"] += 1
        t = _n(s.get("charge_10_80_min"))
        plat = next((p for p in parts if p[0] == "高压平台"), None)
        if plat:
            if t is not None and float(plat[1]) == 0.0:
                out["platform_muted"] += 1
            elif t is None and float(plat[1]) > 0:
                out["platform_proxy"] += 1
    return out


# 三电维的**子维度分组**（v10.15.5 扩为三组，用户诉求「三电=电池+电机+电控」）。
# 读者看得出这辆车的三电强在电池、电机还是电控，不只是笼统一个「三电」分。
# 归组依据（每一项都只归一组，不重复计数）——对齐业内三电定义：
#   电池 = 电池本体（电芯、容量、续航、热管理冷却）+ 快充时间
#          【v10.20.1 根因修正】快充倍率的瓶颈是电芯材料体系 × 热管理能力，
#          两者都是电池包本体属性（宁德神行 4C、比亚迪快充电池发布口径均以
#          电芯与冷却为核心）；800V 高压平台只是使能条件。旧版把「快充时间」
#          整个归电控、电池组只算容量/续航/冷却，导致慢充车（如 T6 30.8min）
#          的「电池」列反而高于快充车（海狮 7.2min）——与物理事实相反。
#          快充移入电池组只是换展示分组，七个规则项与三电总分算法均不变。
#   电机 = 驱动电机硬件（峰值功率；额定功率/效率MAP/转速本池 0/20 未采集）
#   电控 = 高压平台（补能架构；BMS/SiC/效率 MAP 本池 0/20 未采集）
# 另：电耗效率修正（车重残差）与续航达成率修正是**独立模块**写入 scores.powertrain，
# 不在规则项里，属「电控+整车系统效率」范畴，在页面文案中说明归属，不混进规则分组求和。
POWERTRAIN_GROUPS = {
    "电池": ("电芯", "电池容量", "续航", "冷却", "快充"),
    "电机": ("电机功率", "峰值扭矩", "最大转速", "额定功率"),
    "电控": ("高压平台", "电驱效率", "SiC电控", "主动散热", "电控集成"),
}
# 三电维内部三组的名义权重（v10.84.0 起参与三电规则增量加权融合，不再只做披露）
#   电池占比最高（成本 40–50%、本池规则项最多）；电机/电控受限于结构化数据覆盖，
#   由 rule_adjust 按活跃组归一化后加权，缺数据不扣分也不稀释其他组。
POWERTRAIN_GROUP_WEIGHT = {"电池": 0.55, "电机": 0.20, "电控": 0.25}


def powertrain_group_parts(s, new_rules: bool = False) -> dict:
    """把三电规则项按「电池 / 电机 / 电控」三组返回（用于披露，不用于打分）。

    返回 {组名: [(项名, 分值, 展示文本), ...]}。
    """
    out: dict[str, list] = {g: [] for g in POWERTRAIN_GROUPS}
    for name, v, text in powertrain_parts(s, new_rules=new_rules):
        placed = False
        for g, items in POWERTRAIN_GROUPS.items():
            if name in items:
                out[g].append((name, v, text))
                placed = True
                break
        if not placed:
            # 新增规则项尚未登记归组时的兜底：放进第一组（电池），避免 KeyError
            # 用动态首组名而非硬编码旧名（曾因硬编码「电池素质」改三组后 KeyError）
            out[next(iter(POWERTRAIN_GROUPS))].append((name, v, text))
    return out


# ── 三电软上限（2026-11-22，用户「有些车型三电满分太夸张」）──────────────────
# 【根因】三电规则项从 6 项扩到 7 项（新增电池容量 +0.8 / 电机功率 +1.2 / 冷却 +0.3）
# 后，理论合计上限 6.0+6.1=12.1。427 个逐配置样本里有 65 个原始分 ≥10，
# score_car 的 clamp(0,10) 把它们全压成 10.0——顶配之间丧失区分度，且
# 「硬件堆满 = 满分」与业内认知不符（额定功率/效率 MAP/真实快充倍率/耐久都没进分）。
# 【改法】只改「规则项合计 → 最终分」的映射，不改 powertrain_parts（唯一规则出处），
# 也不改 rule_adjust 的逐项中位锚（主榜增量口径原样保留）：
#     score = 6.0 + 3.5 × tanh(Σ项 / 3.5)
# 单调不减，理论渐近 9.5，给实测达成率/能效修正/体验证据留 0.5 余量。
# 为什么不用「正项按比例压到 +3.0」：那会让所有顶配并列 9.0，仍是无区分度的天花板。
POWERTRAIN_BASE = 6.0
POWERTRAIN_SOFT_SPAN = 3.5


def soft_ceiling(score: float, cap: float, knee: float) -> float:
    """单调软上限：knee 以下原样，knee 以上渐近 cap（永远不到 cap）。

    两条逐配置打分链路共用这一个函数——spec_score 的规则项合计与
    trim_annotate 的人工基准+delta 都曾各自 clamp 到 10.0 制造满分并列。
    """
    if score <= knee:
        return score
    span = cap - knee
    return knee + span * math.tanh((score - knee) / span)


def powertrain_soft_score(raw: float) -> float:
    """三电规则项合计 → 0–10 分；边际递减、单调，渐近 9.5 而非硬顶 10.0。"""
    return soft_ceiling(POWERTRAIN_BASE + raw,
                        POWERTRAIN_BASE + POWERTRAIN_SOFT_SPAN, POWERTRAIN_BASE)


# 主榜车系三电分（10 分制绝对分）的软上限。v10.16.0：上轮只给规则分/逐配置分加了
# soft_ceiling，主榜「候选池 scores → 电耗效率 → 续航达成率」这条链路仍用 min(10,..)
# 硬顶，海狮06EV/小鹏G6 又顶到 10.0。同一把尺子：knee 9.3 以下原样，以上渐近 9.5。
MAIN_PT_KNEE = 9.3
MAIN_PT_CAP = 9.5
# v10.73 实测闸门（用户 2026-11-25「小鹏G6 三电 9.5 这么高合理吗」）：
# 9.0 以上是"三电能效第一梯队"的结论，必须有一手实测达成率背书（L3 实测）。
# 只有官方 CLTC + 官方电耗的车，即使参数/规则分很高，上界压到 9.0——
# 这不是扣分，是"没有实测不得声称第一梯队"（与 CR 小样本不给最高评一致）。
MAIN_PT_UNVERIFIED_CAP = 9.0


def main_board_powertrain_cap(score: float, measured: bool = True) -> float:
    """主榜车系三电分软上限：消除效率+达成率叠加后的满分，单调保序。

    measured=False（无一手实测达成率）：上界压到 9.0。
    """
    if not measured:
        return round(min(float(score), MAIN_PT_UNVERIFIED_CAP), 2)
    return round(soft_ceiling(float(score), MAIN_PT_CAP, MAIN_PT_KNEE), 2)


def score_powertrain(s, new_rules: bool = False):
    """三电：补能速度 > 电池容量 > 电芯品牌；合计走软上限，不硬顶满分。"""
    raw, why = 0.0, []
    for _name, v, desc in powertrain_parts(s, new_rules=new_rules):
        raw += v
        why.append(desc)
    score = powertrain_soft_score(raw)
    why.append(
        f"硬件项合计 {raw:+.2f}，边际递减映射 {score - POWERTRAIN_BASE:+.2f}"
        f"（软上限 {POWERTRAIN_BASE + POWERTRAIN_SOFT_SPAN:.1f}，实测/达成率另行计入）"
    )
    return round(score, 2), why


def control_parts(s):
    """操控各加减项的分解（规则唯一出处，见 powertrain_parts 的同口径说明）。

    2026-11-22 重大口径修正（用户举证：宝马 i3 用弹簧悬架，操控却比很多空气悬架车好）：
      原规则把「悬架形式」当**操控好坏**的证据——前双叉臂 +1.0、后多连杆 +0.5、
      后扭力梁 −0.6。问题是**悬架形式是结构配置，不是操控结论**：
        · 悬架形式好 ≠ 调校好（同一副双叉臂可以调成很软也可以很硬）
        · 悬架形式普通 ≠ 操控差（i3 前双球节弹簧减振支柱 + 后五连杆，
          麋鹿 75.7km/h；iX3 麋鹿 71km/h，与燃油 X3 仅差 1km/h，转向虚位 0.05rad）
      所以悬架形式**不再加分**，只保留「明显短板」的单向约束。

    改后的分工：
      · **悬架形式 = 结构上限约束**：只对明确短板减分（后扭力梁 −0.3，减半），
        好结构不再加分——这是「不因没查到就判差，也不因配置好就判好」；
      · **实测证据 = 操控维主证据**：麋鹿/侧倾/制动等可核验实测走
        experience_facts（independent_test 权重最高），由 experience_score 调整；
      · **驱动形式与零百 = 硬件口径**：保留（后驱/四驱、零百是明确的动力特性）。
    """
    parts = []
    fs = str(s.get("susp_front") or "")
    # 前悬架：好结构不加分（调校才是结论）；只在明显短板时提示
    if "扭力梁" in fs:
        parts.append(("前悬架", -0.3, "前扭力梁 −0.3（结构短板，非操控结论）"))
    rs = str(s.get("susp_rear") or "")
    if "扭力梁" in rs:
        # 后扭力梁是真实短板（后轴侧倾与循迹确实受影响），但只减半：
        # 调校得当仍可救回来，不能仅凭结构判差
        parts.append(("后悬架", -0.3, "后扭力梁 −0.3（结构短板，非操控结论）"))
    dr = str(s.get("drive") or "")
    if "四驱" in dr:
        parts.append(("驱动", 0.7, "四驱 +0.7"))
    elif "后驱" in dr:
        parts.append(("驱动", 0.4, "后驱 +0.4"))
    z = _n(s.get("zero_to_100_s"))
    if z is not None:
        # v10.15.2（审计 P1-3）：零百是「动力」不是「操控」，降权（原 +0.8/+0.3/−0.5）。
        # 横向动态（麋鹿/侧倾/制动）才是操控主证据，走 experience_score。
        if z <= 5:
            parts.append(("零百", 0.4, f"零百 {z:g}s +0.4（动力参考，降权）"))
        elif z <= 7:
            parts.append(("零百", 0.2, f"零百 {z:g}s +0.2（动力参考，降权）"))
        elif z > 9:
            parts.append(("零百", -0.3, f"零百 {z:g}s −0.3（动力参考，降权）"))
    return parts


def score_control(s):
    """操控：实测证据为主（走 experience_facts），硬件口径只给参考。

    诚实边界：**悬架形式不构成绩控结论**——同一副悬架调校差异巨大，
    更好的结构不等于更好的操控（宝马 i3/iX3 用弹簧悬架，麋鹿成绩与同级
    空气悬架车相当甚至更好）。操控维的加分依据是**可核验实测**。
    """
    base, why = 6.8, []
    for _name, v, desc in control_parts(s):
        base += v
        why.append(desc)
    return base, why


def space_parts(s, new_rules: bool = False):
    """空间维规则项分解（规则唯一出处）。

    **业内惯例 + 大众认知的拍板（2026-11-22）**：
    汽车之家/懂车帝的参数对比与第三方横评，都把「空间」拆成两块各自给分：
      ① **乘坐空间**——轴距（客观尺寸）+ 得房率/后排腿部（真实表现）
      ② **装载空间**——后备厢/前备箱容积
    家用 SUV/MPV 买家两者都看：「后排能坐几个人」和「能装几个行李箱」是两个
    不同的实用诉求，**都属于空间**。所以这里把轴距与后备厢容积作为**两个独立子项**
    分别进 space 维：
      · 不用容积去推断乘坐空间（那是错误因果——溜背造型容积大但乘坐空间一般）；
      · 也不把二者混成一个分，页面同时披露，读者自己区分；
      · 容积项幅度刻意小于轴距项：容积差异对"空间体验"的影响弱于轴距，
        且容积常由造型（溜背/掀背/尾门开口）决定，判据更软。

    轴距区间沿用 v9.x 起的标定；装载区间按家用车装载能力的常见分档：
      ≥800L 大型装载能力 / 600–800 充裕 / 450–600 够用 / <350 局促。
    """
    parts = []
    wb = _n(s.get("wheelbase_mm"))
    if wb is not None:
        if wb >= 3000:
            parts.append(("轴距", 1.6, f"轴距 {wb:g} +1.6"))
        elif wb >= 2900:
            parts.append(("轴距", 1.2, f"轴距 {wb:g} +1.2"))
        elif wb >= 2800:
            parts.append(("轴距", 0.6, f"轴距 {wb:g} +0.6"))
        elif wb < 2700:
            parts.append(("轴距", -1.0, f"轴距 {wb:g} −1.0"))
    tr = _n(s.get("trunk_l"))
    if tr is not None:
        if tr >= 800:
            parts.append(("装载", 0.5, f"后备厢 {tr:g}L +0.5"))
        elif tr >= 600:
            parts.append(("装载", 0.3, f"后备厢 {tr:g}L +0.3"))
        elif tr >= 450:
            parts.append(("装载", 0.1, f"后备厢 {tr:g}L +0.1"))
        elif tr < 350:
            parts.append(("装载", -0.3, f"后备厢 {tr:g}L −0.3"))
    seats = _n(s.get("seats"))
    if seats is not None and seats >= 6:
        parts.append(("座位", 0.4, "六座 +0.4"))
    if "frunk" in _enabled_set(new_rules):
        parts.extend(frunk_parts(s))
    return parts


def score_space(s, new_rules: bool = False):
    """空间：轴距（乘坐）+ 后备厢容积（装载）双判，座位数加成。"""
    base, why = 6.4, []
    for _name, v, desc in space_parts(s, new_rules=new_rules):
        base += v
        why.append(desc)
    return base, why


def score_control(s):
    """操控：悬架形式与驱动形式是硬信息，零百是软信息。"""
    base, why = 6.8, []
    for _name, v, desc in control_parts(s):
        base += v
        why.append(desc)
    return base, why


def score_safety(s):
    """安全：有没有官方碰撞成绩是分水岭，没有就降权而不是判劣。"""
    base, why = 7.0, []
    nc = _n(s.get("cncap_pct"))
    if nc is not None:
        if nc >= 90:
            base += 1.6
            why.append(f"C-NCAP {nc:g}% +1.6")
        elif nc >= 85:
            base += 1.0
            why.append(f"C-NCAP {nc:g}% +1.0")
        else:
            base += 0.4
            why.append(f"C-NCAP {nc:g}% +0.4")
    else:
        base -= 0.7
        why.append("无官方碰撞成绩 −0.7（降权，不判劣）")
    if s.get("cell_to_body") is True:
        base += 0.5
        why.append("电池车身一体化 +0.5")
    hs = _n(s.get("high_strength_pct"))
    if hs is not None and hs >= 70:
        base += 0.4
        why.append(f"高强钢 {hs:g}% +0.4")
    return base, why


# 车机硬件上限（v10.15.2 · 审计 P0-3，2026-11-22）
# 原规则 8295 +1.4、8775 +1.2、8155 +0.8，屏幕≥15″ +0.4、语音大模型 +0.3，
# 光看配置单可到 9.1。J.D. Power 2026 TXI：智能座舱投诉总量最高，副驾屏 21.3 PP100、
# 35% 车主从未使用；「更多功能≠更好体验」，用户最满意的是无感稳定而非大屏堆料。
# 现把芯片降为上限参考（封顶 +0.6），屏幕尺寸不再直接加分（多屏可能是问题源），
# 流畅度/误唤醒等体验证据走 experience_score。
CABIN_HW_CAP = 0.6


def score_cabin(s):
    """车机：芯片是能力上限参考，流畅度/稳定性才是主证据（experience_score）。"""
    base, why = 7.0, []
    chip = str(s.get("cabin_chip") or "")
    chip_raw = 0.0
    if "8295" in chip:
        chip_raw = 1.4
    elif "8155" in chip:
        chip_raw = 0.8
    elif "8775" in chip:
        chip_raw = 1.2
    if chip_raw:
        hw = min(CABIN_HW_CAP, chip_raw)
        base += hw
        why.append(f"{chip} 芯片 +{chip_raw:g}，封顶 +{hw:g}（上限参考；流畅/稳定靠实测证据）")
    # 屏幕尺寸不再直接加分：大屏/多屏在 J.D. Power 2026 是问题最多技术之一。
    inch = _n(s.get("screen_inch"))
    if inch is not None and inch >= 15:
        why.append(f"{inch:g}″ 屏 +0（尺寸不构成体验优势；多屏可能是问题源）")
    if s.get("llm_voice") is True:
        why.append("语音大模型（能力参考，不计分；准确率靠口碑证据）")
    return base, why


def score_value(s, price, peer_prices):
    """性价比：同榜价格中位数 vs 本车价。只在这一维用相对位置，因为它本质是相对的。"""
    base, why = 6.5, []
    if price is None or not peer_prices:
        return None, ["缺价格，无法计算"]
    med = statistics.median(peer_prices)
    if med <= 0:
        return None, ["同榜价格中位数异常"]
    delta = (med - price) / med
    base += max(-1.8, min(2.2, delta * 4.0))
    why.append(f"同榜中位 {med:g} 万，本车 {price:g} 万（{delta:+.0%}，{base - 6.5:+.1f}）")
    return base, why


def score_car(spec, price, peer_prices):
    out, reasons, imputed = {}, {}, []
    for dim, fn in (("adas", score_adas), ("powertrain", score_powertrain),
                    ("space", score_space), ("control", score_control),
                    ("safety", score_safety), ("cabin", score_cabin)):
        v, why = fn(spec)
        out[dim], reasons[dim] = round(max(0.0, min(10.0, v)), 1), why
    v, why = score_value(spec, price, peer_prices)
    if v is None:
        imputed.append("value")
        out["value"] = None
        reasons["value"] = why
    else:
        out["value"] = round(max(0.0, min(10.0, v)), 1)
        reasons["value"] = why
    # 参数缺失统计：某一维完全没有加减项命中，说明该维参数基本没填
    for dim, why in reasons.items():
        hits = [w for w in why if "+" in w or any(k in w for k in ("−", "无官方"))]
        if len(hits) <= 1 and dim != "safety":
            imputed.append(dim)
    return out, reasons, sorted(set(imputed))


def selftest() -> int:
    """锁死两条口径（2026-11-22）：
      ① 电芯按「企业能力 × 技术路线」分级，不是品牌白名单；
      ② 悬架形式不加分（结构约束），好结构与普通结构同分。
    """
    # ① 电芯分级
    t1 = cell_tier_of("宁德时代")
    t2 = cell_tier_of("亿纬锂能", "大圆柱")
    t3 = cell_tier_of("苏州清陶")            # 不在表内 → unknown
    t4 = cell_tier_of("国轩高科/亿纬动力/中创新航")   # 混装取最高
    assert t1["tier"] == "tier1", f"宁德应 tier1: {t1}"
    assert t2["tier"] == "tier1", f"亿纬(圆柱)应 tier1: {t2}"
    assert t3["tier"] == "unknown", f"表外电芯应 unknown: {t3}"
    assert t3["points"] == 0.0, "表外电芯不应加分"
    assert t4["tier"] == "tier1", f"混装取最高应 tier1: {t4}"
    # 路线优先：非圆柱的亿纬仍是 tier1（企业档位），但文本要写明路线
    assert "圆柱" in t2["text"] or "亿纬" in t2["text"], f"路线信息应写进依据: {t2['text']}"
    # ② 悬架不加分：好结构 vs 普通结构，规则分必须相同
    good = control_parts({"susp_front": "前双叉臂", "susp_rear": "后五连杆",
                          "drive": "后置后驱", "zero_to_100_s": 5.1})
    normal = control_parts({"susp_front": "前麦弗逊", "susp_rear": "后多连杆",
                            "drive": "后置后驱", "zero_to_100_s": 5.1})
    assert sum(v for _, v, _ in good) == sum(v for _, v, _ in normal), \
        "悬架形式不应影响操控规则分（结构约束，不是操控结论）"
    # 真短板仍减分（减半）
    weak = control_parts({"susp_rear": "后扭力梁", "drive": "前置前驱"})
    w = sum(v for _, v, _ in weak)
    assert w < 0, "后扭力梁是真实短板，应减分"
    assert w >= -0.5, f"后扭力梁减分应减半（-0.3），实际 {w}"
    # ③ 智驾硬件封顶 +2.0（审计 P0-2）：满配硬件不能把基线 5.0 顶到 10.2
    full, _ = score_adas({"adas_lidar": True, "adas_tops": 508,
                          "adas_city_noa": True, "adas_highway_noa": True})
    assert full <= 5.0 + ADAS_HW_CAP, f"智驾硬件应封顶 +{ADAS_HW_CAP}，实际 {full}"
    assert full == 7.0, f"满配硬件应 5.0+2.0=7.0，实际 {full}"
    # ④ 车机去堆料（审计 P0-3）：屏幕尺寸不加分、芯片封顶 +0.6
    big, _ = score_cabin({"cabin_chip": "8295", "screen_inch": 15.6, "llm_voice": True})
    small, _ = score_cabin({"cabin_chip": "8295"})
    assert big == small == 7.0 + CABIN_HW_CAP, \
        f"屏幕/语音不应影响车机规则分（大屏不是体验优势），big={big} small={small}"
    # ⑤ 电池容量去双计（审计 P1-1）：同 kwh 不同价，规则分必须相同（价格只归 value 维）
    cap_a = powertrain_parts({"kwh": 80, "price": 15})
    cap_b = powertrain_parts({"kwh": 80, "price": 35})
    va = sum(v for n, v, _ in cap_a if n == "电池容量")
    vb = sum(v for n, v, _ in cap_b if n == "电池容量")
    assert va == vb, f"电池容量项不应含价格分母（价格归 value），15万={va} 35万={vb}"
    # ⑥ 三电软上限（用户「三电满分太夸张」）：硬件项堆满也不能硬顶 10.0，
    #    且必须保序（顶配分 > 中配分 > 低配分）。
    full = score_powertrain({"platform_800v": True, "charge_10_80_min": 10,
                             "cell_brand": "宁德时代", "kwh": 103, "range_km": 750,
                             "max_power_kw": 320, "battery_cooling": "直冷"})[0]
    mid = score_powertrain({"platform_800v": True, "charge_10_80_min": 15,
                            "cell_brand": "中创新航", "kwh": 75, "range_km": 650,
                            "max_power_kw": 250, "battery_cooling": "液冷"})[0]
    low = score_powertrain({"charge_10_80_min": 40, "kwh": 55, "range_km": 480,
                            "max_power_kw": 150})[0]
    assert full < 9.5, f"满配三电不应到 10.0 硬顶，实际 {full}"
    assert full > mid > low, f"软上限必须保序：full={full} mid={mid} low={low}"
    assert powertrain_soft_score(0.0) == POWERTRAIN_BASE, "零项应为基线 6.0"
    assert powertrain_soft_score(3.0) > powertrain_soft_score(2.0) > POWERTRAIN_BASE, \
        "软上限必须单调递增"
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--specs", help="配置参数 json：{车型: {参数}}")
    ap.add_argument("--candidates")
    ap.add_argument("--selftest-only", dest="_selftest_only", action="store_true")
    ap.add_argument("--out")
    ap.add_argument("--only", help="只比对这些车型（逗号分隔）")
    a = ap.parse_args()
    if a.selftest:
        try:
            selftest()
            print("spec_score selftest OK")
            return 0
        except AssertionError as e:
            print(f"[FAIL] {e}")
            return 1

    specs = json.load(open(a.specs, encoding="utf-8"))
    cands = json.load(open(a.candidates, encoding="utf-8"))["candidates"]
    only = {x.strip() for x in (a.only or "").split(",") if x.strip()}
    by = {c["model"]: c for c in cands}

    # value 必须按「同榜/同级别」比价：拿中大型车去和全池（含大量中型车）中位数比，
    # 会让整个榜的车都被判成「贵」，这是口径错误而不是结论。
    from collections import defaultdict
    by_cls = defaultdict(list)
    for c in cands:
        tp = (c.get("trim") or {}).get("price")
        if tp:
            by_cls[str(c.get("cls"))].append(float(tp))
    prices = sorted({p for v in by_cls.values() for p in v})   # 兜底用

    rows = []
    for model, spec in specs.items():
        c = by.get(model)
        if not c:
            continue
        if only and model not in only:
            continue
        price = (c.get("trim") or {}).get("price")
        peer = by_cls.get(str(c.get("cls"))) or prices
        comp, reasons, imp = score_car(spec, float(price) if price else None, peer)
        manual = c.get("scores") or {}
        diffs = {d: (round(comp[d] - float(manual[d]), 1)
                     if comp.get(d) is not None and manual.get(d) is not None else None)
                 for d in DIMS}
        big = {d: v for d, v in diffs.items() if v is not None and abs(v) >= 0.5}
        rows.append({"model": model, "comp": comp, "manual": manual,
                     "diffs": diffs, "big": big, "imputed": imp, "reasons": reasons})

    L = ["# 配置驱动打分 vs 人工打分", ""]
    L.append("> 左侧是按固定规则从配置参数算出来的分，右侧是原来人工给的分。")
    L.append("> 规则写在 `spec_score.py` 里，每一维是「基线 + 加减项」，可以逐条复核。")
    L.append("")
    L.append(f"- 本次比对 **{len(rows)}** 款；参数齐全足以计算的有 "
             f"**{sum(1 for r in rows if not r['imputed'])}** 款。")
    L.append("")
    L.append("| 车型 | " + " | ".join(DIMS) + " | 差异≥0.5 的维度 |")
    L.append("|" + "---|" * (len(DIMS) + 2))
    for r in sorted(rows, key=lambda x: -len(x["big"])):
        cells = []
        for d in DIMS:
            cv, mv = r["comp"].get(d), r["manual"].get(d)
            if cv is None:
                cells.append("—")
            else:
                star = "*" if d in r["imputed"] else ""
                mark = "**" if mv is not None and abs(cv - float(mv)) >= 0.5 else ""
                cells.append(f"{mark}{cv:g}{star}{mark}")
        bigs = "、".join(f"{d}{v:+.1f}" for d, v in r["big"].items()) or "—"
        L.append(f"| {r['model']} | " + " | ".join(cells) + f" | {bigs} |")
    L.append("")
    L.append("> 加粗＝配置分与人工分差 ≥0.5；`*`＝该维参数不足，分数接近基线，**不构成结论**。"
             "差得多不代表谁错，要看下面逐条依据。")
    L.append("")

    detailed = [r for r in rows if r["big"] or r["imputed"]]
    if detailed:
        L.append("## 逐款依据与差异解释")
        L.append("")
        for r in detailed:
            L.append(f"### {r['model']}")
            L.append("")
            for d, v in r["big"].items():
                cv, mv = r["comp"][d], r["manual"].get(d)
                L.append(f"- **{d}**：配置算 {cv:g}，人工 {mv}，差 {v:+.1f}。"
                         f"加减项：{'；'.join(r['reasons'][d])}")
            if r["imputed"]:
                L.append(f"- **参数不足**：{'、'.join(r['imputed'])} "
                         f"（这几维的加减项几乎没命中，分数接近基线，不构成结论）")
            L.append("")

    # 维度有效性：某一维若在本榜是常数，它在加权里等于没有权重
    L.append("## 维度有效性检查（这一节比分数本身重要）")
    L.append("")
    L.append("| 维度 | 均值 | 标准差 | 有效样本 | 判定 |")
    L.append("|---|---|---|---|---|")
    dead = []
    for d in DIMS:
        vals = [r["comp"][d] for r in rows if r["comp"].get(d) is not None]
        if len(vals) < 3:
            L.append(f"| {d} | — | — | {len(vals)} | 样本不足 |")
            continue
        mu = sum(vals) / len(vals)
        sd = statistics.pstdev(vals)
        if sd < 0.15:
            verdict = "**无区分度：该维在本榜是常数，权重实际失效**"
            dead.append((d, mu, sd))
        elif sd < 0.35:
            verdict = "区分度弱"
        else:
            verdict = "有效"
        L.append(f"| {d} | {mu:.1f} | {sd:.2f} | {len(vals)} | {verdict} |")
    L.append("")
    if dead:
        L.append("**这一栏是本次比对最重要的产出**：")
        for d, mu, sd in dead:
            L.append(f"- `{d}` 全部落在 {mu:.1f}（标准差 {sd:.2f}）。"
                     f"它在本榜没有任何区分力，配置里给它的权重实际上被平均分给所有人。"
                     f"要么补数据让它有区分度，要么把这份权重让给别的维度。")
        L.append("")
        L.append("这不是打分规则的问题，是**数据缺失导致权重失效**——"
                 "和「这项配置不重要」完全是两件事，但榜单上看不出区别。")

    L.append("## 这套方法的边界")
    L.append("")
    L.append("1. **能配置化的只有「写进配置表的东西」**：激光雷达、800V、轴距、芯片型号。"
             "底盘调校、NVH、座椅舒适性、售后体验无法从参数推出，仍然只能人工判断。")
    L.append("2. **参数覆盖面是瓶颈**。这份 specs 里轴距、悬架形式、芯片型号大量缺失，"
             "缺失维度只能留在基线附近——`imputed` 列就是用来暴露这件事的，"
             "不能让「没填参数」变成「分数低」。")
    L.append("3. **value 维天然是相对的**：它按同榜价格中位数算，换一个榜就会变。"
             "所以它不能跨榜比较。")
    L.append("4. 建议的用法不是「用配置分替换人工分」，而是**用配置分给人工分做体检**："
             "差 0.5 以上就去看依据，确认是谁偏了。差得多的地方，往往就是人工打分里说不清的部分。")

    txt = "\n".join(L)
    print(txt)
    if a.out:
        open(a.out, "w", encoding="utf-8").write(txt + "\n")
        print(f"\n[ok] {a.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
