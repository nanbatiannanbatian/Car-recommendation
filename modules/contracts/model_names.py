# -*- coding: utf-8 -*-
"""model_names.py —— 车名归一化（全项目单一事实源，契约层）

为什么独立成模块：
  之前 `canon()` 只写在 board/master_pool.py 里，engine/cross_verify.py 为了跨库对齐车名
  反向 import 了 board（engine -> board，依赖倒挂）；异常兜底还换成了一个不等价的
  `lambda s: s.strip().lower()`——一旦 import 失败，两边归一化规则静默分叉，
  跨库核验会「对齐不上」却看不出原因。

  归一化规则属于数据契约，v10.1 起归 contracts（比 research 还低的契约层），谁都能往下用，不许反过来。

规则：去空格/全角空格/中点/连字符/斜杠/括号/加号；去尾部「纯电版/纯电动/纯电/EV/BEV」；
      保留品牌前缀（避免误并不同车），最后转小写。
"""
from __future__ import annotations


def canon(model: str) -> str:
    """去重键：去空格/标点/纯电后缀，保留品牌（不剥品牌前缀，避免误并不同车）。"""
    t = str(model or "").strip()
    for ch in (" ", "　", "·", "-", "_", "/", "（", "）", "(", ")", "＋", "+"):
        t = t.replace(ch, "")
    for suf in ("纯电版", "纯电动", "纯电", "EV", "ev", "BEV", "bev"):
        # v10.80.0：余段阈值 3→1——单字基名（汉EV/元EV/唐EV）也是真车系，
        # 且后缀表本身限定动力后缀词，不会误切非后缀名；余段≥1 保证不吞全名。
        if t.endswith(suf) and len(t) - len(suf) >= 1:
            t = t[: -len(suf)]
            break
    return t.lower()


def selftest() -> None:
    assert canon("大众 ID.AURA T6") == canon("大众ID.AURA T6"), "canon 空格"
    assert canon("零跑C11纯电版") == canon("零跑C11"), "canon 纯电后缀"
    assert canon("MG 07 EV") == canon("MG07"), "canon EV后缀"
    assert canon("汉EV") == canon("汉"), "canon 单字基名 EV 后缀（v10.80.0）"
    assert canon("纯电") == "纯电" and canon("ev") == "ev", "canon 不得把全名后缀吞成空串"
    # 保留品牌：不同品牌同后缀不得并车
    assert canon("比亚迪e7") != canon("吉利e7"), "canon 误并不同品牌"
    print("model_names selftest OK")


if __name__ == "__main__":
    selftest()
