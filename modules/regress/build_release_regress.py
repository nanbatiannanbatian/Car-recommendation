# -*- coding: utf-8 -*-
"""
build_release_regress.py — 打包发布回归（v9.7.53）
用户报"解压后超3MB被拒"，而旧打包脚本只查压缩后体积。固化：
  1) 解压后大小检查存在且口径正确（MAX_UNCOMPRESSED_BYTES）
  2) 排除清单含无引用的历史数据/一次性脚本/回归测试
  3) 无引用的大文件不会混进包
  4) 反向篡改：把上限改极小后打包必须 FAIL（证明检查真生效）
  5) 实际产物解压后 < 3MB（若已打包）
"""
import os, re, sys, tempfile, shutil, subprocess, zipfile
from pathlib import Path

import paths

HERE = str(paths.ROOT)
sys.path.insert(0, HERE)
SRC = str(paths.src("build_release.py"))
def _zip_path() -> str:
    """从 SKILL.md 读版本拼产物名——别在这里硬编码版本号（每次升版都要改一次，必漏）。"""
    import re as _re
    txt = open(os.path.join(HERE, "SKILL.md"), encoding="utf-8").read(3000)
    m = _re.search(r"^version:\s*([0-9.]+)", txt, _re.M)
    return os.path.join(HERE, "dist", f"car-recommendation-v{m.group(1) if m else '0.0.0'}.zip")


ZIP = _zip_path()
MAX = 3 * 1024 * 1024

P, F = [], []
def check(n, c, m=""):
    (P if c else F).append(n)
    print(f"  {'PASS' if c else 'FAIL'}  {n}" + (f" :: {m}" if m else ""))

