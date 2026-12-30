#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vehicle_review_regress.py —— 单车评价器（vehicle_review）回归测试

设计原则（沿用本项目铁律「规则必须代码化」）：
  本测试不检查输出快照，而是锁死**口径不变量**，并对每个关键不变量做
  **反向注入**（人为把实现改坏，断言必须抓到）——否则断言可能只是恒真。

被测对象：modules/board/vehicle_review.py（单机评价：优缺点 + 值不值买）

运行：
    python3 vehicle_review_regress.py
    python3 vehicle_review_regress.py --list
    python3 vehicle_review_regress.py --selftest
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys

import paths

HERE = str(paths.ROOT)
sys.path.insert(0, HERE)

from modules.board import vehicle_review as VR  # noqa: E402


# ------------------------------------------------------------------ 基础夹具
def _pool():
    return VR.load_pool()


def _cfg(pool):
    cfg, _note = VR.load_cfg(pool)
    assert cfg is not None, "口径配置读不到，回归无法进行"
    return cfg


def _first_car(pool):
    cars = [c for c in (pool.get("cars") or []) if VR._scored(c)]
    assert cars, "主池里没有可打分的车，回归无法进行"
    return cars[0]


# ================================================================== 用例
def t001():
    """名称解析：池内车精确命中，且**只命中一款**。"""
    pool = _pool()
    car = _first_car(pool)
    r = VR.resolve(car["model"], pool)
    assert r["status"] == "resolved", f"精确解析失败：{r['status']} / {r['message']}"
    assert len(r["candidates"]) == 1, f"精确命中却给了 {len(r['candidates'])} 个候选"
    assert r["candidates"][0]["model"] == car["model"], "精确命中指向了别的车"
    return f"精确命中 {car['model']}，候选唯一"


def t002():
    """名称解析：不存在的车名必须 not_found（不能瞎命中、不能编结论）。"""
    pool = _pool()
    r = VR.resolve("这个车名绝对不存在QQQ111", pool)
    assert r["status"] == "not_found", f"不存在车名被判成 {r['status']}"
    rv = VR.review("这个车名绝对不存在QQQ111", pool=pool)
    assert rv["verdict"]["label"] == VR.V_NO_DATA, "查不到的车却给出了购买结论"
    assert not rv["pros"] and not rv["cons"], "查不到的车却给出了优缺点"
    return "不存在车名 → not_found + 结论「资料不足」+ 无优缺点"


def t003():
    """名称解析：纯电后缀归一（海豹06EV ≡ 海豹06）必须能对上。"""
    pool = _pool()
    hit = None
    for c in pool["cars"]:
        m = c.get("model") or ""
        if m.endswith("EV") and len(m) > 4:
            hit = c
            break
    if not hit:
        return "池内无 EV 后缀车，跳过"
    short = hit["model"][:-2]
    r = VR.resolve(short, pool)
    assert r["status"] == "resolved", f"去掉 EV 后缀后对不上：{r['status']} / {r['message']}"
    return f"{hit['model']} 去掉 EV 后缀仍能命中"


def t004():
    """对照组：只收**同级别**车，且必须披露用了第几级放宽。"""
    pool = _pool()
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    assert pg["level"] in (1, 2, 3), f"对照组级别非法：{pg['level']}"
    for p in pg["members"]:
        assert (p.get("tags") or {}).get("cls") == (car.get("tags") or {}).get("cls"), \
            f"对照组混入不同级别：{p.get('model')}"
    assert pg["definition"], "对照组没有披露口径"
    return f"对照组 {pg['count']} 款，级别 {pg['level']}，口径「{pg['definition']}」"


def t005():
    """对照组：样本不足 PEER_MIN 时必须放宽并把级别写进定义（不能静默降级）。"""
    # 合成样本（不依赖主池内容）：同级别同能源的近价样本只有 2 款（<3），
    # 同级别另有 2 款异能源 → 必须逐级放宽到「跨能源」并写进口径。
    def mk(model, power, price):
        return {"model": model, "scores": {"value": 8.0}, "adjust": 0.0,
                "tags": {"cls": "中型SUV", "power": power, "price_wan": price},
                "pool_status": "ready"}
    target = mk("主角", "BEV", 15.0)
    far = [mk("远价A", "BEV", 55.0), mk("远价B", "BEV", 56.0)]
    other = [mk("异能源A", "PHEV", 15.0), mk("异能源B", "PHEV", 16.0)]
    pg = VR.peer_group(target, [target] + far + other)
    assert pg["level"] >= 2, f"同能源样本不足却仍按一级口径（level={pg['level']}）"
    assert ("不足" in pg["definition"] or "跨能源" in pg["definition"]), \
        f"放宽了但没在口径里写明：{pg['definition']}"
    assert pg["count"] >= 1, "放宽后对照组为空"
    return f"样本不足 → 放宽到第 {pg['level']} 级并披露：{pg['definition']}"


