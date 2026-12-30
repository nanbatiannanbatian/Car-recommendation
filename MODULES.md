# 模块结构与契约（v10.88.0 校准）

> 回答三个问题：**代码在哪、边界在哪、能不能单独拿走用**。改代码前读这里 + 目标包 `__init__.py`。
> 口径与出榜规矩以 `SKILL.md` 为准，逐版演进见 `references/evolution.md`；本文件只描述「当前」结构。

## 1. 目录与职责（8 个包，共 150+ 模块）

```
paths.py                 路径唯一事实源：ROOT / cat() / gen() / src() / module() / GENERATED_JSON|SPEC
modules/
  contracts/   (7)        零依赖零 IO：builtin_categories（纯规则品类配置唯一可写源）、candidate_schema、
                          model_names（canon 归一化）、safety_score、trims_schema、vehicle_facts_seed
  data/        (3)        事实源读取视图：runtime_data（运行时空骨架）、trims_store（人工库+自动库合流）
  research/   (42)        **唯一网络出口**：取数/检索/证据采集/同步（fetch_dcd_sales、fetch_specs、fetch_cncap、
                          fetch_complaints、filings、ah_series、auto_trims、fill_experience、universe_build、
                          crash_auto_verify、lifecycle_*、data_freshness、data_bootstrap 等）
  physics/     (2)        ev_range_model：续航物理模型（常量单一事实源，零依赖）
  envscore/    (6)        engine（环境分/续航/TCO 唯一事实源，纯函数）+ engine.js 浏览器镜像 + cost_params /
                          price_model / build_energy_compare
  engine/     (46)        打分与门禁：leaderboard（只读 BUILTIN）、ranking、energy_router、param_score、trim_*、
                          robust、evidence_gate、space_consistency、powertrain_efficiency、rule_adjust、
                          value_residual、anchor_pool、quality/reliability_score、holding_cost、rank_band、
                          safety_check、level_gate、lifecycle_confirm、score_fingerprint 等
  board/      (32)        出榜与页面：pipeline、board_v2、board_view、render_board_html、master_pool、monthly、
                          sales_index（销量索引/级别 join）、builtin_mirror（镜像同步）、filings_board（待上市申报）、
                          bootstrap、vehicle_review（单车评价：优缺点+值不值买）、forecast、warehouse、backfill、ice_board 等
  regress/    (20)        回归与审计（不随包）：bug_regression（含 negative_regression 反向注入）、layout_regress、
                          iron_rules、package_audit、build_release_regress、vehicle_review_regress、
                          energy_router/energy_compare/param_score/tco_cost/power_split/derive_consistency/
                          env_equivalence/midsuv_full + DOM 实跑 *.js
data/gen/                 可重建生成物（打包排除）
categories/               人工配置与事实库源码树（发布包零 JSON，纯规则品类由 BUILTIN 物化）
runs/ dist/ tools/        产物 / 发行 zip / 一次性脚本（均不打包）
```

## 2. 依赖方向（硬约束，layout_regress 守护）

```
contracts（零依赖、零 IO、不 import 本项目其他包）
   ↑
data ─→ contracts
research ─→ contracts, data
physics ─→ contracts
envscore ─→ physics, contracts, data
engine ─→ contracts, data
board ─→ engine, research, envscore, physics, contracts, data
regress ─→ 任意（测试可读全部）
```

- `engine` 不得 import `board`；`research` 不得 import `engine`（历史倒挂已下沉到 contracts）。
- **网络出口唯一**：除 `research/` 外不得 import requests/urllib/httpx/aiohttp/http.client；
  新增数据源必须注册进 `research/trim_sources.SOURCES`（结构化源在前、存在性核对兜底）。
- **契约层零 IO**：工具/同步脚本不得放进 `contracts/`（如镜像同步放在 `board/builtin_mirror.py`）。

## 3. 品类配置的单一事实源（v10.87.0 / BUG-191）

- `modules/contracts/builtin_categories.py` 的 `BUILTIN` 是纯规则品类配置**唯一可写源**（发布包零 JSON 的运行时兜底）。
- `categories/<id>.json` 只是源码树回归镜像，**直接改镜像不会生效**；改完必须运行
  `python -m modules.board.builtin_mirror --sync-mirrors` 同步，`bug_regression` 的 t191 锁死零漂移。
- `engine/anchor_pool.py` 例外：它直接用 `paths.cat()` 读镜像里的 `anchor_pool.path`（子榜固定锚点快照），
  主榜按 BUG-187 一律本池现算、不读快照。

## 4. 数据落盘

**判据：能不能用代码重新生成。** 名单单一事实源 `paths.GENERATED_JSON` / `CURATED_JSON` / `GENERATED_SPEC`
（`build_release` 与 `layout_regress` 复用，不各自维护）。

| 类别 | 位置 | 打包 |
|---|---|---|
| 可重建生成物（trims / ice_crash / cell_facts / sales_index 等） | `data/gen/` | 排除 |
| 人工事实库/口径配置（逐车证据、碰撞映射、品类 JSON 源码镜像等） | 运行时 categories 目录 / data/gen 物化 | 源码树保留、发布包零 JSON |
| 跑批产物 | `runs/` | 排除 |
| 发行 zip | `dist/` | 排除 |

读写一律走 `paths.cat()` / `paths.gen()` / `paths.src()`；禁止手拼 `categories` 路径（回归会拦）。
人工车名与销量榜名称对不上时（省品牌前缀 / 英文品牌如 ZEEKR、Model Y），走
`board/sales_index.py` 的 `_level_keys` 三级兑底 + `brand_aliases` 别名表，**不要写死单车映射**。

## 5. 生成物重建（新装包首跑）

```bash
python bootstrap_data.py --check
python bootstrap_data.py --apply
python bootstrap_data.py --apply --all --force
```

`build_cell_facts.py`、`ice_crash.py`、`auto_trims.py --apply`、`master_pool.py --intake --month <YYYYMM> --apply`、
`universe_build.py`、`facts_sync.py --apply` 等入口由 `paths.GENERATED_SPEC` 登记；新增不打包生成物必须同时登记
重建规格，否则 `layout_regress` 报「每个生成物都有重建规格」失败。

## 6. 回归怎么跑（改完代码必须全跑；回归脚本不随包）

| 脚本 | 守什么 | 规模（v10.87.0） |
|---|---|---|
| `iron_rules` | 铁律（版本同步/联网出口/页面无版本号等） | 自动检查 + 5 条不可代码化清单 |
| `layout_regress` | 结构/依赖/契约层零 IO/生成物可重建/路径收口/打包排除 | 18 项 |
| `bug_regression` | 历史 bug 断言 + 反向注入回测（negative_regression） | 189 项，123+ 条注入 |
| `package_audit` | 发布包确定性体检（源码树 + 解压后 zip） | 15 + 12 项 |
| `build_release_regress` | 打包：白名单/体积/排除/压缩自测 | 97 项 |
| `energy_router_regress` / `energy_compare_regress` | 榜型判定 / 环境分比较器 | 37 / 21 项 |
| `vehicle_review_regress` | 单车评价：名称解析/同级对照/缺分判未核验/硬风险降级/结论噪声 | 18 项（含 2 条反向注入） |
| 其余专项回归 | param_score / tco_cost / power_split / derive_consistency / env_equivalence | 各自全绿 |

改评分代码或品类配置后须重打指纹（`score_fingerprint --stamp <pool> --config <cfg>`）；发版须升 `SKILL.md` frontmatter version 并同步 README 开头版本号，再 `build_release.py`。断言读 `paths.src()` 真实现，不读根目录薄壳。