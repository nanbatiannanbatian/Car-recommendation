#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCDA 交叉验证（verify_mcda.py）——用 pymcdm（MIT，文献验证实现）当裁判。

为什么需要这个：
  robust.py 的 10 种算法是手写的。手写实现最怕"看起来对、公式错一个下标"——
  排名错了自己发现不了，还会把错误结论交给三档判档。MCDM-Workbench 的思路
  （26 方法、对照文献验证）值得借鉴，但它是 TypeScript 浏览器端，搬不进来；
  Python 生态里的等价物是 pymcdm（pip 安装、MIT、带文献用例）。所以：
  不照搬任何项目的代码，而是**拿独立实现当裁判**，对我们的实现做对拍。

  判定口径：两种实现给出同一**排序**（Spearman τ≥0.99）才算过；
  分值本身允许差（归一化方式不同，topsis 的 closeness 和我们的总分不等价）。

v10.88.1 修复（BUG-192）——此前的对拍在"空转"：
  ① 写死 load_category("car_ev")：权重是另一套 7 维口径（少 reliability/quality），
     候选池里 9 维分里的 reliability 被当缺维 → 中位数插补；真跑起来是拿错的尺子对拍。
     现改为 `detect_category()` 从候选池自动识别品类（score 键被配置维度覆盖最多、
     命中候选最多者胜），并用 `--category` 可显式指定。
  ② 三个方法调用违反 pymcdm 本身的前置条件，每次都抛异常被静默跳过，
     相当于 8 个可对拍方法只有 5 个真正在跑：
       - MOORA 要求至少一个成本型准则；全 benefit 矩阵时补一列常量成本列（权重 1e-9）
       - PROMETHEE_II 偏好函数名须为字符串，且 robust 的 q→p 线性斜坡 = pymcdm 的 "vshape_2"
         （"vshape" 是 d/p，忽略 indifference 阈值 q，两者不是同一函数）
       - SPOTIS 的 bounds 须为 (m,2) 的 column_stack；且 robust 用固定评分域 0–10，
         参考实现同样给 0–10 边界（给观测极值会变成另一种口径、造成假不一致）
  ③ 真实矩阵里的常数列（如某维全池无证据→同值插补）会让 VIKOR 直接 ValueError：
     参考实现一侧剔除常数列并重归一权重（常数列对加性排序无影响），并在报告里点名。
  ④ 此前不在任何回归套件里 → 工具坏了没人知道。现由 bug_regression::t192 锁死。

用法：
    python3 -m modules.engine.verify_mcda                      # 自动识别品类与候选池
    python3 -m modules.engine.verify_mcda --candidates runs/x.json --category car_midsuv_bev
    python3 -m modules.engine.verify_mcda --random 30          # 再跑 N 个随机矩阵压力测试
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np

import paths

HERE = str(paths.ROOT)
sys.path.insert(0, HERE)
from modules.engine import leaderboard as L
from modules.engine import robust

TOL_TAU = 0.99
SKIP_TAU = 0.99        # 随机矩阵同样要求 τ≥0.99（实测 30 矩阵×8 方法 = 240/240 全过）


def _load_cands(path):
    d = json.load(open(path, encoding="utf-8"))
    return d.get("candidates", d) if isinstance(d, dict) else d