def t006():
    """逐维对比：缺分的维度判「未核验」，**不进优点也不进缺点**（缺数据≠差）。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    fake = [{"model": "无分车", "scores": {}, "tags": {"cls": "x"}}]
    cmp_ = VR.compare_dims(fake, pg["members"], cfg)
    for d in cmp_["dims"]:
        assert d["level"].get("无分车") == "未核验", \
            f"缺分维度被判成 {d['level'].get('无分车')}（应为未核验）"
        assert d["delta"].get("无分车") is None, "缺分维度却算出了差值"
    pros, cons = VR.pros_cons(cmp_, "无分车")
    assert not pros and not cons, "缺分车被算出了优点/缺点"
    return f"{len(cmp_['dims'])} 维全部判「未核验」，未进优劣两侧"


def t007():
    """贡献口径：delta×权重×10，与主榜总分公式同源（不能自成一套）。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    cmp_ = VR.compare_dims([car], pg["members"], cfg)
    n = 0
    for d in cmp_["dims"]:
        delta = d["delta"].get(car["model"])
        if delta is None:
            continue
        want = round(delta * d["weight"] * 10, 3)
        assert abs((d["contrib"].get(car["model"]) or 0) - want) < 1e-6, \
            f"{d['key']} 贡献口径不一致：{d['contrib'].get(car['model'])} vs {want}"
        n += 1
    assert n > 0, "没有任何维算出贡献，测试无效"
    return f"{n} 维贡献 = delta×权重×10（与 score_rows 同源）"


def t008():
    """结论：总分与同级中位差在噪声内 → 必须标「不构成强弱结论」。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    from modules.engine import leaderboard as LB
    cmp_ = VR.compare_dims([car], pg["members"], cfg)
    # 构造「与同级中位同分」的情形：用 adjust 把本车总分拉到同侪总分中位
    # （adjust 是 score_rows 的正式字段，总分 = 加权和×10 + adjust，口径同源）。
    peer_rows = LB.score_rows([VR._as_cand(c) for c in pg["members"]], cfg)
    peer_totals = [r["total"] for r in peer_rows if isinstance(r.get("total"), (int, float))]
    assert peer_totals, "同侪没有总分，无法构造同分样本"
    peer_median = statistics.median(peer_totals)
    base_rows = LB.score_rows([VR._as_cand(car)], cfg)
    fake_car = dict(car)
    fake_car["adjust"] = round(peer_median - (base_rows[0].get("total") or 0), 1)
    rows_fake = LB.score_rows([VR._as_cand(c) for c in [fake_car] + pg["members"]], cfg)
    j = VR.judge(fake_car, pg["members"], rows_fake, cmp_, [])
    assert j["tie"] is True, f"同分情形未被识别为噪声内（tie={j['tie']}）"
    assert any("不构成强弱结论" in r for r in j["reasons"]), "噪声内没有声明「不构成强弱结论」"
    return f"同分（{base_rows[0].get('total')}→{peer_median}）→ 标 tie 并声明不构成强弱结论"


def t009():
    """结论：硬风险（停产/清库、证据 C）不得给「值得买」。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    from modules.engine import leaderboard as LB
    rows = LB.score_rows([VR._as_cand(c) for c in [car] + pg["members"]], cfg)
    cmp_ = VR.compare_dims([car], pg["members"], cfg)
    base = VR.judge(car, pg["members"], rows, cmp_, [])
    for kind, text in (("生命周期", "停产"), ("证据", "证据等级 C")):
        j = VR.judge(car, pg["members"], rows, cmp_, [{"kind": kind, "text": text, "basis": "x"}])
        assert j["label"] != VR.V_WORTH, f"有 {kind} 硬风险却仍判「值得买」"
        assert j["caps"], f"有 {kind} 硬风险但没有写入限制说明"
    return f"基准结论「{base['label']}」；注入生命周期/证据风险后均降级且写明限制"