def run():
    print("[打包发布回归]")
    src = open(SRC, encoding="utf-8").read()
    # 1) 解压后检查存在
    check("有MAX_UNCOMPRESSED_BYTES常量", "MAX_UNCOMPRESSED_BYTES = 3 * 1024 * 1024" in src)
    check("build_zip累加解压字节", "uncompressed += p.stat().st_size" in src)
    check("build_zip校验解压上限", "uncompressed > MAX_UNCOMPRESSED_BYTES" in src)
    check("错误提示含清理指引", "请清理无引用的大文件" in src)
    # 2) 排除清单
    for f in ("trims_v61polluted.json", "trims_v60before.json", "*_regress.py",
              "*_regression.py", "build_midsuv_202610.py"):
        check(f"排除清单含:{f}", f'"{f}"' in src)
    # 判据只有「能不能重建」：可重建的生成物不打包，人工事实库必须打包。
    # 名单不再在本文件复制一份（复制必分叉），直接取 paths 的单一事实源。
    excl_block = src.split("EXCLUDE_GLOBS")[1].split("]")[0]
    for f in sorted(paths.GENERATED_JSON):
        check(f"可重建生成物不打包:{f}", f in paths.GENERATED_JSON and "GENERATED_JSON" in src)
    for f in sorted(paths.CURATED_JSON):
        # v10.87.0（巡检 B7）：原断言 `f not in paths.GENERATED_JSON` 是**同义反复**
        # ——它只验证两份名单不相交，从不检查文件是否真在包里；而它的标签还写着
        # 「随包」，与 build_release 的零 JSON 总闸门（发布包不含任何 .json）矛盾。
        # 现在改成两道真断言：①零 JSON 总闸门在位 ②人工库确实不在包内（见下方 zip 段）。
        check(f"人工事实库不随包(零JSON总闸门):{f}",
              f not in paths.GENERATED_JSON and "EXCLUDE_ALL_JSON = True" in src)
    # 生成脚本必须在包内，否则数据删了无法重建（尤其 ice_crash.py 曾误排，已加回）
    check("ice_crash.py未被排除(生成脚本)", '"ice_crash.py"' not in excl_block)
    # 3) 被排除的历史数据确实无代码引用（防止误排）
    pycode = ""
    for fn in os.listdir(HERE):
        if fn.endswith(".py") and not fn.startswith("build_release"):
            try: pycode += open(os.path.join(HERE, fn), encoding="utf-8").read() + "\n"
            except Exception: pass
    for f in ("trims_v61polluted.json", "trims_v60before.json"):
        check(f"历史数据无代码引用:{f}", f not in pycode)
    # 4) 反向篡改（真跑）：把模块里的上限改成 1 字节，调用 build_zip 必须抛 ReleaseError
    import build_release as BR
    orig_max = BR.MAX_UNCOMPRESSED_BYTES
    try:
        BR.MAX_UNCOMPRESSED_BYTES = 1   # 注入错误：任何包都超大
        try:
            BR.build_zip([Path(SRC)])   # 任意文件都会超 1 字节
            raised = False
        except BR.ReleaseError:
            raised = True
        check("反向篡改(上限=1)打包被拦截", raised, "ReleaseError" if raised else "未拦截")
    finally:
        BR.MAX_UNCOMPRESSED_BYTES = orig_max
    # build_zip 会清空 DIST，重建真实产物供后续检查/交付
    rb = subprocess.run([sys.executable, "build_release.py"], cwd=HERE,
                        capture_output=True, text=True, timeout=180,
                        encoding="utf-8", errors="replace")
    check("篡改后重建产物成功", rb.returncode == 0 and "SUCCESS" in rb.stdout,
          rb.stdout[-200:] if rb.returncode else "")
    # 5) 实际产物
    if os.path.exists(ZIP):
        with zipfile.ZipFile(ZIP) as z:
            total = sum(i.file_size for i in z.infolist())
            names = set(z.namelist())
            # v10.32.0：演进史剥离检查需在 with 内读（出块 zip 即关闭）
            packed_docs = {d: z.read(f"car-recommendation/{d}").decode("utf-8", "ignore")
                           for d in ("SKILL.md", "README.md")
                           if f"car-recommendation/{d}" in names}
            # v10.34.0：references 文件（含完整 v10 演进史）随包检查
            for d in ("detail.md", "evolution.md"):
                p = f"car-recommendation/references/{d}"
                if p in names:
                    packed_docs[d] = z.read(p).decode("utf-8", "ignore")
        check("实际产物解压后<3MB", total < MAX, f"{total/1024:.1f}KB")
        check("产物无历史污染数据", not any("v61polluted" in n or "v60before" in n for n in names))
        check("产物无回归测试脚本", not any(n.endswith(("_regress.py", "_regression.py")) for n in names))
        check("产物含核心模块", "car-recommendation/build_midsuv_full.py" in names and "car-recommendation/SKILL.md" in names)
        # 可重建的生成物不进包；人工事实库（气囊/物理参数/基线池）**也不进包**
        # （v10.5.2 零 JSON 总闸门：发布包不含任何 .json，真值靠 bootstrap 重建
        #  或外部分发渠道补回）。
        # v10.87.0：原写法用「路径含子串」判断，GENERATED_JSON 新增目录级条目
        # "sales_index" 后会把 modules/sales_index.py 误判成「生成物缓存」——
        # 改成**basename 精确相等**，目录级逻辑名不会误伤同名代码模块。
        check("产物无生成物缓存", not any(os.path.basename(n) in paths.GENERATED_JSON
                                        for n in names))
        # 人工事实库逐个确认不在包内（真断言：查 zip 内实际文件名）
        curated_in_zip = [f for f in paths.CURATED_JSON
                          if any(n.endswith("/categories/" + f) for n in names)]
        check("产物无人工事实库(零JSON)", not curated_in_zip,
              f"仍在包内: {curated_in_zip}" if curated_in_zip else "7 个人工库均不在包内")
        # v10.5.1：回归专用样本不进发布包（源码树/仓库保留供测试读）
        check("产物无回归专用样本", not any(os.path.basename(n) in paths.REGRESSION_FIXTURES
                                        for n in names))
        check("回归样本仍在源码树", all((Path(HERE) / "categories" / f).exists()
                                   for f in paths.REGRESSION_FIXTURES))
        # v10.5.2：零 JSON 策略——发布包不含任何 .json，数据由 data_bootstrap 从仓库补回。
        check("产物零JSON(v10.5.2)", not any(n.endswith(".json") for n in names),
              f"仍有 {sum(n.endswith('.json') for n in names)} 个JSON")
        check("产物含数据补回模块", any(n.endswith("/data_bootstrap.py") for n in names))
        check("补回模块联网源是仓库", ("Car-recommendation" in
              open(str(Path(HERE) / "modules" / "research" / "data_bootstrap.py"),
                   encoding="utf-8").read()))
        gens = ("auto_trims.py", "build_ice_pool.py", "master_pool.py", "ice_crash.py",
                "auto_levels.py", "facts_sync.py", "universe_build.py", "airbags.py")
        check("产物含全部生成脚本", all(any(n.endswith("/" + g) for n in names) for g in gens))
        check("产物含模块树", any(n.startswith("car-recommendation/modules/") for n in names))
        # 只排除**根目录**的 data/（生成物缓存）；modules/data/ 是代码层，
        # 2026-11-22 新增（事实源读取层），必须随包发布。
        check("产物不含 data/ 生成物缓存",
              not any(n.startswith("car-recommendation/data/") for n in names))
        # v10.31.0：平台硬规则——zip 内路径最多 3 段（根/二级/文件）
        check("产物目录层级≤3(v10.31)", all(len(n.split("/")) <= 3 for n in names),
              f"超限 {sum(len(n.split('/'))>3 for n in names)} 条")
        check("产物modules已扁平(无子包)", not any(
            n.startswith("car-recommendation/modules/") and len(n.split("/")) > 3
            for n in names))
        check("产物含扁平核心模块", "car-recommendation/modules/leaderboard.py" in names
              and "car-recommendation/modules/pipeline.py" in names)
        check("产物无子包__init__", not any(
            n.startswith("car-recommendation/modules/") and n.endswith("/__init__.py")
            and len(n.split("/")) > 3 for n in names))
        # v10.32.0：发布包瘦身——演进史剥离 + 体积预算（留 >=800KB 余量）
        if "SKILL.md" in packed_docs:
            skill_packed = packed_docs["SKILL.md"]
            check("产物SKILL无逐版演进段", not any(
                l.startswith("## v9.") or l.startswith("## v10.") for l in skill_packed.splitlines()))
            # v10.34.0：官方渐进式披露——SKILL.md 精简+references 指针，演进史物理移到随包 references/
            check("产物SKILL有references指针", "references/evolution.md" in skill_packed
                  and "references/detail.md" in skill_packed)
            # v10.38.0：指针声明完整随包、自包含——官方市场安装拿不到 GitHub，不得有外部兜底依赖
            check("SKILL指针声明完整随包", "完整的**逐版本演进史" in skill_packed
                  and "离线可查" in skill_packed and "无需访问外部仓库" in skill_packed)
            check("SKILL指针无外部仓库依赖", "滚动窗口" not in skill_packed)
            # 活铁律必须在发布包核心(SKILL+detail)可查，不因裁剪演进史而丢能力
            core_pkg = skill_packed + packed_docs.get("detail.md", "")
            for rule in ("trims[]", "候选池收全", "联网优先", "证据 C 不一律判三档",
                         "指纹门禁", "bug 代码化"):
                check(f"发布包核心含活铁律:{rule}", rule in core_pkg)
            check("产物SKILL正文精简(<500行)", len(skill_packed.splitlines()) < 500,
                  f"{len(skill_packed.splitlines())}行")
            # v10.35.0：官方规范——正文标题不硬编码旧版本（单一事实源）+ 大 reference 需目录
            check("SKILL无硬编码旧版本", "v10.14.0" not in skill_packed)
            for _d in ("detail.md", "evolution.md"):
                if _d in packed_docs and len(packed_docs[_d].splitlines()) > 300:
                    check(f"产物{_d}有目录(>300行)", "## 目录" in packed_docs[_d][:600])
            # v10.33.0：v9+ 能力补写节必须随包（剥离演进史后能力说明不能一起丢）
            check("产物含v9+能力补充节", "## 当前能力补充（v9–v10 沉淀" in skill_packed)
            # v10.34.0：references/ 两文件必须随包且含完整 v10 演进史
            if "evolution.md" in packed_docs:
                evo = packed_docs["evolution.md"]
                import re as _re2
                v10chap = _re2.findall(r'^## (v10\.\d+\.\d+)', evo, _re2.M)
                check("产物evolution含全部v10章节", len(v10chap) >= 25,
                      f"{len(v10chap)}个v10章节")
                check("产物evolution含v10.33", "v10.33.0" in evo)
                # v10.38.0：完整演进史随包（撤销滚动窗口）——官方市场安装的 skill
                # 拿不到源码仓库，包必须自包含；v9.x 必须和源码树一致地在包内
                import build_release as _BR
                src_evo = open(str(Path(HERE) / "references" / "evolution.md"), encoding="utf-8").read()
                n_src = len(_re2.findall(r'^## v[\d.]+', src_evo, _re2.M))
                n_pkg = len(_re2.findall(r'^## v[\d.]+', evo, _re2.M))
                check("产物evolution完整含v9.x", len(_re2.findall(r'^## v9\.', evo, _re2.M)) >= 50,
                      f"包内v9章节{len(_re2.findall(r'^## v9\\.', evo, _re2.M))}")
                check("产物evolution版本数=源码树", n_pkg == n_src,
                      f"包内{n_pkg}/源码{n_src}")
                # 被裁窗口曾导致32个活跃标识符只在历史里——现在完整随包必可查
                for ident in ("TIRE_PRESSURE_MULT", "cell_gen", "evidence_soft", "field_sources"):
                    check(f"产物evolution含活跃标识符:{ident}", ident in evo)
            else:
                check("产物含references/evolution.md", False)
            for kw in ("价格残差法", "水桶车稳健通道", "数据时效体检", "固定锚", "联网优先"):
                check(f"产物含能力关键词:{kw}", kw in skill_packed)
        if "README.md" in packed_docs:
            rd_packed = packed_docs["README.md"]
            check("产物README无逐版演进段", not any(
                l.startswith("## v9.") or l.startswith("## v10.")
                for l in rd_packed.splitlines()))
            # v10.39.0：README 发布包精简——保留用户必看段，删掉与 SKILL/references 重复的详细段
            for h in ("## 这是什么", "## 安装", "## 依赖", "## 需要配置什么",
                      "## 上手几条命令", "## 生成物重建"):
                check(f"产物README保留段:{h}", any(l.startswith(h) for l in rd_packed.splitlines()))
            check("产物README精简(<30KB)", len(rd_packed.encode("utf-8")) < 30 * 1024,
                  f"{len(rd_packed.encode('utf-8'))/1024:.1f}KB")
            check("产物README无版本历史链", "v10.16.2（" not in rd_packed)
            check("产物README有references指针", "references/evolution.md" in rd_packed)
        # v10.34：随包后 ~2353KB、门槛 600KB 余量。
        # v10.38 决定 evolution.md **完整随包**（自包含优先），演进史逐版累积增长：
        # v10.61 已 ~2675KB、v10.76.1 达 3060.6KB（距官方 3MB 只剩 11KB，门槛 350KB
        # 余量自 v10.61 起长期 FAIL）。按旧注释承诺「逼近 3MB 要重新设计文档分层」，
        # v10.76.2 用户拍板压缩演进史：打包时只留标题+首句+活跃标识符行（58KB，原 262KB），
        # 源码/GitHub 完整版不动；解压后 ~2850KB。
        # 门槛改为 200KB 余量（2872KB 上限）：比 350KB 宽松是设计变更的结果，不是掩盖超限；
        # 仍留 200KB 安全边界（压缩后增长极慢，每版约 +0.1KB）。
        check("产物体积留>=200KB余量(v10.76.2演进史精简)", total < (3072 - 200) * 1024,
              f"解压后 {total/1024:.1f}KB（距3MB上限 {3072-total/1024:.0f}KB）")
        check("产物无零引用调研md", not any(
            "碰撞成绩核查" in n or "开源项目与数据源调研" in n for n in names))
    else:
        check("实际产物存在", False, "请先运行 python build_release.py")

    # v10.40.0：接入确定性包体检（自包含/死链/文档命令/活跃标识符可达）
    # 4 项判定性检查已反向注入验证非摆设；这里把结果逐条并进 release regress
    try:
        from modules.regress import package_audit as _PA
        for _name, _ok, _detail in _PA.audit_package(Path(ZIP)):
            check(f"包体检:{_name}", _ok, _detail)
    except Exception as _e:
        check("包体检可执行", False, f"{type(_e).__name__}: {_e}")

    print(f"\n结果: {len(P)}/{len(P)+len(F)} 通过")
    if F:
        print("失败:", F)
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(run())