def detect_category(cands):
    """从候选池自动识别最匹配的品类配置（回退顺序：品类配置列表顺序 → 命中数）。

    评分键：
      1) 候选池里的 score 键有多少落在 cfg.dimensions 之外（越少越匹配；不允许把
         别的口径的维当缺维插补——这正是 v10.87 之前 car_ev 误配 midsuv 池的根因）；
      2) 在某块 board 下命中的候选数（越多越匹配）；
      3) 配置维度里真正有数据的维数（越多越匹配）。
    """
    best = None
    for cid in L.list_categories():
        try:
            cfg = L.load_category(cid)
        except Exception:
            continue
        dims = [d.get("key") for d in (cfg.get("dimensions") or []) if d.get("key")]
        if len(dims) < 3:
            continue
        dim_set = set(dims)
        for board in L.board_items(cfg):
            sub = L.filter_board(cands, board)
            if len(sub) < 4:
                continue
            keys = set()
            for c in sub:
                keys.update((c.get("scores") or {}).keys())
            unknown = sorted(keys - dim_set)
            have = sum(1 for d in dims
                       if any(isinstance((c.get("scores") or {}).get(d), (int, float)) for c in sub))
            rank = (-len(unknown), len(sub), have, len(dims))
            if best is None or rank > best["rank"]:
                best = {"cid": cid, "board": board.get("label"), "sub": sub,
                        "unknown": unknown, "have": have, "rank": rank, "cfg": cfg}
    if best is None:
        raise SystemExit("候选池无法匹配任何品类 board（需 ≥4 款）")
    return best


def _find_pool():
    """缺省候选池：runs/ 下「含 candidates 且带 scores」的最新 json（缓存/汇总 json 会被跳过）。"""
    here_runs = os.path.join(HERE, "runs")
    if not os.path.isdir(here_runs):
        raise SystemExit("找不到候选池 json（runs/ 不存在），用 --candidates 指定")
    cands = [os.path.join(here_runs, n) for n in os.listdir(here_runs) if n.endswith(".json")]
    for p in sorted(cands, key=os.path.getmtime, reverse=True):
        try:
            d = json.load(open(p, encoding="utf-8"))
        except Exception:
            continue
        cs = d.get("candidates") if isinstance(d, dict) else None
        if isinstance(cs, list) and len(cs) >= 4 and isinstance(cs[0], dict) and "scores" in cs[0]:
            return p
    raise SystemExit("runs/ 下没有带 candidates.scores 的候选池 json，用 --candidates 指定")


def real_matrix(cands_path=None, category=None):
    """返回真实决策矩阵 dict：names/M/types/cfg/board/..."""
    path = cands_path or os.environ.get("CAR_EV_CANDS") or _find_pool()
    cands = _load_cands(path)
    if category:
        cfg = L.load_category(category)
        dim_set = {d.get("key") for d in (cfg.get("dimensions") or [])}
        best = None
        for board in L.board_items(cfg):
            sub = L.filter_board(cands, board)
            if len(sub) >= 4 and (best is None or len(sub) > len(best["sub"])):
                keys = set()
                for c in sub:
                    keys.update((c.get("scores") or {}).keys())
                best = {"cid": category, "board": board.get("label"), "sub": sub, "cfg": cfg,
                        "unknown": sorted(keys - dim_set), "have": 0}
        if best is None:
            raise SystemExit(f"候选池在 {category} 下没有 ≥4 款的 board")
    else:
        best = detect_category(cands)
    cfg = best["cfg"]
    names, matrix, types, imputed = L.decision_matrix(best["sub"], cfg)
    M = np.asarray(matrix, dtype=float)
    types_str = [t if t in ("cost", "benefit") else "benefit" for t in types]
    types_num = np.array([-1.0 if t == "cost" else 1.0 for t in types_str], dtype=float)
    w = np.array([float(d.get("weight") or 0) for d in cfg["dimensions"]], dtype=float)
    w = w / w.sum()
    dims = [d.get("key") for d in cfg["dimensions"]]
    nondeg = (M.max(axis=0) - M.min(axis=0)) > 1e-12
    return {"path": path, "cid": best["cid"], "cfg": cfg, "board": best["board"],
            "names": names, "M": M, "w": w, "types_str": types_str, "types_num": types_num,
            "dims": dims, "nondeg": nondeg, "imputed": imputed,
            "unknown": best.get("unknown") or []}