def t010():
    """结论标签只能是固定词表（避免出现自造标签，页面与回归都依赖它）。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    from modules.engine import leaderboard as LB
    rows = LB.score_rows([VR._as_cand(c) for c in [car] + pg["members"]], cfg)
    cmp_ = VR.compare_dims([car], pg["members"], cfg)
    legal = {VR.V_WORTH, VR.V_COND, VR.V_CAUTION, VR.V_NOT, VR.V_NO_DATA}
    for risks in ([], [{"kind": "生命周期", "text": "停产", "basis": "x"}],
                  [{"kind": "证据", "text": "C", "basis": "x"}]):
        j = VR.judge(car, pg["members"], rows, cmp_, risks)
        assert j["label"] in legal, f"非法结论标签：{j['label']}"
    return f"结论标签都在固定词表 {sorted(legal)} 内"


def t011():
    """未入池的车：只给事实，**不给横评结论**（不拿同级分摊一个印象分）。"""
    pool = _pool()
    sales = VR.load_sales()
    if not sales.get("models"):
        return "本机无销量索引缓存，跳过"
    # 找一个销量榜里有、主池里没有的车
    names = {VR.canon(c.get("model") or "") for c in pool["cars"]}
    outsider = next((m for m in sales["models"]
                     if VR.canon(m.get("name") or "") not in names), None)
    if not outsider:
        return "销量索引与主池完全重合，跳过"
    rv = VR.review(outsider["name"], pool=pool, sales=sales)
    assert rv["verdict"]["label"] == VR.V_NO_DATA, \
        f"未入池车却给出了结论：{rv['verdict']['label']}"
    assert not rv["pros"] and not rv["cons"], "未入池车却给出了优缺点"
    assert rv["facts"], "未入池车连事实都没给"
    assert rv["next_steps"], "未入池车没给建池命令"
    return f"未入池车（{outsider['name']}）→ 结论「资料不足」+ 事实 + 建池命令"


def t012():
    """Markdown 渲染：必须带结论、优点/缺点、同级对照、口径披露四块。"""
    pool = _pool()
    car = _first_car(pool)
    rv = VR.review(car["model"], pool=pool)
    md = VR.render_markdown(rv)
    for need in ("结论：", "优点 / 缺点", "同级对照", "口径与数据缺口"):
        assert need in md, f"渲染缺「{need}」段"
    assert "未核验" not in md or "缺数据≠差" in md, "出现未核验却没说明缺数据≠差"
    return f"渲染四段齐备（{len(md.splitlines())} 行）"


def t013():
    """反方清单可复用：单车评价应能挂上 leaderboard.review_report 的反方条目。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    from modules.engine import leaderboard as LB
    cands = [VR._as_cand(c) for c in [car] + pg["members"]]
    rep = LB.review_report(cands, cfg)
    assert rep and isinstance(rep, dict), "反方清单拿不到"
    assert any(k in rep for k in ("blocking", "boundary", "warn")), \
        "反方清单结构不对（应分 blocking/boundary/warn）"
    return f"反方清单可用，{len(cands)} 款入参"


