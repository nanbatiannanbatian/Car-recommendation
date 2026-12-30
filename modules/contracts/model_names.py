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

import re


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


def norm_punct(s: str) -> str:
    """只去标点/空白、**不动词尾**（不剥 EV/纯电/BEV 后缀）——文本与表格行匹配用。

    v10.87.0（巡检 B1）：此前 `leaderboard._norm_name` 与 `ranking._norm` 各自抄了
    一份完全相同的正则（两处独立副本 = 两个真相源，改一处忘一处就静默分叉）。
    现在两份都转发到这里，**行为逐字不变**。

    与 canon 的分工（别混用）：
      canon      —— 跨库**键空间**归一（销量榜 ↔ 候选池 ↔ 物理库 join），会剥
                    EV/纯电 后缀（「海豹06EV」≡「海豹06」）。
      norm_punct —— **文本/表格行**匹配（来源正文里是否提到该车、把外部表格行
                    归到池内哪一款车），**保留** EV/纯电 后缀。
                    原因：这里做的是「归属判断」，一旦归并过头（把「元EV」并到
                    「元UP」）就会把别车的事实算到这台车头上——错并比漏并更贵。
    """
    import re as _re
    return _re.sub(r"[\s·（）()\-—_/]+", "", str(s or "")).lower()


def selftest() -> None:
    assert canon("大众 ID.AURA T6") == canon("大众ID.AURA T6"), "canon 空格"
    assert canon("零跑C11纯电版") == canon("零跑C11"), "canon 纯电后缀"
    assert canon("MG 07 EV") == canon("MG07"), "canon EV后缀"
    assert canon("汉EV") == canon("汉"), "canon 单字基名 EV 后缀（v10.80.0）"
    assert canon("纯电") == "纯电" and canon("ev") == "ev", "canon 不得把全名后缀吞成空串"
    # 保留品牌：不同品牌同后缀不得并车
    assert canon("比亚迪e7") != canon("吉利e7"), "canon 误并不同品牌"
    # norm_punct：只去标点、保留 EV/纯电 后缀（与 canon 分工明确）
    assert norm_punct("海豹06EV") == "海豹06ev", "norm_punct 不得剥 EV 后缀"
    assert norm_punct("深蓝 L-06") == "深蓝l06", "norm_punct 去标点"
    assert norm_punct("零跑C11纯电版") == "零跑c11纯电版", "norm_punct 不得剥纯电后缀"
    print("model_names selftest OK")


if __name__ == "__main__":
    selftest()