def matrix_from_summary(summary_path, board_label=None):
    """从 pipeline 落盘的 summary.json 的 final_scores 读「最终评分矩阵」（v10.88.2）。

    候选池 JSON 存的是入池人工分（reliability 等出榜期计算维是 None），不是最终矩阵；
    pipeline 自 v10.88.2 起把逐车最终分（含 reliability/quality/规则增量/证据封顶后）
    写进 summary["final_scores"][label]。本函数按该快照组矩阵，返回结构与 real_matrix 一致。
    """
    s = json.load(open(summary_path, encoding="utf-8"))
    fs = s.get("final_scores") or {}
    if not fs:
        raise SystemExit("summary 无 final_scores（该 run 早于 v10.88.2 或快照失败），改用 --candidates")
    label = board_label or max(fs, key=lambda k: len(fs[k]))
    rows = fs[label]
    cid = s.get("category") or ""
    cfg = L.load_category(cid) if cid else None
    if cfg is None:
        raise SystemExit(f"summary 缺 category，无法加载权重：{summary_path}")
    dims = [d.get("key") for d in cfg["dimensions"]]
    names = [r.get("model") for r in rows]
    M = np.full((len(rows), len(dims)), np.nan, dtype=float)
    for i, r in enumerate(rows):
        sc = r.get("scores") or {}
        for j, k in enumerate(dims):
            if isinstance(sc.get(k), (int, float)):
                M[i, j] = float(sc[k])
    imputed = []
    for i in range(len(rows)):
        if np.isnan(M[i]).any():
            imputed.append(names[i])
            for j in range(len(dims)):
                if np.isnan(M[i, j]):
                    col = M[:, j]
                    M[i, j] = float(np.nanmedian(col)) if np.isfinite(col).any() else 5.0
    types_str = ["benefit"] * len(dims)
    types_num = np.ones(len(dims), dtype=float)
    w = np.array([float(d.get("weight") or 0) for d in cfg["dimensions"]], dtype=float)
    w = w / w.sum()
    nondeg = (M.max(axis=0) - M.min(axis=0)) > 1e-12
    return {"path": summary_path, "cid": cid, "cfg": cfg, "board": label, "names": names,
            "M": M, "w": w, "types_str": types_str, "types_num": types_num, "dims": dims,
            "nondeg": nondeg, "imputed": imputed, "unknown": [],
            "totals": {r.get("model"): r.get("total") for r in rows}}


def spearman_tau(a, b):
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    da, db = a - a.mean(), b - b.mean()
    den = (np.sqrt((da ** 2).sum()) * np.sqrt((db ** 2).sum())) or 1e-12
    return float((da * db).sum() / den)


def rank_of(scores):
    """分数 → 名次（1 起，分高在前）。stable 排序：平局按原顺序给名次，与 pymcdm 的 argsort 对齐。"""
    order = np.argsort(-np.asarray(scores, dtype=float), kind="stable")
    rk = np.empty_like(order)
    rk[order] = np.arange(1, len(order) + 1)
    return rk


def check(name, ours_scores, ref_scores, tol_tau=TOL_TAU):
    ro, rr = rank_of(ours_scores), rank_of(ref_scores)
    tau = spearman_tau(ro, rr)
    exact = int((ro == rr).all())
    ok = tau >= tol_tau
    return {"method": name, "tau": round(tau, 4), "exact": exact, "ok": ok}


# ---------------------------------------------------------------- pymcdm 对拍适配
def _ref_matrix(M, w, types_num):
    """参考实现一侧：剔除常数列（VIKOR 等对其直接抛错；常数列对加性排序无影响）。"""
    nondeg = (M.max(axis=0) - M.min(axis=0)) > 1e-12
    if not nondeg.any():
        nondeg = np.ones(M.shape[1], dtype=bool)
    Mr = M[:, nondeg]
    wr = w[nondeg]
    wr = wr / wr.sum()
    return Mr, wr, types_num[nondeg], nondeg