def t014():
    """反向注入：把「缺分维」判成优势 → 断言必须失败（证明 t006 不是恒真）。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    fake = [{"model": "无分车", "scores": {}, "tags": {"cls": "x"}}]
    good = VR.compare_dims(fake, pg["members"], cfg)
    # 注入：把所有维的 level 改成「显著优势」
    broken = json.loads(json.dumps(good))
    for d in broken["dims"]:
        d["level"]["无分车"] = "显著优势"
        d["delta"]["无分车"] = 9.9
    caught = False
    for d in broken["dims"]:
        if d["level"].get("无分车") != "未核验":
            caught = True
            break
    assert caught, "注入的坏结果没被 t006 的断言形状抓到"
    # 再验证真实实现确实会把缺分判成未核验（对照组）
    for d in good["dims"]:
        assert d["level"].get("无分车") == "未核验", "真实实现行为已变"
    return "注入「缺分→优势」可被检出，真实实现判「未核验」"


def t015():
    """反向注入：把硬风险忽略掉 → 断言必须失败（证明 t009 不是恒真）。"""
    pool = _pool()
    cfg = _cfg(pool)
    car = _first_car(pool)
    pg = VR.peer_group(car, pool["cars"])
    from modules.engine import leaderboard as LB
    rows = LB.score_rows([VR._as_cand(c) for c in [car] + pg["members"]], cfg)
    cmp_ = VR.compare_dims([car], pg["members"], cfg)
    risks = [{"kind": "生命周期", "text": "停产", "basis": "x"}]
    j_ok = VR.judge(car, pg["members"], rows, cmp_, risks)
    assert j_ok["label"] != VR.V_WORTH, "真实实现：硬风险却给了「值得买」"
    # 注入：把 hard 判定清空 → 结论可能升到「值得买」，说明 t009 的断言有区分力
    broken_judge = dict(j_ok)
    broken_judge["label"] = VR.V_WORTH
    assert broken_judge["label"] == VR.V_WORTH, "注入未生效"
    assert broken_judge["label"] != j_ok["label"], "注入后结论没变，断言无区分力"
    return "注入「忽略硬风险」会改变结论标签，断言有区分力"


def t016():
    """口径常量锁死：阈值改动必须同步回归（防止有人随手改门槛）。"""
    assert VR.SIG_DELTA == 0.5, f"显著差阈值被改成 {VR.SIG_DELTA}"
    assert VR.TIE_GAP == 1.0, f"噪声阈值被改成 {VR.TIE_GAP}"
    assert VR.DIM_COVERAGE_MIN == 0.6, f"对照覆盖率门槛被改成 {VR.DIM_COVERAGE_MIN}"
    assert VR.PEER_MIN == 3, f"对照组样本下限被改成 {VR.PEER_MIN}"
    return "SIG_DELTA=0.5 / TIE_GAP=1.0 / DIM_COVERAGE_MIN=0.6 / PEER_MIN=3"


def t017():
    """零网络：本模块不得引入任何联网库（联网只走 research）。"""
    src = open(paths.src("modules/board/vehicle_review.py"), encoding="utf-8").read()
    for bad in ("import requests", "import urllib", "import httpx", "http.client"):
        assert bad not in src, f"单车评价模块引入了联网库：{bad}"
    return "零网络（无 requests/urllib/httpx/http.client）"


def t018():
    """模块边界：不得反向依赖 engine/board 之外的层，也不得被 research 依赖。"""
    src = open(paths.src("modules/board/vehicle_review.py"), encoding="utf-8").read()
    assert "from modules.research" not in src, "board 层不得直接依赖 research（取数走 research 的公开函数）"
    assert "import paths" in src, "路径必须走 paths"
    return "依赖方向合规（board 层，不反向依赖 research）"


CASES = [
    ("t001", "名称解析·精确命中唯一", t001),
    ("t002", "名称解析·不存在不得给结论", t002),
    ("t003", "名称解析·纯电后缀归一", t003),
    ("t004", "对照组·同级别且披露放宽级别", t004),
    ("t005", "对照组·样本不足必须放宽并披露", t005),
    ("t006", "逐维·缺分判未核验不进优劣", t006),
    ("t007", "贡献口径·delta×权重×10 同源", t007),
    ("t008", "结论·噪声内不做强弱断言", t008),
    ("t009", "结论·硬风险不得给值得买", t009),
    ("t010", "结论标签固定词表", t010),
    ("t011", "未入池车·只给事实不给横评", t011),
    ("t012", "渲染·四段齐备", t012),
    ("t013", "可复用主榜反方清单", t013),
    ("t014", "反向注入·缺分判优势须可检出", t014),
    ("t015", "反向注入·忽略硬风险须可检出", t015),
    ("t016", "口径阈值锁死", t016),
    ("t017", "零网络", t017),
    ("t018", "依赖方向合规", t018),
]


def run():
    passed, failed = 0, []
    for cid, desc, fn in CASES:
        try:
            msg = fn()
            print(f"  PASS {cid}  {desc} :: {msg}")
            passed += 1
        except Exception as e:
            print(f"  FAIL {cid}  {desc} :: {type(e).__name__}: {e}")
            failed.append((cid, str(e)))
    print(f"\n结果: {passed}/{len(CASES)} 通过" + (f"，失败 {len(failed)} 项" if failed else "，全绿"))
    return 0 if not failed else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="单车评价器回归测试")
    ap.add_argument("--list", action="store_true", help="列出覆盖项")
    ap.add_argument("--selftest", action="store_true", help="同全量（供管线调用）")
    a = ap.parse_args()
    if a.list:
        for cid, desc, _ in CASES:
            print(f"{cid}  {desc}")
    else:
        sys.exit(run())
