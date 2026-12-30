# -*- coding: utf-8 -*-
"""内置品类镜像同步工具（v10.87.0 / BUG-191）

BUILTIN（modules/contracts/builtin_categories.py）是纯规则品类配置的唯一可写源：
load_category 只读它，发布包零 JSON 也靠它物化。源码树里的 categories/<id>.json
只是给回归核对用的镜像——**直接改镜像不会生效**（历史上 car_midsuv_bev/car_ev/
car_midsedan_allprice 三个镜像已因此与 BUILTIN 漂移而无人发现）。

用法（维护动作，须先改 BUILTIN 再同步镜像）：
    python -m modules.board.builtin_mirror --sync-mirrors
本模块不参与出榜链路，只被维护命令与 bug_regression t191 调用。
"""
from __future__ import annotations

import json
import os

import paths
from modules.contracts.builtin_categories import BUILTIN


def write_mirrors(dst_dir: str | None = None) -> list[str]:
    """把 BUILTIN 逐品类幂等写回 categories/<id>.json 镜像；返回被改写的品类 id 列表。"""
    if dst_dir is None:
        dst_dir = str(paths.CAT_DIR)
    changed: list[str] = []
    for cid, cfg in BUILTIN.items():
        p = os.path.join(dst_dir, cid + ".json")
        body = json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
        old = open(p, encoding="utf-8").read() if os.path.exists(p) else None
        if old != body:
            with open(p, "w", encoding="utf-8") as f:
                f.write(body)
            changed.append(cid)
    return changed


if __name__ == "__main__":
    import sys
    if "--sync-mirrors" in sys.argv:
        ch = write_mirrors()
        print("[sync-mirrors] 已同步:", ", ".join(ch) if ch else "(无需改动)")