# -*- coding: utf-8 -*-
"""bootstrap_data.py —— 生成物一键重建（新装包首跑用）

背景（2026-11-21 用户定的规则）：
  「只要后续可以自动生成就不用打包，这些数据属于额外部分，应该让用户随着代码逐渐生成，
    而且有些数据会随着版本号提高失效。」
  → 所以 data/gen/ 的 6 个生成物不进发布包，但**必须有一条命令能把它们建回来**，
    而且缺哪个、要不要联网、跑哪条命令都要能一眼看到，不能靠用户猜。

判据（写在 paths.py，单一事实源）：
  GENERATED_JSON = 能用代码重建的 → 不打包，本脚本负责建
  CURATED_JSON   = 人工采集核验的（气囊/物理参数/基线池）→ 必须随包，本脚本只校验在不在

用法：
    python3 bootstrap_data.py --check                 # 体检：缺什么、怎么建、是否联网、指纹是否过期
    python3 bootstrap_data.py --apply                 # 只建缺失的（全自动项）
    python3 bootstrap_data.py --apply --include-semi  # 连「需前置输入」的半自动项也试
    python3 bootstrap_data.py --apply --only trims.json --force
    python3 bootstrap_data.py --apply --all --force   # 全部重算（版本升级后常用）

退出码：0 = 数据齐备可用；1 = 有生成物缺失或重建失败（报告里写明哪一条）。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

import paths

HERE = str(paths.ROOT)

# v10.80.2（BUG-178，上架审计整改）：重建执行不再吃规格表命令字符串。
# 原 run_one 以 shell 模式执行 paths.spec() 返回的命令字符串——命令构造权交给
# 外部规格表，被上架审计判定为「系统级破坏与越权-系统命令执行与 Agent 工具链
# 注入」的命令注入面。现在规格表只写 script（包内 .py 名）与 args（参数列表），
# 这里固定用当前解释器拼 argv、禁止任何 shell 解释：
#   ① 解释器 = sys.executable（规格表无法指定任意可执行文件）；
#   ② 脚本必须解析到真实现且位于包根目录内（防路径穿越/外部脚本）；
#   ③ 参数列表直传 + 拒绝控制/分隔字符（shell=False 下本无害，防御纵深+审计口径）。
_META_CHARS = re.compile(r"[;&|`<>\r\n]")


def _spec_argv(name: str) -> tuple[list[str] | None, str]:
    """把重建规格转成受控 argv。返回 (argv|None, 展示串/拒绝原因)。"""
    spec = paths.spec(name)
    script = str(spec.get("script") or "").strip()
    if not script:
        return None, "规格缺 script 字段"
    if _META_CHARS.search(script):
        return None, f"脚本名含非法字符：{script!r}"
    # 解析入口三级兜底：①包根薄壳（与原重建命令行为一致）②modules/<pkg>/ 真实现
    # （paths.src，开发树分包结构）③modules/<script>.py（扁平发布包结构）；
    # 无论哪条路都强校验在包根目录内（防路径穿越/外部脚本）
    p = paths.ROOT / script
    if not p.exists():
        p = paths.src(script)
    if not p.exists():
        p = paths.MODULES / script
    try:
        rp = p.resolve()
        rp.relative_to(paths.ROOT.resolve())
    except Exception:
        return None, f"脚本越出包根目录：{script}"
    if not rp.exists() or rp.suffix != ".py":
        return None, f"脚本不存在或不是 .py：{script}"
    args = [str(a) for a in (spec.get("args") or [])]
    for a in args:
        if _META_CHARS.search(a):
            return None, f"参数含非法字符：{a!r}"
    return [sys.executable, str(rp), *args], " ".join([script, *args])


def spec_display(spec: dict) -> str:
    """规格的展示串（仅用于打印，不参与执行）。"""
    parts = [str(spec.get("script") or "")] + [str(a) for a in (spec.get("args") or [])]
    return " ".join(p for p in parts if p)


def _fingerprint_of(path) -> str:
    """读取文件里记录的指纹（有则返回，没有返回空串）。"""
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except Exception:
        return ""
    meta = doc.get("_generated_by") if isinstance(doc, dict) else None
    return str((meta or {}).get("fingerprint") or "")


def _current_fingerprint() -> str:
    try:
        from modules.engine import score_fingerprint as SF
        return SF.compute_fingerprint()
    except Exception:
        return ""


def survey() -> list[dict]:
    rows = []
    for name in sorted(paths.GENERATED_JSON):
        p = paths.GEN_DIR / name
        spec = paths.spec(name)
        fp = _fingerprint_of(p) if p.exists() else ""
        rows.append({
            "name": name,
            "path": p,
            "exists": p.exists(),
            "size_kb": round(p.stat().st_size / 1024, 1) if p.exists() else 0.0,
            "spec": spec,
            "fingerprint": fp,
            "stale": bool(fp and _current_fingerprint() and fp != _current_fingerprint()),
        })
    return rows


def survey_stamped_pools() -> list[dict]:
    """随包的候选池快照带打分指纹；版本/口径一变就该重算，否则出榜会被指纹门禁拦下。

    用户 2026-11-21 的判断："有些数据会随着版本号提高失效的吧" —— 是的，
    指纹 = 打分代码哈希 + 配置哈希 + 版本号。这里把「已失效的快照」显式列出来，
    免得用户跑到 pipeline 才被拦、还看不懂为什么。
    """
    cur = _current_fingerprint()
    out = []
    if not cur:
        return out
    for d in (paths.CAT_DIR, paths.GEN_DIR):
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.json")):
            fp = _fingerprint_of(f)
            if fp and fp != cur:
                out.append({"name": f.name, "path": f, "fp": fp})
    return out


def print_check(rows: list[dict]) -> int:
    missing = [r for r in rows if not r["exists"]]
    stale = [r for r in rows if r["exists"] and r["stale"]]
    print("=" * 78)
    print(f"生成物体检（data/gen/）  共 {len(rows)} 项：在 {len(rows) - len(missing)} / 缺 {len(missing)}")
    print("=" * 78)
    for r in rows:
        flag = "缺失" if not r["exists"] else ("过期" if r["stale"] else "OK  ")
        net = "联网" if r["spec"].get("needs_net") else "离线"
        semi = "·需前置" if r["spec"].get("semi") else ""
        size = f"{r['size_kb']}KB" if r["exists"] else "—"
        print(f"\n[{flag}] {r['name']}  ({size}, {net}{semi})")
        if r["spec"].get("script"):
            print(f"        重建：python3 {spec_display(r['spec'])}")
        if r["spec"].get("note"):
            print(f"        说明：{r['spec']['note']}")
    print()
    print("人工事实库（源码树/仓库保留；发布包零 JSON 不带，新装包靠重建或分发渠道补回）：")
    for name in sorted(paths.CURATED_JSON):
        p = paths.CAT_DIR / name
        print(f"  {'OK  ' if p.exists() else '缺失'}  {name}"
              f"  ({round(p.stat().st_size/1024, 1)}KB)" if p.exists() else f"  缺失  {name}")
    pools = survey_stamped_pools()
    if pools:
        print(f"\n候选池快照指纹已过期（{len(pools)} 个）："
              + "、".join(p["name"] for p in pools))
        print("  含义：这些池子是按旧版打分代码/配置算的，直接出榜会被指纹门禁拦。")
        print("  处理：重跑池构建（推荐，数据本来就是随版本生成），或对确认口径未变的老池"
              "`python3 score_fingerprint.py --stamp <池.json>` 重新打标。")
    if missing:
        print(f"\n→ 缺失 {len(missing)} 项，跑 `python3 bootstrap_data.py --apply` 重建。")
    if stale:
        print("\n→ 生成物指纹过期：" + "、".join(r["name"] for r in stale))
    return 0 if not missing else 1


def run_one(row: dict) -> tuple[bool, str]:
    argv, disp = _spec_argv(row["name"])
    if not argv:
        return False, disp
    print(f"\n[run] {row['name']}: python3 {disp}")
    t0 = time.time()
    # 子进程钉死包根为 PYTHONPATH：直接跑 modules/<pkg>/ 真实现时也能 import paths
    env = dict(os.environ)
    env["PYTHONPATH"] = HERE
    # v10.87.0：显式 utf-8 + errors=replace。text=True 不指定 encoding 时用
    # locale 默认编码——中文 Windows（cp936）上子进程输出 UTF-8 中文会触发
    # reader thread 的 UnicodeDecodeError，stdout 直接变 None，
    # 「bootstrap 重建」这条用户天天用的链路在中文系统上必崩。
    p = subprocess.run(argv, shell=False, cwd=HERE, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    out = (p.stdout or "").strip().splitlines()
    err = (p.stderr or "").strip().splitlines()
    tail = " | ".join((out or err)[-3:])[:300]
    cost = time.time() - t0
    ok = p.returncode == 0 and row["path"].exists()
    print(f"      {'ok' if ok else 'FAIL'} ({cost:.1f}s) {tail}")
    return ok, tail


def main() -> int:
    ap = argparse.ArgumentParser(description="生成物一键重建")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--all", action="store_true", help="已存在的也重算")
    ap.add_argument("--force", action="store_true", help="覆盖已有（配 --only 用）")
    ap.add_argument("--only", action="append", default=None, help="只处理指定文件（可重复）")
    ap.add_argument("--include-semi", action="store_true", help="连需前置输入的半自动项也跑")
    a = ap.parse_args()

    rows = survey()
    if a.only:
        unknown = [n for n in a.only if n not in paths.GENERATED_JSON]
        if unknown:
            print(f"[ERROR] 不在生成物名单：{unknown}；可选：{sorted(paths.GENERATED_JSON)}")
            return 2
        rows = [r for r in rows if r["name"] in a.only]

    if not a.apply:
        return print_check(rows)

    todo = []
    for r in rows:
        if r["exists"] and not (a.all or a.force):
            continue
        if r["spec"].get("semi") and not a.include_semi:
            print(f"[skip] {r['name']}：需前置输入（{r['spec'].get('note', '')}）")
            continue
        todo.append(r)
    if not todo:
        print("没有需要重建的生成物（--all / --force 可强制重算）。")
        return 0

    print(f"待重建 {len(todo)} 项：" + "、".join(r["name"] for r in todo))
    results = [(r["name"], *run_one(r)) for r in todo]

    failed = [n for n, ok, _ in results if not ok]
    print("\n" + "=" * 78)
    print(f"完成：成功 {len(results) - len(failed)} / 失败 {len(failed)}")
    for n in failed:
        spec = paths.spec(n)
        print(f"  ✗ {n}  → 看上面的输出；重建：python3 {spec_display(spec)}")
        if spec.get("semi"):
            print(f"    这是半自动项：{spec.get('note', '')}")
    print("=" * 78)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
