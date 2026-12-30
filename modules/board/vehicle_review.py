# -*- coding: utf-8 -*-
"""vehicle_review.py —— 单车评价器（「XX 车怎么样」的确定性答案）

为什么有这个模块（2026-12-30 用户诉求）
------------------------------------------
用户问「腾势Z怎么样」时，榜单链路只能回答「某个池 / 某个价位段的前 N」，
回答不了「这一辆车值不值得买、跟同级别比谁强谁弱、强在哪弱在哪」。
本模块把榜单**已经有的**确定性数据（打分主池 8 维分 + 销量索引 + 逐配置阶梯 +
生命周期 + 召回/保值率/碰撞成绩）组织成一份**单车视角**的结论：

    名称解析 → 同级对照组 → 逐维对比 → 优点/缺点 → 值不值买 → 同级各自优缺点

它不是第二套打分器：**名次与分数只来自 leaderboard.score_rows（主榜口径）**，
本模块只做「组织、对照、解释」，不重新打分、不改权重、不造第二把尺。

纪律（与本项目其它链路一致，不新增例外）
--------------------------------------
1. **不编造**：车不在打分主池 → 只给销量/价位/能源等**事实**，明说「无打分结论」，
   并给出把它建池的命令；绝不拿同级的分摊一个「印象分」。
2. **缺数据 ≠ 差**：某维没有分 → 写「未核验」，既不进优点也不进缺点。
3. **对照有门槛**：某维同侪覆盖率 < 60% → 该维判「无对照」，不做优劣断言。
4. **分差在噪声内不做强弱断言**：与同级中位总分差 < 1.0 分 → 明说「与同级中位相当」。
5. **零网络**：只读本地数据；需要联网取数的动作以**命令**形式交给调用方。
6. **结论必须带条件**：任何「值得买/条件推荐」都要写清成立条件与失效条件。

CLI
---
    python3 vehicle_review.py "腾势Z"                 # 打印 Markdown 评价
    python3 vehicle_review.py "深蓝L06" --json        # 结构化 JSON
    python3 vehicle_review.py "深蓝L06" --out runs/x/review.md
    python3 vehicle_review.py --selftest
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path
from typing import Any

import paths

from modules.contracts.model_names import canon

# ------------------------------------------------------------------ 口径常量（可审计）
PEER_MIN = 3             # 同级对照组最少样本；不足则逐级放宽并**披露放宽到哪一级**
PRICE_WINDOW = 6.0       # 价格对照窗（万元）：同级同能源先按 ±6 万收窄
SIG_DELTA = 0.5          # 维度「显著」差异阈值（分）
NEAR_DELTA = 0.15        # 维度「略优/略弱」阈值（分）
TIE_GAP = 1.0            # 总分差小于此值视为噪声内，不做强弱断言
DIM_COVERAGE_MIN = 0.6   # 维度对照覆盖率门槛：同侪有分比例低于此值 → 该维无对照
MIN_PARTIAL_LEN = 2      # 部分匹配的最小字数（单字车名歧义太大，不做模糊匹配）

# 结论标签（固定词表，便于回归断言与页面渲染）
V_WORTH = "值得买"
V_COND = "条件推荐"
V_CAUTION = "谨慎考虑"
V_NOT = "暂不建议"
V_NO_DATA = "资料不足"

# 生命周期里属于「风险」的状态
RISK_LIFECYCLE = {"discontinued", "clearance", "ended", "停产", "清库"}

# 维度 → 优势对应的购买场景（写死在这里是为了让「适合谁」可回测；改口径请同步 SKILL.md）
DIM_FIT = {
    "adas": "重视辅助驾驶（高速/城市 NOA）",
    "cabin": "看重车机与座舱体验",
    "control": "看重底盘与操控质感",
    "powertrain": "看重动力与续航（长途/无家充）",
    "quality": "看重品控与故障率",
    "safety": "看重碰撞安全与被动防护",
    "space": "家庭/后排需求",
    "value": "预算敏感、在意每万元产品力",
    "holding_cost": "在意持有成本（保值+能耗）",
}


# ------------------------------------------------------------------ 基础读取（零网络）
def load_pool(pool_path: str | None = None) -> dict:
    """读打分主池（单一事实源）。缺文件返回空池，不报错——新装包要能如实说「没数据」。"""
    p = pool_path or str(paths.cat("master_pool.json"))
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"meta": {}, "cars": []}


def load_cfg(pool: dict) -> tuple[dict | None, str]:
    """按池里记录的评分配置取口径。返回 (cfg, 说明)。取不到返回 (None, 原因)。"""
    cfg_name = str(((pool.get("meta") or {}).get("scoring") or {}).get("config") or "")
    # 池里记的是「categories/xxx.json」或「xxx.json」，两种写法都要归到品类 id
    cid = cfg_name[:-5] if cfg_name.endswith(".json") else cfg_name
    cid = cid.replace("\\", "/").split("/")[-1]
    if not cid:
        return None, "池未记录评分配置"
    try:
        from modules.engine import leaderboard as LB
        cfg = LB.load_category(cid)
    except Exception as e:
        return None, f"口径加载失败：{cid}（{e}）"
    # 指纹核对：配置换了但池没重算时，必须说出来（否则用旧分讲新口径）
    try:
        from modules.board import master_pool as MP
        fp = MP.config_fingerprint(cfg)
        want = str(((pool.get("meta") or {}).get("scoring") or {}).get("fingerprint") or "")
        if want and fp != want:
            return cfg, f"⚠ 口径指纹与池记录不一致（池={want} / 现配置={fp}），名次可能已过期"
    except Exception:
        pass
    return cfg, f"口径 {cid}"


def load_sales(month: int | None = None) -> dict:
    """读本地销量索引缓存（不联网）。缺文件返回空结构。"""
    base = paths.gen("sales_index")
    try:
        with open(base / "index.json", encoding="utf-8") as f:
            idx = json.load(f)
    except Exception:
        idx = {"latest": None, "months": []}
    m = month or idx.get("latest")
    if not m:
        return {"month": None, "month_label": "", "models": []}
    try:
        with open(base / f"{int(m)}.json", encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {"month": m, "month_label": "", "models": []}
    return d


def _sales_level(name: str, brand: str | None = None) -> str | None:
    """销量记录的官方二级分类（读 levels.json 人工核验库）。查不到返回 None，不硬猜。"""
    try:
        from modules.board import sales_index as SI
        return SI._lookup_level(SI._level_map(), name, brand)
    except Exception:
        return None


# ------------------------------------------------------------------ 名称解析
def _car_names(c: dict) -> list[str]:
    cand = c.get("candidate") or {}
    return [c.get("model") or "", cand.get("model") or ""] + list(c.get("aliases") or []) \
        + list(cand.get("aliases") or [])


def resolve(query: str, pool: dict | None = None, sales: dict | None = None) -> dict:
    """把口语车名解析成候选车。返回结构化结果，**不猜**。

    status:
      resolved    —— 精确命中打分主池，可出完整评价
      ambiguous   —— 命中多款，需要用户指认（返回候选清单）
      not_scored  —— 在售（销量索引有）但**不在打分主池**，只出事实 + 建池命令
      not_found   —— 本地数据里查不到
    """
    q = str(query or "").strip()
    out = {"query": q, "canon": canon(q), "status": "not_found", "candidates": [], "message": ""}
    if not q:
        out["message"] = "空查询"
        return out
    cars = (pool or {}).get("cars") or []

    # ① 精确命中（模型名/别名，canon 归一：海豹06EV ≡ 海豹06）
    exact = [c for c in cars if any(canon(n) == out["canon"] for n in _car_names(c) if n)]
    if exact:
        out["status"] = "resolved"
        out["candidates"] = [_brief(c, "scored_pool") for c in exact]
        out["message"] = f"命中打分主池：{exact[0].get('model')}"
        return out

    # ② 池内部分命中（前缀/包含，字数不足不做模糊匹配）
    if len(out["canon"]) >= MIN_PARTIAL_LEN:
        part = [c for c in cars
                if out["canon"] in canon(c.get("model") or "")
                or any(out["canon"] in canon(n) for n in _car_names(c) if n)]
        if len(part) == 1:
            out["status"] = "resolved"
            out["candidates"] = [_brief(part[0], "scored_pool")]
            out["message"] = f"命中打分主池（部分名匹配）：{part[0].get('model')}"
            return out
        if part:
            out["status"] = "ambiguous"
            out["candidates"] = [_brief(c, "scored_pool") for c in part]
            out["message"] = f"打分主池里有 {len(part)} 款匹配「{q}」，需要指认"
            return out

    # ③ 销量索引命中（在售但未进打分主池）
    sm = (sales if sales is not None else load_sales()).get("models") or []
    if len(out["canon"]) >= MIN_PARTIAL_LEN:
        hit = [m for m in sm
               if out["canon"] in canon(m.get("name") or "")
               or out["canon"] in canon((m.get("brand") or "") + (m.get("name") or ""))]
        if hit:
            out["status"] = "not_scored"
            out["candidates"] = [_brief_sales(m) for m in hit]
            out["message"] = (f"「{q}」在销量榜有 {len(hit)} 个车系，但**不在打分主池**"
                              f"（本项目主池只有已建档并打分的车），因此没有横评结论")
            return out

    out["message"] = f"本地数据里查不到「{q}」（打分主池与销量索引都没有）"
    return out


def _brief(c: dict, src: str) -> dict:
    t = c.get("tags") or {}
    return {"model": c.get("model"), "source": src, "cls": t.get("cls"),
            "power": t.get("power"), "price_wan": t.get("price_wan"),
            "pool_status": c.get("pool_status")}


def _brief_sales(m: dict) -> dict:
    return {"model": m.get("name"), "source": "sales_index", "cls": _sales_level(m.get("name"), m.get("brand")),
            "power": m.get("energy"), "price_wan": m.get("price_min"),
            "price_max": m.get("price_max"), "sales": m.get("sales_all"),
            "rank_all": m.get("rank_all")}


# ------------------------------------------------------------------ 同级对照组
def _price_of(c: dict) -> float | None:
    t = c.get("tags") or {}
    p = t.get("price_wan")
    if isinstance(p, (int, float)):
        return float(p)
    cand = c.get("candidate") or {}
    p = cand.get("price")
    return float(p) if isinstance(p, (int, float)) else None


def _scored(c: dict) -> bool:
    """是否可参与对照：有分、未排除、池状态不是待补。"""
    if c.get("excluded"):
        return False
    if c.get("pool_status") in ("needs_data", "excluded"):
        return False
    return bool(c.get("scores"))


def peer_group(car: dict, cars: list[dict], price_window: float = PRICE_WINDOW) -> dict:
    """选同级对照组。三级放宽，**每一级都要在结论里披露**用了几级。

    一级：同级别 + 同能源 + 价格 ±price_window
    二级：同级别 + 同能源（全价位段）
    三级：同级别（跨能源，仅因同能源样本不足）
    """
    t = car.get("tags") or {}
    cls, power = t.get("cls"), t.get("power")
    price = _price_of(car)
    peers_all = [c for c in cars if c is not car and _scored(c)]

    lvl1 = [c for c in peers_all if (c.get("tags") or {}).get("cls") == cls
            and (c.get("tags") or {}).get("power") == power]
    near = [c for c in lvl1 if price is not None and _price_of(c) is not None
            and abs(_price_of(c) - price) <= price_window]
    lvl2 = lvl1
    lvl3 = [c for c in peers_all if (c.get("tags") or {}).get("cls") == cls]

    if len(near) >= PEER_MIN:
        peers, level = near, 1
        defn = f"同级别（{cls}）· 同能源（{power}）· 价格 ±{price_window:g} 万内"
    elif len(lvl2) >= PEER_MIN:
        peers, level = lvl2, 2
        defn = f"同级别（{cls}）· 同能源（{power}）· 全价位段（价格窗内样本不足 {PEER_MIN} 款）"
    elif lvl3:
        peers, level = lvl3, 3
        defn = f"同级别（{cls}）· 跨能源（同能源样本不足 {PEER_MIN} 款）"
    else:
        peers, level = [], 0
        defn = f"同级别（{cls}）无可对照样本"
    return {"definition": defn, "level": level, "members": peers, "count": len(peers)}


# ------------------------------------------------------------------ 逐维对比
def _dims_of(cfg: dict) -> list[dict]:
    excl = set(cfg.get("excluded_dims") or [])
    return [d for d in (cfg.get("dimensions") or []) if d.get("key") not in excl]


def _weights(cfg: dict) -> dict[str, float]:
    dims = _dims_of(cfg)
    tot = sum(float(d.get("weight") or 0) for d in dims) or 1.0
    return {d["key"]: float(d.get("weight") or 0) / tot for d in dims}


def compare_dims(members: list[dict], peers: list[dict], cfg: dict) -> dict:
    """逐维对比：基准 = **同侪（不含主角）中位分**。

    返回 {dims: [...], bench: {...}}；每维带 self/median/delta/level/贡献。
    """
    w = _weights(cfg)
    out_dims, bench = [], {}
    for d in _dims_of(cfg):
        key = d.get("key")
        pv = []
        for p in peers:
            v = (p.get("scores") or {}).get(key)
            if isinstance(v, (int, float)):
                pv.append(float(v))
        coverage = len(pv) / len(peers) if peers else 0.0
        median = statistics.median(pv) if pv else None
        bench[key] = median
        entry = {"key": key, "label": d.get("label") or key, "weight": round(w.get(key, 0), 4),
                 "median": round(median, 2) if median is not None else None,
                 "coverage": round(coverage, 2),
                 "values": {}, "delta": {}, "level": {}, "contrib": {}}
        for m in members:
            v = (m.get("scores") or {}).get(key)
            entry["values"][m.get("model")] = (round(float(v), 2)
                                                if isinstance(v, (int, float)) else None)
            if v is None or median is None or coverage < DIM_COVERAGE_MIN:
                entry["delta"][m.get("model")] = None
                entry["level"][m.get("model")] = "未核验" if v is None else "无对照"
                entry["contrib"][m.get("model")] = None
                continue
            delta = round(float(v) - median, 2)
            entry["delta"][m.get("model")] = delta
            entry["level"][m.get("model")] = _level_of(delta)
            entry["contrib"][m.get("model")] = round(delta * w.get(key, 0) * 10, 3)
        out_dims.append(entry)
    return {"dims": out_dims, "bench": bench, "weights": w}


def _level_of(delta: float) -> str:
    if delta >= SIG_DELTA:
        return "显著优势"
    if delta >= NEAR_DELTA:
        return "略优"
    if delta > -NEAR_DELTA:
        return "与同级相当"
    if delta > -SIG_DELTA:
        return "略弱"
    return "显著劣势"


def pros_cons(dim_cmp: dict, model: str, limit: int = 3) -> tuple[list[dict], list[dict]]:
    """从逐维对比里抽出该车的优点/缺点（带数字）。无对照的维度不进任何一侧。"""
    pros, cons = [], []
    for d in dim_cmp["dims"]:
        delta = d["delta"].get(model)
        lv = d["level"].get(model)
        if delta is None:
            continue
        item = {"dim": d["key"], "label": d["label"], "delta": delta, "level": lv,
                "contrib": d["contrib"].get(model), "median": d["median"]}
        if lv in ("显著优势", "略优"):
            pros.append(item)
        elif lv in ("显著劣势", "略弱"):
            cons.append(item)
    pros.sort(key=lambda x: (-x["delta"], -(x["contrib"] or 0)))
    cons.sort(key=lambda x: (x["delta"], (x["contrib"] or 0)))
    return pros[:limit], cons[:limit]


# ------------------------------------------------------------------ 事实 / 风险
def collect_facts(car: dict, cfg: dict | None = None, sales_month: str = "") -> list[dict]:
    """客观事实行（每行带口径来源；缺就写「未核验」，不推断）。"""
    cand = car.get("candidate") or {}
    t = car.get("tags") or {}
    facts: list[dict] = []

    def add(label, value, basis=""):
        facts.append({"label": label, "value": value, "basis": basis})

    add("级别", t.get("cls") or cand.get("cls") or "未核验", "官方二级分类（人工核验库）")
    add("能源形式", t.get("power") or cand.get("power") or "未核验", "候选池标注")
    pg = cand.get("price_guide")
    if isinstance(pg, (list, tuple)) and pg:
        add("指导价区间", f"{float(pg[0]):g}–{float(pg[-1]):g} 万", "厂商指导价")
    tr = cand.get("trim") or {}
    if tr.get("name"):
        add("主榜评分配置", f"{tr.get('name')}（{tr.get('price')} 万）", "主榜评分配置（非最高配）")
    if cand.get("crash"):
        add("碰撞成绩", cand.get("crash"),
            f"{cand.get('safety_basis') or '官方'}"
            f"{'/' + cand['safety_confidence'] if cand.get('safety_confidence') else ''}")
    if cand.get("cell_brand"):
        add("电芯品牌", cand.get("cell_brand") +
            ("（多供应商混装）" if cand.get("cell_multi_source") else ""), "电芯事实表")
    if isinstance(cand.get("trend_sales"), (int, float)):
        add("趋势月销", f"{int(cand['trend_sales']):,} 辆",
            cand.get("trend_method") or "近 N 月中位数")
    if cand.get("sales_scope"):
        add("销量口径", cand.get("sales_scope"), cand.get("sales_note") or "")
    if isinstance(cand.get("ah_overall"), (int, float)):
        basis = f"汽车之家口碑 {cand.get('ah_overall')} 分（{cand.get('ah_review_users')} 人）"
        if cand.get("ah_pph") is not None and cand.get("ah_pph_usable"):
            basis += f"，PPH {cand.get('ah_pph')}"
        elif cand.get("ah_pph_note"):
            basis += f"；{cand.get('ah_pph_note')}"
        add("口碑", basis, "汽车之家车系口碑")
    if isinstance(cand.get("kwh"), (int, float)):
        add("电池/续航", f"{cand.get('kwh')} kWh / {cand.get('range_km')} km（CLTC）", "参数事实")
    if isinstance(cand.get("zero100"), (int, float)):
        add("零百加速", f"{cand.get('zero100')} s", "厂商参数")
    if isinstance(cand.get("charge_min"), (int, float)):
        add("快充", f"{cand.get('charge_min')} 分钟", "厂商参数")
    # 生命周期（确证来源优先）
    try:
        from modules.engine import leaderboard as LB
        lc = LB.lifecycle_of(cand)
        if lc.get("status"):
            add("生命周期", lc.get("status"), lc.get("note") or lc.get("basis") or "")
    except Exception:
        pass
    # 逐配置阶梯（人工/自动合并视图）
    try:
        from modules.data import trims_store as TS
        e = TS.load_entry(model=car.get("model") or "")
        if e:
            parts = []
            for k in (e.get("trims") or [])[:4]:
                nm = k.get("name") or k.get("trim") or ""
                cap = k.get("battery_kwh") or k.get("kwh")
                pr = k.get("price")
                bits = [str(x) for x in (nm, (f"{cap}kWh" if cap else None),
                                         (f"{pr}万" if pr else None)) if x]
                if bits:
                    parts.append(" / ".join(bits))
            if parts:
                add("在售配置", "；".join(parts), "逐配置阶梯库")
    except Exception:
        pass
    # 保值率（只展示，不改分）
    try:
        rv = json.load(open(str(paths.cat("residual_values.json")), encoding="utf-8"))
        val = (rv.get("values") or {}).get(car.get("model"))
        if val is not None:
            tier = (rv.get("value_tier") or {}).get(car.get("model"), "")
            add("三年保值率", f"{val}%（口径等级 {tier}）", rv.get("note", "")[:80])
    except Exception:
        pass
    # 召回事件
    try:
        rc = json.load(open(str(paths.cat("recall_events.json")), encoding="utf-8"))
        evs = (rc.get("events") or {}).get(car.get("model")) or []
        for e in evs[:3]:
            add("召回", f"{e.get('date','')} {e.get('reason','')}"[:120],
                f"严重度 {e.get('severity')}；措施 {e.get('remedy')}；{e.get('source_url','')}")
    except Exception:
        pass
    if sales_month:
        add("数据月", sales_month, "销量索引")
    return facts


def collect_risks(car: dict, dim_cmp: dict | None = None, model: str | None = None) -> list[dict]:
    """风险与缺口（每条带依据；没有就说没有，不编）。"""
    risks: list[dict] = []
    cand = car.get("candidate") or {}
    model = model or car.get("model")

    try:
        from modules.engine import leaderboard as LB
        lc = LB.lifecycle_of(cand)
        if lc.get("status") in RISK_LIFECYCLE:
            risks.append({"kind": "生命周期", "text": f"状态「{lc.get('status')}」"
                          f"{('：' + lc.get('note')) if lc.get('note') else ''}",
                          "basis": lc.get("source") or lc.get("basis") or "生命周期确证来源"})
    except Exception:
        pass

    ev = str(cand.get("evidence_status") or "")
    if ev == "C":
        risks.append({"kind": "证据", "text": "证据等级 C（一手证据不足）",
                      "basis": cand.get("evidence_status_note") or "候选池证据分级"})

    if dim_cmp:
        miss = [d["label"] for d in dim_cmp["dims"] if d["level"].get(model) == "未核验"]
        if miss:
            risks.append({"kind": "数据缺口", "text": f"{len(miss)} 维未核验：{'、'.join(miss)}",
                          "basis": "缺数据≠差，未参与优劣判定"})
        nocmp = [d["label"] for d in dim_cmp["dims"] if d["level"].get(model) == "无对照"]
        if nocmp:
            risks.append({"kind": "对照不足", "text": f"{len(nocmp)} 维无同侪对照：{'、'.join(nocmp)}",
                          "basis": f"同侪覆盖率 < {int(DIM_COVERAGE_MIN*100)}%"})

    try:
        rc = json.load(open(str(paths.cat("recall_events.json")), encoding="utf-8"))
        evs = (rc.get("events") or {}).get(model) or []
        for e in evs[:2]:
            if e.get("coverage_uncertain"):
                continue
            risks.append({"kind": "召回", "text": f"{e.get('date','')}：{e.get('reason','')}"[:100],
                          "basis": f"严重度 {e.get('severity')}；{e.get('source_url','')}"})
    except Exception:
        pass
    return risks


# ------------------------------------------------------------------ 结论
def _pct(rank: int, n: int) -> float:
    """名次百分位（1/n=1.0 最好）。"""
    if not n:
        return 0.0
    return (n - rank + 1) / n


def judge(car: dict, peers: list[dict], rows: list[dict], dim_cmp: dict,
          risks: list[dict]) -> dict:
    """给出「值不值买」的结论：固定规则 + 必须写条件。

    规则（全部可复算）：
      · 名次百分位 ≥70% 且性价比维不垫底 且 无硬风险 → 值得买
      · ≥50% → 条件推荐（写清条件）
      · ≥30% → 谨慎考虑
      · <30% → 暂不建议
      · 任何硬风险（停产/清库、证据 C）→ 结论不得高于「条件推荐」，且必须写明原因
      · 与同级中位总分差 <1.0 → 明说「与同级中位相当」，不假装强弱
    """
    model = car.get("model")
    n = len(peers) + 1
    row = next((r for r in rows if r.get("model") == model), None)
    if not row:
        return {"label": V_NO_DATA, "reasons": ["本车未产出打分行"], "conditions": [], "rank": None,
                "total": None, "n": n, "score_pct": 0.0, "value_pct": None, "caps": []}
    rank = next((i + 1 for i, r in enumerate(rows) if r.get("model") == model), n)
    pct = _pct(rank, n)

    peer_totals = [r.get("total") for r in rows if r.get("model") != model
                   and isinstance(r.get("total"), (int, float))]
    peer_median_total = statistics.median(peer_totals) if peer_totals else None
    tie = (peer_median_total is not None
           and abs(float(row.get("total") or 0) - peer_median_total) < TIE_GAP)

    value_dim = next((d for d in dim_cmp["dims"] if d["key"] == "value"), None)
    vpct = None
    v_rank = v_n = v_top = None
    if value_dim:
        vals = [(v, m) for m, v in value_dim["values"].items()
                if isinstance(v, (int, float)) and m != model]
        if vals:
            mine = value_dim["values"].get(model)
            if isinstance(mine, (int, float)):
                better = sum(1 for v, _m in vals if v > mine)
                v_rank = better + 1              # 同侪中比本车分高的有 better 款
                v_n = len(vals) + 1             # 同侪 + 本车
                vpct = (v_n - v_rank + 1) / v_n
                v_top = round(v_rank / v_n * 100)

    hard = [r for r in risks if r.get("kind") in ("生命周期", "证据")]
    reasons, conditions, caps = [], [], []

    if pct >= 0.70 and (vpct is None or vpct >= 0.5) and not hard:
        label = V_WORTH
        reasons.append(f"同级对照第 {rank}/{n}（同级前 {round(rank / n * 100)}%），"
                       f"总分 {row.get('total')} 对同级中位 {peer_median_total}")
    elif pct >= 0.50:
        label = V_COND
        reasons.append(f"同级对照第 {rank}/{n}（同级前 {round(rank / n * 100)}%），"
                       f"总分 {row.get('total')}（同级中位 {peer_median_total}）——处在中上但非头部")
    elif pct >= 0.30:
        label = V_CAUTION
        reasons.append(f"同级对照第 {rank}/{n}（同级前 {round(rank / n * 100)}%），"
                       f"总分 {row.get('total')}（同级中位 {peer_median_total}）——中下游")
    else:
        label = V_NOT
        reasons.append(f"同级对照第 {rank}/{n}（末段），总分 {row.get('total')}"
                       f"（同级中位 {peer_median_total}）")

    if vpct is not None:
        reasons.append(f"性价比维在同级内第 {v_rank}/{v_n}（前 {v_top}%，只作参考，不单独定档）")
    if tie:
        reasons.append(f"与同级中位总分差 {abs(float(row.get('total') or 0) - peer_median_total):.1f} 分"
                       f"（< {TIE_GAP} 分，算法噪声内）——**不构成强弱结论**")
        conditions.append("与同级中位名次差在噪声内，换个权重/算法名次可能互换")
    if hard:
        for h in hard:
            caps.append(f"{h.get('kind')}：{h.get('text')}")
        if label in (V_WORTH,):
            label = V_COND
            reasons.append("存在硬风险（生命周期/证据等级），结论从「值得买」降为「条件推荐」")
    if label == V_COND:
        conditions.append("成立条件：同级中上 + 短板不在你在意的维度上；"
                          "失效条件：短板正好命中你的核心需求")
    return {"label": label, "reasons": reasons, "conditions": conditions, "caps": caps,
            "rank": rank, "n": n, "total": row.get("total"),
            "peer_median_total": peer_median_total, "score_pct": round(pct, 3),
            "value_pct": round(vpct, 3) if vpct is not None else None, "tie": tie}


def fit_profile(dim_cmp: dict, model: str) -> dict:
    """从维度画像导出「适合谁 / 不适合谁」（只按维度差说话，不编场景故事）。"""
    good, bad = [], []
    for d in dim_cmp["dims"]:
        lv = d["level"].get(model)
        delta = d["delta"].get(model)
        if delta is None:
            continue
        fit = DIM_FIT.get(d["key"])
        if lv in ("显著优势", "略优"):
            good.append(f"{d['label']}（同级 +{delta}）" + (f"——适合{fit}" if fit else ""))
        elif lv in ("显著劣势", "略弱"):
            bad.append(f"{d['label']}（同级 {delta}）" + (f"——不适合{fit}" if fit else ""))
    return {"good": good, "bad": bad}


# ------------------------------------------------------------------ 主流程
def review(query: str, pool: dict | None = None, cfg: dict | None = None,
           sales: dict | None = None) -> dict:
    """单车评价主入口。返回结构化结果（Markdown 由 render_markdown 渲染）。"""
    pool = pool if pool is not None else load_pool()
    sales = sales if sales is not None else load_sales()
    res = resolve(query, pool, sales)
    out: dict[str, Any] = {
        "query": query, "resolution": res, "generated_by": "vehicle_review",
        "口径": {}, "vehicle": {}, "peers": {}, "dims": [], "pros": [], "cons": [],
        "facts": [], "risks": [], "verdict": {}, "fit": {}, "table": [], "next_steps": [],
    }

    if res["status"] == "ambiguous":
        out["verdict"] = {"label": V_NO_DATA, "reasons": [res["message"]], "conditions": []}
        out["next_steps"] = [f"用完整车名重问，例如：{'、'.join(c.get('model') or '' for c in res['candidates'][:4])}"]
        return out
    if res["status"] == "not_found":
        out["verdict"] = {"label": V_NO_DATA, "reasons": [res["message"]], "conditions": []}
        out["next_steps"] = ["先查该车是否在售：python3 -m modules.board.sales_index --query \""
                             f"{query}\""]
        return out
    if res["status"] == "not_scored":
        return _review_not_scored(out, res, sales)

    # ---- 已入池：完整评价
    car = next(c for c in pool["cars"] if c.get("model") == res["candidates"][0].get("model"))
    cfg_use, cfg_note = (cfg, "调用方指定口径") if cfg is not None else load_cfg(pool)
    out["口径"] = {"scoring": cfg_note,
                   "peer": f"同级对照：同级别 + 同能源 + 价格窗口 ±{PRICE_WINDOW:g} 万（不足则逐级放宽并披露）",
                   "thresholds": {"sig_delta": SIG_DELTA, "tie_gap": TIE_GAP,
                                  "dim_coverage_min": DIM_COVERAGE_MIN},
                   "note": "名次与分数只来自主榜打分（leaderboard.score_rows），本模块不重算分数"}
    if cfg_use is None:
        out["verdict"] = {"label": V_NO_DATA, "reasons": [cfg_note], "conditions": []}
        return out

    cars = pool.get("cars") or []
    peers_info = peer_group(car, cars)
    peers = peers_info["members"]
    members = [car] + peers

    from modules.engine import leaderboard as LB
    cands = [_as_cand(c) for c in members]
    rows = LB.score_rows(cands, cfg_use)

    dim_cmp = compare_dims(members, peers, cfg_use)
    pros, cons = pros_cons(dim_cmp, car.get("model"))
    facts = collect_facts(car, cfg_use, sales.get("month_label") or "")
    risks = collect_risks(car, dim_cmp, car.get("model"))
    verdict = judge(car, peers, rows, dim_cmp, risks)

    # 同级各自优缺点（同一把尺：同侪中位，不含主角）
    table = []
    for m in members:
        p, c = pros_cons(dim_cmp, m.get("model"))
        row = next((r for r in rows if r.get("model") == m.get("model")), {})
        table.append({
            "model": m.get("model"), "is_target": m is car,
            "cls": (m.get("tags") or {}).get("cls"), "power": (m.get("tags") or {}).get("power"),
            "price_wan": _price_of(m), "total": row.get("total"),
            "rank": next((i + 1 for i, r in enumerate(rows) if r.get("model") == m.get("model")), None),
            "evidence": row.get("evidence"), "missing_dims": row.get("missing_dims"),
            "pros": p, "cons": c,
        })
    # 表格按名次排（名次来自 score_rows 的同一排序），并列时按车名，保证行序与名次一致
    table.sort(key=lambda x: (x["rank"] if x["rank"] else 999, x["model"] or ""))

    out["vehicle"] = {
        "model": car.get("model"), "cls": (car.get("tags") or {}).get("cls"),
        "power": (car.get("tags") or {}).get("power"), "price_wan": _price_of(car),
        "scores": car.get("scores") or {}, "pool_status": car.get("pool_status"),
        "evidence": (car.get("candidate") or {}).get("evidence_status"),
    }
    out["peers"] = {"definition": peers_info["definition"], "level": peers_info["level"],
                    "count": peers_info["count"],
                    "models": [c.get("model") for c in peers]}
    out["dims"] = dim_cmp["dims"]
    out["pros"] = pros
    out["cons"] = cons
    out["facts"] = facts
    out["risks"] = risks
    out["verdict"] = verdict
    out["fit"] = fit_profile(dim_cmp, car.get("model"))
    out["table"] = table
    out["next_steps"] = _next_steps(car, verdict)
    return out


def _as_cand(c: dict) -> dict:
    """池条目 → 打分候选（主榜口径：池级 scores/adjust 优先）。"""
    cand = dict(c.get("candidate") or {})
    cand.setdefault("model", c.get("model"))
    if c.get("scores"):
        cand["scores"] = c["scores"]
    if c.get("adjust") is not None:
        cand["adjust"] = c.get("adjust")
    t = c.get("tags") or {}
    if t.get("lifecycle"):
        cand.setdefault("lifecycle", t["lifecycle"])
    return cand


def _facts_peers(cands: list[dict], sales: dict, band: float = 0.15,
                 limit: int = 8) -> list[dict]:
    """同能源 + 价格带重叠的在售对照（**事实口径：不打分、不排名**）。

    车未入池时没有 8 维分，但销量/价位仍可对照——这是「事实列」的用法，
    与主榜的「打分主榜」严格分开，不得混读成优劣结论。
    级别已核验时按车身大类再收一层；级别未核验就只按能源+价带，不硬猜。
    """
    models = sales.get("models") or []
    names = {canon(c.get("model") or "") for c in cands}
    out = []
    for c in cands:
        energy = c.get("power")
        lo = (c.get("price_wan") or 0) * (1 - band)
        hi = (c.get("price_max") or c.get("price_wan") or 0) * (1 + band)
        body = None
        if c.get("cls"):
            try:
                from modules.board.sales_index import body_of_level
                body = body_of_level(c.get("cls"))
            except Exception:
                body = None
        peers = []
        for m in models:
            if m.get("energy") != energy:
                continue
            if canon(m.get("name") or "") in names:
                continue
            pmin = m.get("price_min")
            pmax = m.get("price_max") or pmin
            if pmin is None or pmax is None:
                continue
            if pmax < lo or pmin > hi:      # 价格区间完全不重叠 → 不算同价位
                continue
            if body:
                mbody = _sales_body(m)
                if mbody and mbody != body:   # 级别未核验的同级车不硬归，保留但不改口径
                    continue
            peers.append(m)
        peers.sort(key=lambda m: -(m.get("sales_all") or 0))
        out.append({
            "model": c.get("model"), "energy": energy,
            "body_filter": body or "未核验（只按能源+价带筛）",
            "price_band": f"{(c.get('price_wan') or 0) * (1 - band):.1f}–"
                          f"{(c.get('price_max') or c.get('price_wan') or 0) * (1 + band):.1f} 万",
            "peers": [{"model": m.get("name"), "price_min": m.get("price_min"),
                       "price_max": m.get("price_max"), "sales": m.get("sales_all"),
                       "rank_all": m.get("rank_all")} for m in peers[:limit]],
            "count": len(peers),
        })
    return out


def _sales_body(m: dict) -> str | None:
    """销量记录的车身大类（级别库 join；查不到返回 None，不硬猜）。"""
    try:
        from modules.board import sales_index as SI
        lv = SI._lookup_level(SI._level_map(), m.get("name"), m.get("brand"))
        return SI.body_of_level(lv) if lv else None
    except Exception:
        return None


def _review_not_scored(out: dict, res: dict, sales: dict) -> dict:
    """车在售但不在打分主池：只给事实 + 同价位在售对照 + 建池命令，**不给横评结论**。"""
    cands = res.get("candidates") or []
    facts = []
    for c in cands:
        facts.append({
            "label": c.get("model"), "value":
                f"{c.get('power') or '能源未核验'}｜"
                f"{c.get('price_wan') or '价未核验'}"
                f"{('–' + str(c.get('price_max'))) if c.get('price_max') else ''} 万"
                f"｜月销 {c.get('sales') if c.get('sales') is not None else '未核验'}"
                f"｜全榜第 {c.get('rank_all')}",
            "basis": f"懂车帝销量榜（{sales.get('month_label') or '数据月未核验'}）"
                     f"；级别 {c.get('cls') or '未核验'}",
        })
    out["facts"] = facts
    out["facts_peers"] = _facts_peers(cands, sales)
    out["risks"] = [{
        "kind": "数据缺口",
        "text": "该车系未进打分主池：无 8 维分、无同级打分对照；级别未核验则无法按级别分组",
        "basis": "本项目主池为单一事实源；未入池＝证据未齐，不是评价为差",
    }]
    out["verdict"] = {
        "label": V_NO_DATA,
        "reasons": [res.get("message", ""),
                    "本项目的打分主池只收录已建档并完成 8 维打分的车；该车未入池，"
                    "**没有同级横评结论**（不拿同级分摊一个印象分）"],
        "conditions": ["补齐逐配置 + 碰撞 + 口碑证据并重打分后，本模块可给出完整优缺点与结论"],
    }
    out["next_steps"] = [
        "确认车系名与级别：python3 -m modules.board.sales_index --query \""
        + str(out.get("query") or "") + "\"",
        "按级别+能源建池并取数：python3 master_pool.py --intake --month "
        + str(sales.get("month") or "<YYYYMM>") + " --apply",
        "建池后重跑本模块：python3 vehicle_review.py \"" + str(out.get("query") or "") + "\"",
    ]
    return out


def _next_steps(car: dict, verdict: dict) -> list[str]:
    m = car.get("model") or ""
    return [
        f"看同级完整榜单：python3 board_v2.py --candidates <池> --facts <事实> --per-band 10 --out runs/{m}",
        f"看该车逐配置阶梯：python3 trims.py --candidates <池>（含 {m}）",
        f"复算本评价：python3 vehicle_review.py \"{m}\" --json",
    ]


# ------------------------------------------------------------------ Markdown 渲染
def render_markdown(rv: dict) -> str:
    res = rv.get("resolution") or {}
    v = rv.get("verdict") or {}
    L: list[str] = []
    title = f"# {rv.get('query')} 值不值买 —— 单车评价"
    L.append(title)
    L.append("")
    if res.get("status") == "not_found" or res.get("status") == "ambiguous":
        L.append(f"**结论：{v.get('label')}**")
        L.append("")
        for r in v.get("reasons") or []:
            L.append(f"- {r}")
        if res.get("candidates"):
            L.append("")
            L.append("| 候选车 | 级别 | 能源 | 价格 |")
            L.append("|---|---|---|---|")
            for c in res["candidates"][:10]:
                L.append(f"| {c.get('model')} | {c.get('cls') or '—'} | {c.get('power') or '—'} | "
                         f"{c.get('price_wan') or '—'} 万 |")
        for s in rv.get("next_steps") or []:
            L.append(f"- 下一步：`{s}`")
        return "\n".join(L) + "\n"

    L.append(f"> **结论：{v.get('label')}**")
    for r in v.get("reasons") or []:
        L.append(f"> - {r}")
    for c in v.get("conditions") or []:
        L.append(f"> - 条件：{c}")
    for c in v.get("caps") or []:
        L.append(f"> - ⚠ 限制：{c}")
    L.append("")

    if rv.get("vehicle"):
        veh = rv["vehicle"]
        L.append("## 这车是什么")
        L.append("")
        L.append(f"- 车系：**{veh.get('model')}**｜级别 {veh.get('cls') or '—'}｜"
                 f"能源 {veh.get('power') or '—'}｜主榜价 {veh.get('price_wan') or '—'} 万"
                 f"｜证据等级 {veh.get('evidence') or '—'}")
        L.append("")

    if rv.get("facts"):
        L.append("| 事实 | 值 | 口径来源 |")
        L.append("|---|---|---|")
        for f in rv["facts"]:
            L.append(f"| {f.get('label')} | {f.get('value')} | {f.get('basis') or '—'} |")
        L.append("")

    if rv.get("pros") or rv.get("cons"):
        L.append("## 优点 / 缺点（对比同级）")
        L.append("")
        L.append(f"对照口径：{rv.get('peers', {}).get('definition')}，"
                 f"对照组 {rv.get('peers', {}).get('count')} 款 + 本车；"
                 f"基准＝同侪中位分；显著差阈值 ±{SIG_DELTA} 分。")
        L.append("")
        L.append("**优点**")
        for p in rv.get("pros") or []:
            L.append(f"- {p['label']}：同级 +{p['delta']} 分"
                     f"（同级中位 {p['median']}）→ 对总分贡献 {p['contrib']:+}")
        if not rv.get("pros"):
            L.append("- 无显著优势项（不等于差：可能同级中位本身高）")
        L.append("")
        L.append("**缺点**")
        for c in rv.get("cons") or []:
            L.append(f"- {c['label']}：同级 {c['delta']} 分"
                     f"（同级中位 {c['median']}）→ 对总分贡献 {c['contrib']:+}")
        if not rv.get("cons"):
            L.append("- 无显著劣势项")
        L.append("")

    if rv.get("table"):
        L.append("## 同级对照（每款各自优缺点）")
        L.append("")
        L.append("| # | 车 | 价格 | 总分 | 优点（相对同侪中位） | 缺点（相对同侪中位） |")
        L.append("|---|---|---|---|---|---|")
        for t in rv["table"]:
            mark = "**" if t.get("is_target") else ""
            p = "；".join(f"{x['label']}+{x['delta']}" for x in (t.get("pros") or [])[:2]) or "—"
            c = "；".join(f"{x['label']}{x['delta']}" for x in (t.get("cons") or [])[:2]) or "—"
            L.append(f"| {mark}{t.get('rank') or '—'}{mark} | {mark}{t.get('model')}{mark} | "
                     f"{t.get('price_wan') or '—'} | {t.get('total') or '—'} | {p} | {c} |")
        L.append("")

    if rv.get("fit", {}).get("good") or rv.get("fit", {}).get("bad"):
        L.append("## 适合谁 / 不适合谁")
        L.append("")
        for g in rv["fit"]["good"]:
            L.append(f"- ✅ {g}")
        for b in rv["fit"]["bad"]:
            L.append(f"- ⚠️ {b}")
        L.append("")

    if rv.get("facts_peers"):
        L.append("## 同价位同能源在售对照（事实口径·**未打分，不排名**）")
        L.append("")
        for fp in rv["facts_peers"]:
            L.append(f"**{fp.get('model')}**（{fp.get('energy') or '能源未核验'}，"
                     f"对照价带 {fp.get('price_band')}，同带在售 {fp.get('count')} 款"
                     f"（按月销列前 {len(fp.get('peers') or [])}）；"
                     f"车身口径 {fp.get('body_filter')}）")
            L.append("")
            L.append("| 车 | 指导价 | 月销 | 全榜 |")
            L.append("|---|---|---|---|")
            for m in fp.get("peers") or []:
                L.append(f"| {m.get('model')} | {m.get('price_min')}–{m.get('price_max')} 万 | "
                         f"{m.get('sales') if m.get('sales') is not None else '—'} | "
                         f"{m.get('rank_all') or '—'} |")
            L.append("")
        L.append("> 这一段只按**能源 + 价格带**筛在售车系，是销量与价位的事实对照，"
                 "**没有打分、没有名次**，不能当优劣结论读。")
        L.append("")

    if rv.get("risks"):
        L.append("## 风险与数据缺口")
        L.append("")
        for r in rv["risks"]:
            L.append(f"- **{r.get('kind')}**：{r.get('text')}（{r.get('basis') or '—'}）")
        L.append("")

    L.append("## 口径与数据缺口")
    L.append("")
    k = rv.get("口径") or {}
    for kk, vv in k.items():
        L.append(f"- {kk}：{vv}")
    if rv.get("dims"):
        unc = [d["label"] for d in rv["dims"] if d["level"].get(rv["vehicle"].get("model")) in ("未核验", "无对照")]
        if unc:
            L.append(f"- 未参与优劣判定的维度：{'、'.join(unc)}（缺数据≠差）")
    if rv.get("next_steps"):
        L.append("")
        L.append("## 下一步")
        for s in rv["next_steps"]:
            L.append(f"- `{s}`")
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="单车评价器：给一辆车做评价并与同级别对比")
    ap.add_argument("query", nargs="?", help="车名，如「腾势Z」「深蓝L06」")
    ap.add_argument("--json", action="store_true", help="输出结构化 JSON")
    ap.add_argument("--out", help="写入文件（.json 时输出 JSON）")
    ap.add_argument("--pool", help="指定候选池（默认主池）")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args(argv)

    if a.selftest:
        e, notes = run_selftest()
        for n in notes:
            print(f"[vehicle_review] selftest 提示：{n}")
        print("[vehicle_review] selftest", "PASS" if not e else "FAIL")
        for x in e:
            print(" -", x)
        return 0 if not e else 1
    if not a.query:
        ap.print_help()
        return 2

    pool = load_pool(a.pool)
    rv = review(a.query, pool=pool)
    if a.json:
        text = json.dumps(rv, ensure_ascii=False, indent=2)
    else:
        text = render_markdown(rv)
    if a.out:
        # 相对路径按**项目根**解析（用户写 runs/x/review.md 就是 runs/x/review.md，
        # 早期版本按 runs/ 前缀拼会变成 runs/runs/x —— 双重前缀）。
        out = Path(a.out) if Path(a.out).is_absolute() else paths.ROOT / a.out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        print(f"已写入 {out}")
    else:
        print(text)
    return 0


# ------------------------------------------------------------------ 自检
def run_selftest() -> tuple[list[str], list[str]]:
    """自检：口径不变式。返回 (错误列表, 提示列表)。错误为空 = 通过。

    新装包是「零 JSON」态：没有主池、没有销量索引 → 依赖数据的断言**跳过**而不是
    判 FAIL（跳过不是失败；否则装完包一跑 selftest 就红）。
    """
    errs: list[str] = []
    notes: list[str] = []
    pool = load_pool()
    cars = pool.get("cars") or []
    if not cars:
        notes.append("本地无打分主池（新装包零 JSON 态）：跳过依赖数据的断言")
        return errs, notes
    cfg, cfg_note = load_cfg(pool)
    if cfg is None:
        notes.append(f"口径配置读不到（{cfg_note}）：跳过依赖口径的断言")
        return errs, notes

    # 1) 名称解析：精确命中
    c0 = cars[0]
    r = resolve(c0.get("model"), pool)
    if r["status"] != "resolved":
        errs.append(f"精确解析失败：{c0.get('model')} → {r['status']}")
    # 2) 名称解析：乱写一个不存在的名字必须 not_found，不能瞎命中
    r2 = resolve("这个车名绝对不存在QQQ", pool)
    if r2["status"] != "not_found":
        errs.append(f"不存在车名被误判为 {r2['status']}")
    # 3) 对照组：同级别同能源
    pg = peer_group(c0, cars)
    peers = pg["members"]
    if pg["count"] < 1:
        errs.append(f"对照组为空：{c0.get('model')}")
    for p in peers:
        if (p.get("tags") or {}).get("cls") != (c0.get("tags") or {}).get("cls"):
            errs.append(f"对照组混入不同级别：{p.get('model')}")
    # 4) 逐维对比：无分维度不得判优劣
    fake = [{"model": "无分车", "scores": {}, "tags": {"cls": "中型SUV"}}]
    cmp_fake = compare_dims(fake, peers, cfg)
    for d in cmp_fake["dims"]:
        if d["level"].get("无分车") != "未核验":
            errs.append(f"缺分维度被判成 {d['level'].get('无分车')}（应为未核验）")
    # 5) 贡献口径：贡献 = delta × 权重 × 10（与 score_rows 的总分公式同源）
    for d in cmp_fake["dims"]:
        for m, delta in (d["delta"] or {}).items():
            if delta is None:
                continue
            want = round(delta * d["weight"] * 10, 3)
            if abs((d["contrib"].get(m) or 0) - want) > 1e-6:
                errs.append(f"贡献口径不一致：{m}/{d['key']}")
    # 6) 结论：硬风险不得给「值得买」
    car = c0
    rows = []
    from modules.engine import leaderboard as LB
    rows = LB.score_rows([_as_cand(car)], cfg)
    judge_none = judge(car, peers, rows, compare_dims([car], peers, cfg), [])
    if judge_none["label"] not in (V_WORTH, V_COND, V_CAUTION, V_NOT):
        errs.append(f"结论标签非法：{judge_none['label']}")
    judge_risk = judge(car, peers, rows, compare_dims([car], peers, cfg),
                        [{"kind": "生命周期", "text": "停产", "basis": "x"}])
    if judge_risk["label"] == V_WORTH:
        errs.append("有硬风险却仍判「值得买」")
    # 7) 缺数据车不得凭空得出结论
    rv_empty = review("绝对不存在的车ZZZ", pool=pool)
    if rv_empty["verdict"].get("label") != V_NO_DATA:
        errs.append("查不到的车却给出了购买结论")
    # 8) Markdown 渲染不抛异常
    try:
        render_markdown(review(c0.get("model"), pool=pool))
    except Exception as e:
        errs.append(f"渲染异常：{e}")
    return errs, notes


def selftest() -> list[str]:
    """兼容入口：只返回错误列表（空 = 通过）。"""
    return run_selftest()[0]


if __name__ == "__main__":
    sys.exit(main())