def ref_scores(M, w, types_num, types_str):
    """返回 {method: ref_scores | Exception}；pymcdm 在函数内导入（缺包时给出明确提示）。"""
    from pymcdm.methods import (TOPSIS, VIKOR, MABAC, MOORA, EDAS, WASPAS,
                                PROMETHEE_II, SPOTIS)
    from pymcdm import normalizations as nz

    Mr, wr, tnr, _ = _ref_matrix(M, w, types_num)
    span = Mr.max(axis=0) - Mr.min(axis=0)

    def _moora():
        # MOORA 要求至少一个成本型准则；全 benefit 时补一列常量成本列（权重 1e-9 不改变主项）
        if (tnr < 0).any():
            return MOORA()(Mr, wr, tnr)
        Mc = np.hstack([Mr, np.ones((Mr.shape[0], 1))])
        wc = np.append(wr * (1.0 - 1e-9), 1e-9)
        tc = np.append(tnr, -1.0)
        return MOORA()(Mc, wc, tc)

    def _spotis():
        # robust.m_spotis 用固定评分域 0–10；参考实现同口径给 (m,2) 的 bounds
        if Mr.min() >= 0 and Mr.max() <= 10:
            lo = np.zeros(Mr.shape[1])
            hi = np.full(Mr.shape[1], 10.0)
        else:
            lo, hi = Mr.min(axis=0), Mr.max(axis=0)
        bounds = np.column_stack([lo, hi])
        return -SPOTIS(bounds=bounds)(Mr, wr, tnr)   # pymcdm 距离越小越好 → 取负

    def _promethee():
        # robust 的偏好函数是 q→p 线性斜坡 = pymcdm "vshape_2"（"vshape" 忽略 q，不是同一函数）
        return PROMETHEE_II(preference_function="vshape_2",
                            p=list(span * 0.5), q=list(span * 0.1))(Mr, wr, tnr)

    calls = {
        "topsis": lambda: TOPSIS(normalization_function=nz.vector_normalization)(Mr, wr, tnr),
        "vikor": lambda: -VIKOR()(Mr, wr, tnr),      # pymcdm Q 越小越好 → 取负
        "mabac": lambda: MABAC()(Mr, wr, tnr),
        "moora": _moora,
        "edas": lambda: EDAS()(Mr, wr, tnr),
        "waspas": lambda: WASPAS()(Mr, wr, tnr),
        "promethee2": _promethee,
        "spotis": _spotis,
    }
    out = {}
    for k, f in calls.items():
        try:
            out[k] = np.asarray(f(), dtype=float).ravel()
        except Exception as e:  # 记录原因，不静默丢方法
            out[k] = e
    return out


def ours_scores(M, w, types_str):
    return {
        "topsis": robust.m_topsis(M, w, types_str),
        "vikor": robust.m_vikor(M, w, types_str),
        "mabac": robust.m_mabac(M, w, types_str),
        "moora": robust.m_moora(M, w, types_str),
        "edas": robust.m_edas(M, w, types_str),
        "waspas": robust.m_waspas(M, w, types_str),
        "promethee2": robust.m_promethee(M, w, types_str),
        "spotis": robust.m_spotis(M, w, types_str),
    }


def run(cands_path=None, category=None, n_random=0, out_path=None, verbose=True, summary_path=None):
    """对拍主流程；返回 {"results": [...], "skipped": [...], "meta": {...}, "md": str}。"""
    info = (matrix_from_summary(summary_path) if summary_path
            else real_matrix(cands_path, category))
    names, M, w = info["names"], info["M"], info["w"]
    types_str, types_num = info["types_str"], info["types_num"]
    dropped = [d for d, keep in zip(info["dims"], info["nondeg"]) if not keep]

    ref = ref_scores(M, w, types_num, types_str)
    ours = ours_scores(M, w, types_str)
    results, skipped = [], []
    for k in ("topsis", "vikor", "mabac", "moora", "edas", "waspas", "promethee2", "spotis"):
        if isinstance(ref.get(k), Exception):
            skipped.append(f"{k}（{type(ref[k]).__name__}: {ref[k]}）")
            continue
        results.append(check(k, ours[k], ref[k]))

    L_ = ["# MCDA 交叉验证（robust.py ↔ pymcdm）", "",
          f"> 品类：`{info['cid']}` ｜ Board：{info['board']} ｜ 矩阵：{len(names)} 款 × {M.shape[1]} 维"
          f"（{info['path']}）",
          f"> 权重口径：该品类配置（{', '.join(info['dims'])}）。"
          f"裁判 = pymcdm（MIT，独立实现）。判定口径：**排序一致**（Spearman τ≥{TOL_TAU}），"
          "分值不比（归一化方式不同）。", ""]
    if info["unknown"]:
        L_.append(f"> ⚠ 候选池存在配置外 score 键：{info['unknown']}（品类识别可能不对，请用 --category 指定）")
    if dropped:
        L_.append(f"> ⚠ 常数列（全池同值、无区分度，参考实现一侧已剔除并重归一权重）：{dropped}")
    if info["imputed"]:
        L_.append(f"> 注：缺维中位数插补的候选 {len(info['imputed'])} 款——插补维在矩阵里是常数，已按上一条处理。")
    L_.append("")
    L_ += ["| 方法 | Spearman τ | 名次完全一致 | 结论 |", "|---|---|---|---|"]
    for r in results:
        L_.append(f"| {r['method']} | {r['tau']} | {'✓' if r['exact'] else '✗'} | "
                  f"{'✅ 通过' if r['ok'] else '❌ 复查'} |")
    if skipped:
        L_ += ["", "> ❌ 未能对拍（参考实现抛错）：" + "；".join(skipped)]

    if n_random:
        rng = np.random.default_rng(42)
        trials, fails = [], []
        for _ in range(n_random):
            n, m = int(rng.integers(4, 12)), int(rng.integers(3, 8))
            Mr = rng.uniform(1, 10, size=(n, m))
            tr = rng.choice([-1.0, 1.0], size=m)
            wr = rng.dirichlet(np.ones(m))
            tr_str = ["cost" if t < 0 else "benefit" for t in tr]
            ref_r = ref_scores(Mr, wr, tr, tr_str)
            ours_r = ours_scores(Mr, wr, tr_str)
            for k, v in ref_r.items():
                if isinstance(v, Exception):
                    continue       # 随机矩阵可能触发 pymcdm 的前置条件限制（如重复行）
                r = check(k, ours_r[k], v, tol_tau=SKIP_TAU)
                trials.append(r)
                if not r["ok"]:
                    fails.append((k, r["tau"]))
        L_ += ["", f"## 随机压力测试（{n_random} 矩阵 × 8 方法 = {len(trials)} 次对拍）", "",
               f"- τ≥{SKIP_TAU} 通过率：**{1 - len(fails) / max(1, len(trials)):.1%}**",
               f"- 失败明细：{fails or '无'}", "",
               "> 随机矩阵含大量近平局（两行近似相同），τ 对次序抖动敏感；"
               "失败先看是否平局、再看是否公式问题。"]
        results.extend(trials)

    md = "\n".join(L_) + "\n"
    out = out_path or os.path.join(HERE, "runs", "_verify_mcda.md")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, "w", encoding="utf-8").write(md)
    if verbose:
        print(md)
        print(f"[ok] {out}")
    return {"results": results, "skipped": skipped, "meta": info, "dropped": dropped, "md": md,
            "n_ok": sum(1 for r in results if r["ok"]), "n_bad": sum(1 for r in results if not r["ok"])}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--random", type=int, default=0, help="附加 N 个随机矩阵压力测试")
    ap.add_argument("--candidates", help="候选池 json（缺省自动取 runs/ 最近 json）")
    ap.add_argument("--summary", help="pipeline 产物 summary.json：直读 final_scores 最终矩阵（含 reliability/quality）")
    ap.add_argument("--category", help="显式指定品类 id（缺省自动识别）")
    ap.add_argument("--out", help="报告输出路径（缺省 runs/_verify_mcda.md）")
    a = ap.parse_args()
    res = run(a.candidates, a.category, a.random, a.out, summary_path=a.summary)
    sys.exit(1 if (res["n_bad"] or res["skipped"]) else 0)


if __name__ == "__main__":
    main()