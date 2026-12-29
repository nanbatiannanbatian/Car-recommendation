# 详细能力与模块手册（v4–v8 章节）

> 本文件是 SKILL.md 的按需加载参考：各模块的详细口径、用法、边界。核心铁律与当前能力摘要见 SKILL.md。

## 目录

- 榜单口径协议 ranking.py（v4.1）+ 榜序复核 pairwise.py（v4.2）
- 品类无关排行榜引擎 leaderboard.py（v4.2）
- 稳健性与用户优先级（robust.py，v4.3）
- 四个外部项目的借鉴（v4.4）
- 三档分级（`--tier`）——当分差小于算法噪声时，不要给名次
- 取数链：AKShare + OpenCLI（v4.6）
- 为什么出榜流程不含 LLM/辩论（v4.9）
- 月度自动化（monthly.py）
- 多榜口径与生命周期（v5.1）
- 防错四件套（v5.2）：漏车、误判周期、拍分、拍阈值
- 入池规则与安全数据源（v5.4）
- 工信部备案预测与第三方视频证据（v5.5）
- 边界与合规
- 被动安全气囊：事实列与受限修正（v5.8 · 方案 A）
- v5.9 · 安全分对齐、细分维度决策表与官网配置事实库
- 6 具体配置推荐与配置阶梯（v6.0）
- 用户偏好档：电池优先（参考，不改默认分）
- 数据源扩展（2026-11-17 核实落地，不进分）
- 统一证据采集（内建，原 research-collector 能力已整合 v9.7.38）

## 榜单口径协议 ranking.py（v4.1）+ 榜序复核 pairwise.py（v4.2）

排行榜 / 横评 / 购车类问题的失败，很少是「模型不会写」，而是**口径没被约束**。`ranking.py` 把口径做成可执行代码，而不是只写在提示词里。

### 它拦的六类真实翻车

| 翻车 | 表现 | 拦截点 |
|---|---|---|
| 自定义级别 | 用「轴距 ≥ 2800」把官方紧凑型车放进中型榜 | `gate_class`（只认官方二级分类） |
| 车系当 SKU | 拿车系合并销量当纯电销量、拿入门版定义整车 | `gate_power` + `require_trim` |
| 促销价入榜 | 限时价 / 补贴价 / 置换价 / 租电车身价当成入榜价 | `gate_price`（只认官方指导价） |
| 单月定性 | 新车首月、改款清库月被当成「卖不动」 | `trend_sales()` |
| 无证据给高分 | 没有 C-NCAP/C-IASI 成绩却给 8.x 安全分 | `evidence_grade` + 三态 |
| 越界与漏配置 | 模型把池外车型排进榜、整表不写评分配置 | `audit()` |

### 开启方式

榜单 / 横评类请求会自动走 `ranking.py` 的闸门与复核，无需单独启动脚本。
也可把规则写进 `config.json`（默认 `enabled:false`，不影响其他场景）：

```json
"ranking": {
  "enabled": true,
  "gates": {"classes": ["中型车","中型SUV"], "power_main": ["BEV"],
            "price_band": [12.0, 18.0], "require_guide_price": true},
  "trend_sales": {"window": 6, "method": "trimmed_mean",
                  "exclude_flags": ["clearance","launch_first"]},
  "require_trim": true,
  "require_evidence_grade": true
}
```

开启后：① `build_candidate_block()` 会把闸门规则（A–F 六条）拼进候选池提示词，优先级高于模型直觉；② 跑完自动产出 `ranking_audit.md/.json`，并追加进 `final_answer.md`。

### candidates.json 扩展字段（向后兼容，缺字段则跳过闸门检查）

```json
{
  "model": "深蓝L06",
  "aliases": ["深蓝 L06"],
  "cls": "中型车",                                  // 官方二级分类，必填才过级别闸门
  "power": "BEV",
  "price_guide": [11.79, 16.49],                    // 官方指导价区间（万元）
  "price_promo": "补贴价11.39（不计入）",             // 促销口径，只展示
  "trim": {"name": "560 Ultra 激光版", "price": 12.99},  // 评分对象＝带内推荐配置
  "trend_sales": 6500,                               // 趋势月销，由 sales_history 折算
  "sales_history": [
    {"month": "2026-06", "units": 7977},
    {"month": "2026-08", "units": 1867, "flag": "clearance"}
  ],
  "cell_brand": "宁德时代", "cell_multi_source": false,
  "bms_owner": "self", "pack_tech": "CTV",
  "battery_warranty": {"soh_threshold": 70, "lifetime": true, "first_owner_only": true},
  "crash": {"cncap": 92.7, "protocol": "2024", "year": 2025},
  "evidence_status": "A"
}
```

### 电芯 / 电池怎么判（`battery_score()`）

判的不是「品牌排行榜」，而是**体系确定性**四项：

1. **供应商是否确定**：同款多供应商混装要扣 1.3 分——用户无法选批次，一致性不可预期（例：零跑 C10 明确写「国轩高科/亿纬动力/中创新航」）。
2. **BMS 是否自研**：+0.7。热管理与均衡策略的主动权在这里。
3. **Pack 是否一体化**：CTB/CTC/刀片 +0.4。
4. **质保条款**：写了衰减阈值 +0.6；只换不修 +0.3；终身 +0.4；**仅限首任 −0.4**。

基线分：宁德时代 8.6 / 弗迪 8.6 / 中创新航 7.2 / 国轩 7.0 / 亿纬 6.8 / 未披露 6.0。
含义：宁德与弗迪是「体系级」供应商（弗迪＝比亚迪垂直整合，风险与整车绑定），但**品牌不等于单体性能**；同一品牌不同批次的差异，可能大于品牌之间的差异。所以品牌只作基线，混装与质保条款才是可判别的变量。


### 成对比较聚合（`pairwise_rank` / `consensus_from_rankings`）

多份榜单「平均名次」会被极端名次带偏。改成两两胜负再跑 Bradley-Terry（LMArena 同款思路）：

```python
import ranking
r = ranking.consensus_from_rankings([["A","B","C"], ["B","A","C"]])
# r["rank"] -> [("A", 1311.5, 26.5, 1.5), ...]   分数 / 胜 / 负
```

- 不需要先验权重，规避「权重是我拍的」这一质疑；
- 内置拉普拉斯先验（`prior=1.0`），避免全胜/全负时 MLE 发散；
- 平局按各 0.5 胜；输出 Elo 刻度（1000 基准，400/十倍胜率）。
- CLI：`python3 ranking.py --pairwise battles.json`（支持 `[{a,b,winner}]` 或 `[[名次...],...]`）。

**用途**：让 2–3 个辩手各自给一份排序，再用它合成共识 —— 比让裁判「直接拍一个榜」稳，也比加权求和容易解释。

### audit 的边界

只做机械结构检查：池外车型、未写评分配置、促销价入榜、单月销量定性、候选本身不过闸门。**不判断产品好坏、不核对数字真假**——数字真伪交给 grounding（precision）与人工抽查，候选覆盖交给 coverage（recall）。三者都过才算可交付。

单独用：

```bash
python3 ranking.py --selftest
python3 ranking.py --gate  runs/x/candidates.json
python3 ranking.py --audit runs/x/final_answer.md --candidates runs/x/candidates.json
python3 ranking.py --protocol
```

### 量化实测证据（v4.2，leaderboard.py）：证据层级升权

盖得/Consumer Reports 的护城河是**数字化测量**（残粉 0.2g、62dB、粒径分布），不是定性「好用」。`leaderboard.py` 证据层把来源分三级：**量化实测 > 一手 > 二手**——独立来源 + 正文有「数字+单位+测量语境」才算量化实测；有量化实测的维度 A 档门槛降一格（4→3 维），并联动 `evidence_gate`（第一权重维度须有一手及以上证据才进主榜）。`excluded_dims`（一手覆盖太薄的维度）不参与打分，剩余权重重归一化。**无量化实测支撑的维度不得写精确数值对比**（如「残粉少 0.3g」），只能做方向性判断。research.json 契约配套字段：`quant_measured: true|false`、`quant_metrics: {"残粉":"0.2g","噪音":"62dB"}`（见 research-collector/SKILL.md）。

```bash
python3 leaderboard.py --coverage car_ev --candidates cands.json --research research.json
```

## 品类无关排行榜引擎 leaderboard.py（v4.2）

排行榜的通用骨架是固定的：**发现 → 闸门 → 市场验证 → 横评打分 → 审计**。品类差异全部收进 `categories/<id>.json`，换品类只换配置。

```bash
python3 leaderboard.py --list
python3 leaderboard.py --validate car_midsuv_bev
python3 leaderboard.py --slots car_ev            # 每个维度的一手证据源与缺口
python3 leaderboard.py --render car_ev --candidates cands.json --top 10
```

配置里必须写清的六件事：

| 字段 | 作用 | 换品类时是否必须重写 |
|---|---|---|
| `discovery.sources` | 候选从哪来（分级销量榜/类目榜/年度榜单） | **是** |
| `gates` | 准入：级别/类型、动力、价格口径与带 | **是**（字段与 basis 全不同） |
| `sales` | 销量口径与趋势化规则 | **是**（汽车=乘联会零售） |
| `dimensions` | 维度、权重、每维的 `evidence` | 权重可借，evidence 必须重写 |
| `boards` | 是否分榜（汽车分轿车/SUV） | **是** |
| `audit` | 越界/配置/促销价/单月定性检查 | 否（通用） |

`--slots` 是这套引擎最有用的一个命令：它把每个维度的「一手证据源 / 厂商与二手口径 / 缺口」摊开，逼你承认哪些维度其实没证据。实测汽车 7 维里有 3 维（智驾、空间、操控）完全没有一手源——这类缺口必须在榜上标出来，不能藏在评分里。

**注意**：销量榜是「候选发现器 + 市场验证」，不是「产品评价器」。拿分级销量榜当候选来源是对的，拿它的名次当最终排名就错位了。

## 稳健性与用户优先级（robust.py，v4.3）

排行榜最容易挨的一句质疑是「**你的权重是拍的**」。再加辩手、再换模型都消不掉它，
能消掉它的只有两件事：换算法排序不变、换权重排序不变。

### 10 种聚合 × N 套权重

```bash
python3 leaderboard.py --robust car_ev --candidates cands.json --out robust.md
```

纯标准库实现（不用 numpy / pyDecision —— 后者把 OpenAI 与 Google GenAI SDK 列为强制依赖，
即使只跑 AHP 也会装上；本流程只需要 9 个方法，实现成本远低于依赖成本）。

| 方法 | 机制 | 在纯效益矩阵下是否独立 |
|---|---|---|
| SAW | 加权和（线性极大归一） | 基准 |
| WASPAS | 加权和 + 加权积（λ=0.5） | 独立（乘性惩罚低分项） |
| TOPSIS | 距理想解/负理想解 | 独立 |
| VIKOR | 折衷解，最小遗憾（v=0.5） | 独立（关注最差维度） |
| MABAC | 距边界近似域 | 独立 |
| MOORA | 比值系统（向量归一） | 独立 |
| EDAS | 基于平均解的正/负距 | 独立 |
| PROMETHEE II | 成对偏好净流 | 独立 |
| GRA | 灰色关联度 | 独立 |
| SPOTIS | 到固定边界的归一化距离（pyDecision 收录） | 独立，且**抗秩反转**：增删候选不改变已有候选得分 |

COPRAS 未被纳入：它在「全为效益型准则」时退化为加权和，不构成独立检验。

### 稳定性分三层，不能混算

| 层 | 固定什么、变什么 | 回答的问题 |
|---|---|---|
| 方法稳定性 | 固定权重，换 10 种算法 | 矩阵有分辨力吗？还是分差太小导致算法随便排？ |
| 权重稳定性 | 固定算法，换基准/AHP/各滑杆情景 | 结论对「你在意什么」有多敏感？ |
| 联合稳定性 | 两者都变 | 这个位置到底有多硬 |

**Kendall τ 是关键读数**：τ≥0.9 说明名次是产品差异；τ<0.8 说明矩阵分辨力不足，
此时「第 1 名是谁」不能作结论，只能说「这几款同档」。实测同一个引擎下：
汽车轿车榜 τ=0.754（84.8 与 84.5 只差 0.3 分，算法一换就换位）。

### AHP 只作权重来源，不作聚合方法

AHP 是「判断矩阵 → 权重」的方法，与聚合算法正交，所以它进的是权重情景而不是方法列表。
`categories/*.json` 的 `ahp_matrix` 存 1–9 标度判断矩阵，代码用特征向量法求权重，
**并输出一致性比率 CR**：CR≥0.1 直接判定该情景不可采信（判断自相矛盾）。
car_ev 用「家庭安全优先」视角构造（安全 36% vs 基准 18%），CR=0.009。

### 稳健 ≠ 可信（这一条最容易被忽略）

算法在 10 种方法下都稳，只说明「这份评分矩阵算得稳」，**不检验矩阵输入是否可信**。
零交付、无实测的车完全可以 9/9 稳定第一——那只能说明评分是照着参数表打的。
所以 `--robust` 会自动交叉证据等级，输出「稳健但证据薄」清单：
证据等级非 A 的车即使排序稳定，也明确标注「名次不构成推荐」。

### 用户优先级滑杆

```bash
python3 leaderboard.py --render car_ev --candidates cands.json \
  --sliders "省心=90,智驾=20,空间=50,预算=50"
```

滑杆 0–100：50 不动，0 把该组维度权重压到 0，100 翻倍，再整体归一化。
汽车四个滑杆：省心（安全/三电/车机）、智驾（adas）、空间、预算（性价比）。
操控没有对应滑杆，保持基准权重——这是刻意的，因为「操控好」不是所有人都要的。

输出的权重对照表会打印基准 vs 本次，**打分实际使用用户权重**（不是只改显示）。
实测：省心拉到 90，马自达 EZ-6 从第 3 升到第 1（安全 8.9 全带最高），深蓝 L06 退到第 2。
这正是「指导买车」该有的样子：给的是按你偏好的排序，不是客观真理。

### 三榜并列

```bash
python3 leaderboard.py --render car_ev --candidates cands.json --tri
```

| 榜 | 回答什么 | 来源 |
|---|---|---|
| 销量序 | 市场认不认 | 趋势月销（新车看上市以来、清库月剔除） |
| 加权序 | 产品维度综合分 | 配置权重 + 各维评分 |
| BT 共识序 | 10 种算法投票后的共识 | 两两胜负 → Bradley-Terry |

BT 共识序**不用平均名次**（会被极端名次带偏），而是把 10 种方法的排序各自转成两两胜负再聚合。
`销量↔加权` 为负＝卖得好但产品分不出彩；为正＝被销量低估；差值 ≥3 加粗。

### 五层证据栈（`--slots`）

```bash
python3 leaderboard.py --slots car_ev --research research.json
```

配置里的 `evidence_stack` 分五层，每层写明**能支撑什么 / 不能支撑什么 / 独立性 / 来源与位置**；
带 `--research` 时会统计本次来源落在各层的条数，**零条直接标「⚠ 缺层」**。
这样「缺哪一层」在出榜时自动暴露，不靠人记得去查——实测它准确抓出了汽车榜 L1（官方碰撞）为 0 条。

汽车五层：L1 官方碰撞（C-IASI/C-NCAP）→ L2 投诉原始记录（车质网编号）→
L3 平台标准化实测（懂车帝，只看传感器读数不看排名）→ L4 大样本车主口碑（懂车分/车友圈）→
L5 销量与保值（乘联会/保值率）。**缺层意味着对应结论无一手支撑，必须标 evidence_gap，不得用软文补。**


## 四个外部项目的借鉴（v4.4）

不是照搬，是各取一条被验证过的方法。

### 1. pyDecision → 客观赋权（`--weightaudit`）

pyDecision 最有价值的不是它的 70 多种方法，而是它把「比较排序」与「比较权重」当成两个独立功能。
我们只借后者最深的一层：**把权重交给数据自己推一遍**。

```bash
python3 leaderboard.py --weightaudit car_ev --candidates cands.json
```

四种客观赋权（都在 `robust.py` 里，纯标准库）：

| 方法 | 逻辑 | 什么时候用 |
|---|---|---|
| 熵权法 | 离散度越大信息量越大 | 检查「权重是否与数据的区分力匹配」 |
| CRITIC | 标准差 × 与其他准则的冲突性 | 惩罚高度相关的维度（三电和安全常常同向） |
| MEREC | 逐个移除准则看整体变化 | 判断「少了这一维，结论会不会变」 |
| 标准差法 | 只看离散度 | 最朴素的对照 |

输出三张表：逐维权重对照、两组权重的余弦/τ、两套权重算出的排序 τ。
**判读要点**：余弦高但权重排序 τ 低，说明各维权重挤在窄带里，「哪维最重要」的顺序是噪声，
不该把权重表读成优先级排序。这正是本流程 car_ev 的实测结果（余弦 0.978 / 权重 τ 0.45）。

### 2. pyDecision → SPOTIS（第 10 种方法）

SPOTIS 用**固定准则边界**（0–10）而非样本内最优/最劣算距离，所以增删候选不改变已有候选的得分。
自检里放了真实反例：删掉一个候选后 TOPSIS 会出现 A/B 换位，SPOTIS 不变（`selftest` 第 9 项）。
把它加进方法集，等于给「名次是不是被候选池构成带偏的」加了一道检测。

### 3. voltpilot → 单点推荐 + 赞助位分离

```bash
python3 leaderboard.py --recommend car_ev --candidates cands.json --sliders "省心=90,智驾=20"
```

推荐理由不是写出来的，是算出来的：`w × (score − 全带均值)` 即该维对总分的贡献。
Top2 正贡献＝强项，Top2 负贡献＝代价，与亚军的差值分解＝「为什么是它」。
另外两道保险：

- **噪声检查**：首选与亚军差 <1.0 分时，自动标注「落在算法噪声内，实质并列」，
  并打印当期方法间 τ。**不允许用 0.2 分的差当作选型结论。**
- **赞助位分离**（借 voltpilot 的 `ad_sponsors` 做法）：`sponsor_slots` 里的车型若进入前 10，
  必须单独披露并声明不得影响名次；赞助只出现在披露区，不参与排序。

### 4. AutoInfoScraper / spider_dongchedi → 摄取契约（`ingest.py`）

两个爬虫项目的方法论是一致的：**先发现候选、再取详情、中间落表**。
AutoInfoScraper 是 Selenium 出 `car_list.csv` → requests 出 `models_info.csv` 两段式；
spider_dongchedi 是先建表再灌数据，产出评论/口碑。我们借的是这套**表结构契约**，不是爬虫本身：

| 表 | 层 | 作用 | 对应证据层 |
|---|---|---|---|
| `series.csv` | 系列 | 候选发现（series_id / name / cls） | 候选池 |
| `trims.csv` | 配置 | 评分对象（trim_id / 指导价 / 电芯 / 智驾硬件 / 悬架） | 评分输入 |
| `reviews.csv` | 口碑投诉 | 可核投诉编号 + 红旗词命中 | L4 + L2 |

```bash
python3 ingest.py --check series.csv trims.csv reviews.csv
python3 ingest.py --build series.csv trims.csv reviews.csv --band 12,18 --out candidates.json
```

`--check` 拦六类脏数据：缺必填列、主键为空/重复、价格无法解析、配置挂在不存在系列上、
口碑挂在不存在配置上。`--build` 转成引擎的 candidates.json，并按三条通道给证据等级：
可核投诉 ≥2 条 / 投诉 ≥1 且命中结构性红旗 / 口碑 ≥30 条 → B，否则 C。
**注意：爬虫产物最高只能到 B——A 级必须有官方碰撞成绩，这层爬虫拿不到，必须另行补。**

**不做的事**：不内置爬虫。反爬绕过与站点合规不该由排行榜引擎承担；
契约与校验交给引擎，抓取交给专门脚本，责任边界清楚。


## 三档分级（`--tier`）——当分差小于算法噪声时，不要给名次

```bash
python3 leaderboard.py --tier car_ev --candidates cands.json --out tier.md
```

判档不看分数高低，看三件互相独立的事：**算法稳不稳、证据够不够、市场认不认**。

> 判档分与主榜同源已代码化：`leaderboard.with_config_scores()` + `bug_regression.py::t051`（篡改注入即 FAIL），此处不再展开。

| 档 | 判据 | 回答的问题 |
|---|---|---|
| 第一档 | **独立算法家族命中 ≥5/6票** + 全情景命中 ≥60% + 证据 A + 趋势月销 ≥2000 + **跨归一化名次波动 ≤2 位**（v9.7.43） | 能不能直接买（不用取舍） |

**算法家族去重（v9.7.43）**：`robust.METHODS` 10 种 MCDA 算法按实测 Kendall τ≥0.8 聚类成 **6 个独立家族**（加权和系 saw/moora/waspas/spotis/edas、距离 topsis、折衷 vikor、边界 mabac、偏好流 promethee、灰色关联 gra）。第一档命中率按家族计票（每家族1票），不再按10种算法逐票——此前 saw~moora τ=1.0、saw系5种高度相关，MG07 曾"6/10命中"但6票全是同一家族虚高。家族去重后 MG07=33%、007GT=83%、007=100%，更真实反映独立算法支持。分组见 `robust.METHOD_FAMILIES`，回归 `t061` 锁死。

**阈值用票数不用比例（v9.7.43）**：家族数=6 无法整除 80%（实际变成83.3%），故第一档阈值改为**明确票数** `tiering.t1_min_family_hits=5`（6家族至少5票认可），报告文案同步显示"≥5/6票"，消除"名义80%、实际83%"的语义漂移。配置写 `"ratio"` 可回退按比例（旧榜兼容）。

**第二档强推荐 + 主榜金标（v9.7.50/52/53）**：第一档是"稳压群雄、不用取舍"的严选，不放宽（曾有人质疑 Model 3 稳稳第5为何不进一档——稳定第5≠稳压第1）。真正问题是别让用户误以为"只有T1那几款能买"：第二档加**强推荐**标记，条件=有权威碰撞实锤+总分≥80+无硬风险+(家族命中≥0.5 **或** 连续名次稳定：平均名次≤6且区间跨度≤5)，让"稳稳第5"的 Model 3 也被标出；`strong_pick_reasons` 导出 family/steady 供分情况说明。展示：三档卡片区绿标「强推荐」+ **打分主榜档位列金标「强推」**（`.strong-main`；v9.7.53 从车名列移到档位列，hover 讲清"为何强推+为何未进一档"，强推车不再叠加"为何未进一档"标记避免语义打架），两处共同构成"可优先看清单"。回归 `t066`（判定+叙事）、`t067`（金标在档位列、车名不重复、hover双重理由、非强推不误标）锁死。

**证据文本一致性门禁（v9.7.43）**：`evidence_consistency.py` 检查 `score_evidence.safety` 文本不得与 `safety_basis`/`scores` 矛盾——防"分数改了证据说明没同步"（007GT 曾分数8.8/basis=euro_ncap，文本却还写"无官方碰撞成绩"）。三条规则：文本说无成绩但有权威basis / 文本说有成绩但basis空 / 文本主体系与basis不符（佐证体系不算）。出榜拦截，回归 `t063` 锁死。

**碰撞体系单一真相源（v9.7.44）**：`crash_systems.py` 定义全球 **12 个权威碰撞体系**（C-NCAP/C-IASI/Euro NCAP/ANCAP/IIHS/NHTSA-NCAP/JNCAP/KNCAP/ASEAN NCAP/Latin NCAP/Bharat NCAP/Global NCAP）的 code/中文名/别名/家族/权威性。此前这些定义散落5处（映射表/徽标/证据门禁/安全门禁/leaderboard），每加一个体系改5处→漏掉 Model3 的 Euro NCAP。现全链路 import 它，加新体系只改这一个文件。`normalize()` 做别名归一（E-NCAP/Euro NCAP/euro_ncap→同一 code），防不同写法漏判。`official_safety_scores.json` 只管"各体系如何映射到0-10分"（NCAP家族星级共用一套、C-IASI等级制/IIHS奖项制各自映射）。回归 `t064` 锁死12体系+别名+全链路引用。

**连续名次补二值命中盲区 + 产品力≠市场热度口径（v9.7.48）**：用户质疑「Model3 全球热销但家族命中0%，是不是算法不准/太学术」。实测发现 Model3 总分87.2全场第4、8维全优，10算法稳定排第5（SAW 0.943 vs 第4名深蓝L06 0.952，仅差0.009）——**不是不稳，是"稳稳第5"被"进前3"二值截断埋没**（稳健性表此前还直接剔除零命中车）。业内（DecisionMind/Sałabun/NCBI rank aggregation）：①排名相关性≠正确性，算法高度相关可能只共享偏见；②top-k二值截断会因cutoff误导，差0.009和差9分算成一样。修复：`robust.per_alt` 加 `rank_mean`/`rank_span`（连续名次），稳健性表加"平均名次"列且不再剔除零命中车；pipeline→summary→页面展示平均名次TOP5 + 口径边界框。报告写明：本榜8维衡量**产品力非市场热度**，品牌/超充网络/保值/售后未单列计分，所以「产品力第5但销量第一」不是算法错也不是市场错，是二者回答的问题不同。**不改T1门槛、不加市场维度**（用户选：透明披露比硬塞维度诚实）。回归 `t065` 锁死。
| 第二档 | 无第三档风险，但未达第一档 | 要不要按偏好取舍 |
| 第三档 | 证据 C / 无交付 / 月销 <500 / 人工标注硬伤 | 现在该不该看它 |

**证据 A 的认定（v9.7.43 修正）**：以**是否有权威碰撞成绩**（`safety_basis` ∈ C-NCAP/C-IASI/Euro NCAP/ANCAP/IIHS）为准，**不看人工散落的 `evidence_status`**。此前 007GT 有 Euro NCAP 五星（碰撞保护93%同期第一）、命中率全场最高，却因人工标 B 被挡在 T1，导致 T1 全空、失去推荐意义。修后有碰撞实锤+高命中的车可进 T1；非国内体系（Euro NCAP/IIHS）只提示含金量、**不阻断**（符合"提示级不判劣"纪律）。其他 T1 门槛（命中率/月销/波动）不放水。`bug_regression.py::t056` 锁死，删碰撞实锤即出局。

阈值全部写在 `categories/<id>.json → tiering`，改口径不必改代码。

**归一化敏感性判据（v9.7.41，借 scikit-criteria 方法学空间思想）**：第一档要求「换算法、换权重都靠前」，
而归一化方式也是「算法选择」的一种（`robust.normalization_audit()` 的 5 种方式 linear/minmax/vector/zscore/sum）。
若某车换个等价归一化名次就跳 >2 位（`tiering.t1_max_norm_swing` 可配），说明它进前三的成绩落在算法精度噪声里，
不满足"稳"，**不进第一档**（降为第二档并披露"跨 5 种归一化名次 X–Y"）。
关键纪律：名次不稳是**算法精度问题，不是产品硬伤**——绝不因此进第三档（与「证据 C 不判劣」同理）。
实测 16 款扩展榜：τ 均值 0.920，小鹏MONA M03 / 奔驰CLA新能源 波动 3 位（2–5 名）被拦在 T2，档位本身未误伤。
可用 `tiering.norm_audit_enabled=false` 关闭（老榜样本过少时）。

**第二档必须再拆成两半**，否则会变成垃圾桶：
- 有偏好触发点——某套权重下能进前三，把优先级输入滑杆它就会上浮
- 无偏好触发点——任何单一优先级都推不进前三；没有硬伤，但也没有一项强到能当理由
（后者买它通常是因为品牌、渠道、保值、售后，不是产品力胜出。这一点必须写明，否则读者会以为它被否定。）

**第一档为空是合法结果**，但不能只写「无」。要输出「最接近的几款 + 卡在哪一条」：
实测 SUV 段第一档为空——命中 97% 的 T6 卡在证据 B，命中 98% 的 MONA L05 卡在证据 C 与零交付。
结论是「这个细分里算法稳、证据足、卖得动还没落在同一台车上」，比「无」有信息量得多。

每款给出「相对强项」：`w × (score − 池内均值)` 最大的那一维。
负值一律显示「无相对强项」，不要挑个最不差的当强项。


## 取数链：AKShare + OpenCLI（v4.6）

证据栈靠人工搜是走不远的。两条已实测可行的自动化取数链，分别补「大盘」和「车系」两层。

### 1. AKShare → 乘联会大盘（`fetch_sales.py`）

```bash
python -m pip install akshare -i https://pypi.org/simple   # 清华源可能取不到，用官方源
python3 fetch_sales.py --digest --month 10
python3 fetch_sales.py --out market.json
```

`akshare` 有 6 个 `car_*` 接口，**全部是厂商/大类/级别聚合，没有任何车型级销量接口**：

| 接口 | 给什么 |
|---|---|
| `car_market_total_cpca` | 狭义/广义乘用车 产量·批发·零售·出口（月度，含去年同期） |
| `car_market_cate_cpca` | 轿车 / SUV / MPV 分大类零售·批发 |
| `car_market_segment_cpca` | A00/A0/A/B/C 级别结构占比（**B 级占比 = 中型车细分市场的分量**） |
| `car_market_fuel_cpca` | 新能源细分市场（注意：`整体市场` 返回的是**新能源**，不是燃油） |
| `car_market_man_rank_cpca` | 厂商排名（单月/累计，前 10） |
| `car_market_country_cpca` | 分国别份额 |

实测能复现报告口径：2026-10 狭义乘用车零售 164.8 万辆（同比 −26.8%）、轿车 −38.2%、燃油（推算）−44.9%、新能源渗透率 67.6%。
**这三项与我此前人工核过的数字一致（差 ≤0.1pt）**，说明「10 月是价格战月」不是拍脑袋。

用途定位：L5 只做**背景与校验**，不做候选评分。要某款车卖了多少台，AKShare 给不了，得用乘联会明细表或上险量。

### 2. OpenCLI → 汽车之家车系字段（`fetch_specs.py`）

```bash
npm install -g @jackwener/opencli
python3 fetch_specs.py --brands 零跑 --limit 6 --scores
python3 fetch_specs.py --series 8511 8312 6139
```

`opencli autohome brand/score` 标称 `Browser: no`——**无登录、无浏览器扩展即可取数**，实测通过。能拿到的字段正好补最缺的几层：

| 字段 | 补哪一层 | 备注 |
|---|---|---|
| `level` | 级别闸门 | 官方二级分类（中型车/中型SUV），不用再猜轴距 |
| `guide_price` | 价格闸门 | 厂商指导价，天然排除限时价/租电价 |
| `overall` + 8 维 | L4 大样本口碑 | 空间/驾驶/续航/外观/内饰/性价比/智能化 |
| `pph 每百车故障` | 质量量化 | 车质网给不了的指标 |
| `review_users` | 样本量 | **PPH 必须结合它看** |
| `competitors` | 对照组 | 同级车与分数，天然竞品基准 |

**硬规则（写进代码）**：`PPH_MIN_SAMPLE = 30`。样本 4 条的 PPH = 0 不是「零故障」是「没抽到」。
实测零跑 C10 样本 120 条、PPH **170**，可引用；零跑 A10 样本 24 条 PPH 0，判为不可引用。
这批 2026 新车里大多数样本量只有 0–25 条，所以 **PPH 目前对新车基本失效**——这一点必须写在榜上。

### OpenCLI 的能力边界（实测）

| 目标 | 结果 |
|---|---|
| `autohome brand / score` | ✓ 免登录、免扩展，字段可用 |
| `dongchedi search / specs / series / score / koubei` | ✗ 返回 `returned no __NEXT_DATA__`（反爬或页面改版），headless 取不到 |
| `hackernews` 等公开 API | ✓ 免扩展 |

懂车帝要拿到数据必须挂浏览器扩展（复用登录态）。**本流程不代做这件事**：
该工具的设计目标包含复用登录态与反检测，用于批量抓取商业站点违反其条款、有封 IP/封号风险；
而且它给不了我们真正缺的 L1（碰撞成绩在 C-IASI 官网，不是登录后可见的数据）。
要补懂车帝的实测数据，用人工看榜 + 记录具体数值，比自动化更稳且合规。

### 已知数据陷阱

- **同一站点内部价格不一致**：零跑 C10 在 `autohome brand` 显示 12.28–14.28 万，
  在 `autohome score` 显示 12.58–14.28 万。抓下来必须标「两个口径」，不能挑一个当准。
- **`autohome brand` 不含级别**，级别只能从 `score` 取；只跑 brand 会让 `cls` 全空，闸门失效。
- **品牌名解析不全**：深蓝、极狐、吉利银河作为品牌名查不到（子品牌），要改用 series_id 或父品牌。
- **Windows 上 npm 全局装的是 `opencli.CMD`**，`subprocess` 需经 `COMSPEC` 转一层才能调用。


### 3. 级别与指导价对齐（`align_specs.py`）

候选池的 `cls`/`price` 若来自人工搜索，必须先与官方字段对齐再出榜。

```bash
python3 align_specs.py                      # 输出 alignment_report.md + candidates_v5_aligned.json
python3 align_specs.py --map manual.json    # 目录解析不到时手工给 series_id
python3 align_specs.py --apply-price        # 用官方车系价覆盖 price（默认不覆盖）
```

**级别可以直接换，价格不能直接换。** 原因：`autohome score` 的 `guide_price` 是**车系级**，
同一车系往往同时含插混/增程版本——海豹06EV 的纯电起价 10.98 万，车系「海豹06」起价是 9.68 万。
直接覆盖会把纯电价换成含插混价。故默认并列保存 `price_official`，主字段保留纯电口径，
差异在报告里逐条列出，由人用厂家配置表裁决。

**实测（car_ev 26 款）**：级别对齐 11 款、**冲突 0 处**（等于交叉验证原判定全对）；
价格下限一致 3 款、有差异 3 款（最大 −2.60 万）、口径存疑 5 款；PPH 可引用 6 款。
三档分级结果与对齐前**完全一致**——说明原 cls 没错，错的是价格精度。

**⚠ 目录接口不稳定（踩了两次）**：`autohome brand <品牌|A-Z>` 每次返回的 120 条窗口会变，
同一字母十分钟内两次调用可能给出不同集合，深蓝、银河这类会时有时无。因此：
- 品牌名精确命中（比亚迪/大众/马自达/零跑/小鹏/长安）可复现，优先走这条路；
- 字母目录只当兜底，**结果不可复现**，不能作为唯一依据；
- 解析不到的一律 `unresolved` 且保留原值，用 `--map` 手工给 `series_id` 兜底。

**匹配四道闸（都是踩出来的）**：
① 归一化不剥「新能源」（剥了「秦新能源」会变「秦」，错配到「秦MAX」）；
② 包含匹配要求长度比 ≥0.55（否则「风云A9」配到「风云」、「ID.AURA T6」配到「大众ID.」）；
③ 排除「海外/进口」版（否则「丰田bZ3」配到「丰田bZ3(海外)」）；
④ 我方带 EV/纯电、车系不带 → 标 `powertrain_ambiguous`，级别照收、价格不覆盖。


## 为什么出榜流程不含 LLM/辩论（v4.9）

同一个题目（12–18 万纯电中型车）实跑 5 轮双辩手 + 裁判，结论是：**辩论对出榜没有正贡献，还有三处硬伤。**

| 硬伤 | 具体表现 |
|---|---|
| 越界 | 裁判把候选池外的「零跑C01」排进前十；又以「口径存疑」剔除了本在池内的海豹06EV |
| 无法裁决 | 辩手没有检索权。两套销量口径矛盾时，只能互不相让，永远裁决不了 |
| 不可复现 | 同一问题重跑，名次会变，且无法定位是哪一轮引入的 |

辩论真正提供的东西只有一样：**分歧清单**。而分歧清单的每一项都能由数据机械算出来。

### 替代方案：三个纯函数

| 原来由辩论做 | 现在由谁做 | 输出 |
|---|---|---|
| 挑反例、指出排序不稳 | `robust.run_robust()` | 10 种算法 × N 套权重的命中率、τ 矩阵、有效独立方法数 |
| 质疑「权重是拍的」 | `weight_audit()` | 主观 vs 熵权/CRITIC/MEREC，两套排序的 τ |
| 找口径冲突、证据不足 | `review_report()` | 六类反对意见，分阻断/边界/提示三级 |

`--review` 是新增的确定性质证入口，替代裁判：

```bash
python3 leaderboard.py --review car_ev --candidates cands.json
```

它输出四段，**每条都带具体数字，不写形容词**：

- 🔴 **阻断级**：硬约束被违反（PHEV 混入、级别冲突）——必须修
- 🟠 **结论边界**：分差 <1 分、τ<0.8、权重情景改变前三——修不了，但必须写进结论正文
- 🟡 **提示级**：证据 C、PPH 样本不足、销量未拆分
- ⚪ **说明级**：促销价口径

**关键区分**：「分差小于噪声」不是缺陷，是结论的边界。它不该被归为「待修问题」，
而应直接改写结论——从「第 1 名是 X」改成「X 与 Y 同档」。

### 一条命令跑完整链（`pipeline.py`）

```bash
python3 pipeline.py --category car_ev --candidates cands.json --out runs/x
python3 pipeline.py --category car_ev --candidates cands.json --sliders "省心=90"
```

链路：**取数 → 闸门 → 打分 → 稳健性 → 三档 → 审查 → 合成报告**，产出 `report.md` + `summary.json` + **`榜单.html`**（可视化页，默认自动生成，`--no-html` 可关；`--as-of 202610` 标注数据月）。
全程无模型调用，同一输入必得同一输出。

### 榜单 HTML 可视化（v8.3.5 起内置）
此前只有 `ice_board.py` / `ev_battery_board.py` 自带 HTML，主榜链路只出 Markdown；
那些漂亮的分段榜页面是各 run 目录的一次性 `build_*.py` 产物、没进发布包。
v8.3.5 起 `render_board_html.py` 把渲染能力固化进包，`pipeline.py` 与 `board_v2.py` 出榜时自动生成 `榜单.html`：
主榜（事实参考列不计分）+ 三档分级 + 价位段子榜 + 分段汇总总榜 + 纯产品力辅助榜（`rank_delta`），一张页看全。

```bash
# 出榜后单独重渲染（换个标题/补上数据月）
python3 render_board_html.py --data runs/x/board_v2_data.json --summary runs/x/summary.json \
    --out runs/x/榜单.html --title "中型纯电轿车 12-18万" --as-of 202610
python3 render_board_html.py --selftest   # 结构自检
```

渲染纪律与榜单一致：事实列只展示不排序、分段/产品力榜复用主榜分数、无模型调用。
`board_v2.py --no-html` / `pipeline.py --no-html` 可关闭自动生成。

辩论引擎已于 2026-11 整体移除（orchestrator/pairwise/baseline/mcp_server/run.* 均删除）。非数据型争议（如维度取舍）改用 notes_tool 的检索沉淀 + 人工决策。

## 月度自动化（monthly.py）

```bash
python3 monthly.py                    # 探测月份 → 全链路 → 归档
python3 monthly.py --dry-run          # 只看会跑哪个月、写到哪
python3 monthly.py --force            # 同月重跑（覆盖该月目录）
python3 monthly.py --skip-align       # 跳过汽车之家对齐（最慢、且覆盖有限）
```

链路：探测月份 → 乘联会大盘 → 懂车帝逐月销量（6 个月中位数）→ 汽车之家级别/价格对齐 → pipeline → INDEX + 与上月对比。
实测端到端 **约 1 分钟**，全程无模型调用。

### 三条设计决定

| 决定 | 原因 |
|---|---|
| **月份要探测，不能硬编码** | 乘联会与懂车帝有滞后，遇长假会缺月。探测失败往前回退，绝不拿空数据算出一份空榜 |
| **销量取"上个月"，月初未出取"上上个月"** | 排榜销量默认口径 = 上一个自然月；若当前是月初、上月销量尚未发布，则取上上个月（**上上个月的数据一定已发布**，故最多探测这 2 个月即可，见 `monthly.probe_month()`）。**不拿当月未完整数据出榜**，也不硬编码某个历史月份 |

**⛔ 销量月份时效铁律（2026-11-20 用户强制）**：
- 提到"销量"一律是**最近一个已发布完整月份**：默认上个月；月初（上月数据未出）取上上个月；
  探测回退由 `monthly.py::probe_month()` 完成（**只探测上个月、上上个月两个月**——上上个月数据一定已发布，不需要再往前），出榜报告必须写明**销量口径月份**。
- `--intake --month` 不写死历史值：`master_pool.py` 支持 `--month auto`（走探测），提问出榜默认用它；
  旧硬编码 `202610` 仅作离线复现示例，不代表"当前数据月"。
| **候选池是复制，不是发现** | 自动发现新车需要判断官方二级分类与主力动力类型，目前没有可信自动源。候选池是人工维护的基准文件，月度只刷新销量/级别/价格。新增车型必须人工加进 `baseline_car_ev.json` |
| **历史目录永不覆盖** | 每月一个 `<YYYYMM>/` 子目录，INDEX.md 存在即跳过（除非 `--force`）。归档可回溯，能算出档位变化 |

### 一个必须知道的坑：懂车帝动力细分榜漏车系

`new_energy_type` 的纯电/插混/增程三个榜**只收「独立动力车系」**——即厂家把动力写进车系名的
（`MG 07 EV` / `MG 07 PHEV`、`海豹06EV` / `海豹06DM`）。

**一车多动力的车系（深蓝L06、零跑C10/C11、EZ-6/EZ-60、启源Q06、小鹏MONA L03/L05、
极狐阿尔法T5/T7）在三个细分榜里一个都不出现，只在「全部」榜里存在。**

第一次实现只抓 `ne=1/2`，结果 13 款静默匹配不到、`trend_sales` 停在旧值——**表面上跑成功，
实际拿旧数据冒充新月度**。现在第三个桶 `ne=""` 兜底，并把这类标记为
`sales_scope = series_total`：**车系合计是纯电销量的上界（含同车系插混/增程），
榜上一律写 `≤X（车系合计）`，不能读成纯电值**。

实测 2026-10 的构成：13 款纯电单独可采、11 款只有车系合计、1 款（ID.ERA 5S）判定插混移出、
1 款（小鹏MONA L05）未交付无数据。

### 定时任务

每月 15 日 09:00 自动执行（automation id `940cbefe`）。汇报要求写在任务 prompt 里：
数据月与回退、两榜档位分布、审查结论、落榜车型与原因、销量口径统计、与上月变化、
本期未自动完成的部分。失败时读 `run.log` 如实报告，**禁止用旧数据拼榜单**。


## 多榜口径与生命周期（v5.1）

### 一份候选池，四张榜

同一批候选按「官方二级分类 + 主销动力」分榜，**每个榜有自己的 gates**（价格带上限不同）：

```json
"boards": [
  {"label":"中型纯电轿车（≤16万）","match":{"cls":"中型车","power":"BEV"},
   "gates":{"classes":["中型车"],"power_main":["BEV"],"price_band":[0,16],"price_basis":"trim"}},
  ...
]
```

`pipeline.py` 的顺序是**先分榜再闸门**，不是先闸门再分榜——否则价格带只能全局一刀切，
16 万和 18 万两个口径无法共存。

**级别匹配用子串，必须写完整级别**：`"中型车" in "中大型车"` 为 False，所以两榜不会互相污染；
但若写成 `"车"` 这种过短关键词就会全部命中。

### `price_basis: "trim"`：预算内买得到才算入榜

默认的价格判定是「车系任一价格落在带内」，这会让「推荐配置 16.09 万、车系 14.59 万起」的车
混进 16 万榜——读者按推荐配置买不到。`price_basis="trim"` 改为以**带内推荐配置的指导价**为准：

- trim 价 ≤ 上限 → 通过
- trim 价超上限但车系起价在带内 → 通过，但标注「需选低配」，top_table 里显示 `⚠超16万，需选低配`
- 全系都超 → `price_out`

### 生命周期：把「销量下滑」拆成三种原因

| 状态 | 含义 | 对销量数据的处理 |
|---|---|---|
| `discontinued` | 已停产 | **闸门直接落榜**（`lifecycle_out`）。不是排名靠后，是已经不能买 |
| `facelift_pending` / `clearance` | 改款在即、清库 | 低销量**不作为**竞争力下降证据；不阻断第一档，但必须写明原因 |
| `new_launch` | 新车爬坡 | 同上，但建议等 3–6 个月看稳态 |
| `active` | 在售 | 正常判定 |

停产车必须走闸门而不是留在池里——留在池里会让 `review_report` 把整榜判成「不可交付」，
正确做法是落榜并写明停产日期与替代车型。

实测这一条改变了结构：**秦L EV 2026-07 已停产**（被秦 MAX 取代，销量半年从 3,834 跌到 552），
若不判生命周期，它会被当成「卖不动」而扣分；实际上它是**退出过程**。
**极狐阿尔法S5** 2027 款 11-16 上市（预售 12.18–14.48 万，增 192 线激光雷达 + 5C 超充），
现款销量下滑是**清库**，等新款更划算。

### `top_table()`：名次与同档组并存

用户要「前十」，而 τ<0.9 时逐个名次是假精度。解法是两个视图并列：

- **加权排名**：给出名次，但相邻分差 <1 分合并为同一「同档组」
- **三档分级**：能不能买

两者必须显式区分开，否则读者会把「同档组第 1 组」误当成「第一档可推荐」——
而 C 级证据的车完全可能排在加权第 1（参数表好看、但没有碰撞成绩也没有实测）。


## 防错四件套（v5.2）：漏车、误判周期、拍分、拍阈值

这四个脚本解决的都是「不报错但会错」的问题——它们不会让程序崩，只会让结论悄悄偏掉。

### 1 `discover.py` — 候选发现（防漏车）

```bash
python3 discover.py --candidates runs/x/candidates_trend.json --out discover.md
```

拉懂车帝四口径逐月全量 → 按「价格 9–18 万 + 有纯电供给 + 近 3 月中位销量 ≥1000」筛 →
与现有池做差集 → 输出两张表：**确认纯电的池外车系** 与 **动力待确认的池外车系**。

为什么必须分开两张表：「只在全部榜出现」这一层混着大量燃油车（朗逸、凯美瑞、CR-V），
门槛不单独抬高，清单会被它们淹掉（实测 159 条 → 分表后 25 + 32 条）。

**级别列刻意留空**：官方二级分类没有可批量调用的接口，自动猜会重演「用轴距自定义」的错误。
它只负责找出来，判定仍由人做。

实例：这个脚本上线第一次就抓出 **汉EV（15.78 万起，1,616 台）与红旗 E-QM5（12.18 万起，1,273 台）
都是中大型车却没在池里**——和极狐 T7 同一类漏车。

### 2 `lifecycle_detect.py` — 变点检测（防误判周期）

```bash
python3 lifecycle_detect.py --candidates runs/x/candidates_trend.json --out detect.md
```

二分段最优分割（O(n²)，n≤12）+ 形状判据 → `collapse?` / `cliff?` / `clearance?` /
`rebound` / `ramp_up` / `stable`，再与人工标注对照，冲突处提示核查。

**核心边界：`collapse?` 只表示「销量崩塌」，不表示「停产」。**
实测同样是跌到峰值 12%–14%，秦L 是停产，极狐S5 是清库——区别不在数据里，在新闻里。
所以它是「提醒你去查」，不是「替你下结论」；命名用 collapse 而不用 discontinued 就是为了不越界。

### 3 `spec_score.py` — 配置驱动打分（防拍分）

```bash
python3 spec_score.py --specs specs.json --candidates cands.json --out spec_compare.md
```

每维 = 基线 + 若干加减项（激光雷达 +1.6、800V +1.0、10–80% ≤12min +1.4、轴距 ≥3000 +1.6…），
逐条可复算。输出「配置分 vs 人工分」并列，差 ≥0.5 的逐条给出依据。

**它最重要的产出不是分数，是「维度有效性检查」**：某一维若在本榜是常数，
它的权重实际失效。实测中大型车 safety 全部落在 6.3（标准差 0.00），
因为**全榜没有一台有官方碰撞成绩**——18% 的权重被平均分给所有人，等于没有权重。

反过来更值得警惕：人工分在这一维给出了 7.2–7.8 的差异（标准差 0.36–0.44），
看起来有区分度，实际是**没有依据的差异化**——没人有成绩，凭什么差 0.6 分。
配置分诚实地全给基线，这里人工分是错的。

### 4 `warehouse.py` — 数据仓库（防「只能出一期榜」）

```bash
python3 warehouse.py --build --candidates cands.json --db car_ev.db
python3 warehouse.py --rank --db car_ev.db --cls 中大型SUV --band 18
python3 warehouse.py --reconcile --db car_ev.db --candidates cands.json
python3 warehouse.py --trend --db car_ev.db
```

六张表：`dim_series` / `dim_weight` / `fact_sales` / `fact_price` / `fact_score` / `lifecycle_event`。
出榜变成一条 SQL（级别 + 动力 + 价格 + 停产四闸门都在 WHERE 里），回测变成 JOIN。

**存储引擎用 sqlite3 而不是 DuckDB**：`pip install duckdb` 要下 15.4MB，实测两轮安装
（各 5–9 分钟）都没完成；而数据量是 39 款 × 6 月 ≈ 1,500 行，sqlite 完全够用。
真要接全国上险量再换引擎——SQL 已经写好，换引擎只改连接串。

`--reconcile` 是这套仓的保险丝：SQL 与 Python 两条路径算同一个加权分，
差 >0.05 就是有一边错了。它当场抓出 SQL 漏算 `adjust`（人工加减分）的 bug。

### 5 `bootstrap_rank_ci()` — 名次置信区间（防拍阈值）

原来用「相邻分差 <1 分」判同档，这个 1 分是拍的。现在给评分矩阵加 ±0.5 分扰动、
重排 600 次，算每个候选的名次 95% 区间；区间有公共交集才算同档。

**必须用「组内公共交集」而不是「相邻两两重叠」**：两两重叠有传递性陷阱，
A 挨着 B、B 挨着 C，会把 10 款串成一组（实测会全并成 1 组）。要求整组共享非空交集，
等价于「存在一个名次，组内每台车都可能占它」。


## 入池规则与安全数据源（v5.4）

### `admit.py` — 入池是一条规则，不是一次判断

```bash
python3 discover.py --candidates runs/x/candidates.json --json discover.json
python3 admit.py --discover discover.json          # 自动判定入池 / 拒绝
python3 admit.py --candidates runs/x/candidates.json --check   # 复核现有池
```

五条规则，任一不过即拒，理由码可回溯：

| 规则 | 判定 | 拒绝码 |
|---|---|---|
| R1 级别 | 官方二级分类 ∈ 四类之一，来源 `levels.json` 缓存 | `level_unknown` / `class_out` |
| R2 动力 | 必须有纯电供给 | `power_out` |
| R3 价格 | 带内最低配 ≤ 16 万（中型）/ 18 万（中大型） | `price_unknown` / `price_out` |
| R4 销量 | 近 3 月中位 ≥ 300 | `sales_low` |
| R5 周期 | 非 discontinued | `lifecycle_out` |

**级别查不到就拒绝，不猜。** 这是硬约束——按轴距推定级别正是上一版把深蓝 S05
放进中型榜的原因。`levels.json` 是半自动累积的缓存，查一款补一款，不阻塞流程。

规则外两类标注（不参与判定，跟着车走）：`fleet_risk`（可能大量流向网约车，如红旗 E-QM5、
比亚迪 e7）、`price_promo`（只有促销价）。

实测：discover 出 25 条 → **入池 5 款、拒绝 20 款**，拒绝的全是 `class_out`
（海豚-小型车、铂智3X/零跑B10/海狮05EV-紧凑型SUV）。全程无人工。

### `sync_cncap.py` + `cncap_scores.json` — 安全维的数据源到底能到哪

**调研结论（花了四轮探测）：**

| 数据源 | 能拿到什么 | 障碍 |
|---|---|---|
| C-NCAP 官网 `www.c-ncap.org.cn` | 综合得分率 + 三个分项 | v5.9 起首页 swiper **服务端渲染**可自动解析最新批次（`fetch_cncap.py`）；历史批次的分页查询走前端，未强行逆向 |
| C-IASI 官网 `www.ciasi.org.cn` | 五个分指数评级 | **v6.3 更新**：列表页表单公开调用 `GET /get_products_list.html`，返回 2018 年至今 **189 条全量评级表**；详情页给年份/规程/具体配置。但等级用数字图标、官网图例用 G/A/M/P 字母图、无文字对照，故不解码 |
| 公众号《C-NCAP测评结果数据》 | 42 款完整表（2024 至今） | 需要人工汇总，不是接口 |
| 媒体报道 | 单款成绩（含分项） | 只能逐个搜 |

最终累积 `cncap_scores.json` **57 款**，池内命中 **9 款**。
上面「无公开接口 / 只能半年人工汇总」是 v5.x 的旧结论，**v6.3 已被 C-IASI 的公开
全量成绩表推翻**（见 `ice_crash.py`）；余下的硬边界是 C-NCAP 历史批次的分页查询
与 C-IASI 等级图标无官方文字对照，这两件事仍不靠猜来补。

**评分原则修正（重要）**：没成绩 ≠ 不合格。有成绩的按得分率映射
（80%→7.0、90%→8.55、95%→9.33，斜率按「五星 83% / 五星+ 92%」这组公开门槛标定）；
**没成绩的不惩罚**，取同榜有成绩车型的中位数插补，只把 `safety_confidence` 标 `low`。
否则会变成「谁没被测谁吃亏」，而没被测往往是上市晚、销量小。

同榜有成绩车型 <3 时回退全池中位——否则「榜里只有一款有成绩」会让其余车全部被插补成那款的分
（中大型 SUV 榜只有 NX8 一款有成绩，踩过这个坑）。

**实测修正了 6 处人工分**，其中偏差最大的是：丰田 bZ5 人工 9.0 → 实测 86.7% 对应 8.0；
日产 NX8 人工 7.4 → 实测 92.2% 对应 8.9。人工看参数猜安全，偏差可以到 1.5 分。

### `sync_cell_brand.py` — 电芯核验表回填候选池（v6.x，2026-11-18）

**踩过的坑**：`cell_facts.json`（2026-11-16 核验表，37 款）note 明写「本表只补事实，
不改候选池快照」，结果 baseline/v3/v4 候选池的 `cell_brand` 长期停在 null。
39 款候选里有 **16 款**池内为空、事实库却有明确电芯（含丰田 bZ5 的弗迪刀片、
大众ID.AURA T6 的宁德时代、秦MAX EV 的弗迪二代刀片）。懂车帝/汽车之家/易车
三源都写弗迪，事实库 11-16 就核验入库，但快照一直没同步——用户当场指出才发现。

**为什么没被发现**：主链路 `score_rows()` 读预填 `scores`，不读 `cell_brand`，
所以打分结果没错（这些车的人工三电分本就按一线电芯给了，均分 8.2–8.7）；
但配置级比较榜 `spec_score.score_powertrain()` **读** `cell_brand`，会因此漏掉
一线电芯 +0.7。元数据不一致在打分榜里潜伏，到比较榜才暴露。

```bash
python3 sync_cell_brand.py --check cands.json                 # 只体检，报 MISSING/CONFLICT
python3 sync_cell_brand.py --apply cands.json                 # 回填空值+写来源，自动 .bak-cell
python3 sync_cell_brand.py --check cands.json --json audit.json
```

**规则**：单一事实源 = `cell_facts.json`。池空+事实有值=MISSING→回填并写
`cell_brand_src`（file/verified/source_url/tier）；两边都有值但不同=CONFLICT→
**只报告不自动覆盖**（如「上汽时代」vs「上汽时代(宁德合资)」，需人工判）。
**绝不改 scores/adjust**——回填后重跑 pipeline 报告逐字一致（39 款分数零改动）。
生成月度候选池后应先跑 `--check`，把 MISSING 清零再出榜。

**结果**：中型 SUV 榜 safety 恢复区分度（sd 0.26，8.0–9.0）；
其余三个榜仍落在 8.7（sd 0.00–0.07）——**这几个榜的 safety 权重实际失效，报告里会自动标出来。**
这不是打分规则的问题，是这些车确实没有第三方验证。

### `sync_to_repo.py` — skill 代码同步到 GitHub 仓库（强制流程，2026-11-19）

**双轨风险**：skill 实际运行目录 `~/.workbuddy/skills/omni-debate` 与 GitHub 发布副本
（`WorkBuddy/<session>/omni-debate-github`，origin=`Car-recommendation.git`）是两套目录。
改了 skill 代码却没同步，改动只活在 skill 本地，永远上不了 GitHub。
**用户明确要求：每次修改 skill 代码后，必须同步到 omni-debate 仓库并提交。**

作者本地维护用（**该脚本不随 skill 发布**，含本机仓库路径，故不在包内）：
`sync_to_repo.py --check` 先体检列出将同步哪些文件（只读），
`sync_to_repo.py --apply` 执行同步（白名单复制 + baseline 仓库端回填），
然后进仓库 `git add -A && git commit && git push`。
安装本 skill 的用户无需关心这一步——发布包里已经同步好了。

**同步规则**：白名单 = 仓库已有 `*.py`/`categories/*.json`/根 `*.md`（以 skill 为准）
+ 新增代码（quality_score/sync_cell_brand/sync_to_repo/car_ev_1218_quality.json）。
内容相同（仅行尾符差异）跳过；**仓库有、skill 无的文件不动**（防丢仓库独有内容，如 README）。
`baseline_car_ev.json` 不整文件覆盖，调 sync_cell_brand 在仓库端回填（保持 indent=2，避免 2400 行重排）。
`runs/` 和 `cache/` 由 .gitignore 排除，绝不入库。

**踩过的坑**：GitHub 推送常遇间歇性断连（Connection reset / 21s 超时）；环境变量里有
`HTTPS_PROXY=127.0.0.1:60770`，时通时断。推送失败时重试即可，不是代码问题。

**新增文件必须先加白名单（2026-11-20 踩坑）**：同步集只认"仓库已有文件 + NEW_FILES 白名单"。
新建的 `.py`/`.json` 若不在白名单，`--check` 会显示"内容相同、跳过"而**静默不同步**——
曾导致 crash_systems.py/evidence_consistency.py/safety_check.py/official_safety_scores.json
4 个新文件改了却上不了 GitHub。**每次新建代码文件，立即加进 sync_to_repo.py 的 NEW_FILES**，
加完再 `--check` 确认出现在"将复制"清单里。

**多会话并行改代码的纪律（2026-11-20，两个会话同时改本 skill）**：不强制单会话独占，
但必须遵守——① **提交前先 `git log --oneline -5` + `git status`**，确认没有别的会话已提交
（曾出现另一会话的 test commit 和版本号撞号）；② **版本号撞号要记录不抢号**，若发现
version 已被并行推进，以远端为准、在 commit message 写明"与另一会话撞号、内容无冲突"；
③ **共用定义放唯一真相源**（如 crash_systems.py），减少多处改动重叠；改完跑全套回归
确认双方改动兼容（曾验证双会话改动并存时 65/65 仍全绿）。

## 工信部备案预测与第三方视频证据（v5.5）

### `filings.py` — 工信部备案（每月自动，提前 4-10 周看到要上市的车）

```bash
python3 filings.py --list                       # 列近几批（公示/公告状态）
python3 filings.py                              # 最新已公告批次的纯电乘用车
python3 filings.py --spec-lib 14                # 累积 14 批 → runs/_filings/specs.json（车名→官方参数库）
python3 filings.py --json f.json --md f.md      # 结构化输出
```

链路：公告发布栏目（`miit-eidc.org.cn`，dataproxy.jsp 列表接口）→「予以公告」批次文章
→ 下载附件 .doc（OLE2）→ 纯 Python 解 Word 文本流（FIB→片段表，无需 antiword/LibreOffice）
→ 按「车辆型号」定位行（**不能按序号切**——批次间列不一致，410 批就没有序号列）
→ 《减免车辆购置税目录》给出 **通用名称 + 续航 + 电池 kWh + 整备质量**，全部官方一手。

| 数据 | 来源 | 状态 |
|---|---|---|
| 续航/电量/整备/通用名称 | 免购置税目录附件 | ✅ 自动，官方一手 |
| 车长（SUV/MPV） | 型号编码第 2-3 位（GB/T 9417，6 类=车长分米） | ✅ 自动，±0.05m |
| 车长（轿车）/价格/上市窗口/MPV 判定 | 新闻+官方口径 → `filings_notes.json` | ⚠️ 人工+检索沉淀，每月增量 |
| 参数详情页 | `queryCpParamPage` | ❌ 滑块验证码，走不通 |

**实测第 411 批（2026-10-16）**：解析 92 行 → 乘用车 21 行 → 15 款待上市。
ID.ERA 5X 备案 10-16 → 上市 11-12（27 天），验证「备案→上市」间隔。

### `forecast.py` — 上榜预测（概率 + 名次区间，不进正式榜）

```bash
python3 forecast.py --filings filings.json --candidates cands_trend.json \
    --out forecast.json --md forecast.md
```

方法（全部可复现，固定随机种子）：

1. **坐标系**：把在售榜当参照系——品牌锚点 = 同品牌在榜车实际得分的销量加权均值；
2. **代理分** = 品牌锚点 + 续航/电量/尺寸/性价比的**榜内分位偏移** + 技术点加分（800V/激光雷达）；
3. **价格是闸门不是分项**：备案不报价格——有新闻预售价用之；否则电池容量回归；回归外推超出
   该带产品力上限（电量 >1.15×在售最大值）判「大概率超带」，砍 88% 概率且**不排名次**；
4. **概率**：logistic((代理分 − 榜内第10名分)/3.2) × 价格状态系数；T1 概率上限锁 0.35
   （无官方碰撞成绩的证据 C 硬约束）；
5. **名次区间**：±σ 蒙特卡洛重排（有新闻口径 σ=2.2，仅备案 σ=3.6），报 10–90% 区间。

**第 411 批实测结论**：真正能进 ≤18 万四榜的只有奕派 EP7（中大型轿车，名次 1（1–2），
进 Top10 概率 68%，但官方若 18.99 万起则超带）；极氪 7X/理想 i6/V8X/BMW 新 i3 全部价格带外；
ID.ERA 5X/ORA 5/菱智系列级别不符或 MPV。「备案 ≠ 入榜」，大部分备案车本来就与四榜口径无关。

### `thirdparty.py` — 第三方实测/拆车证据（懂车帝对撞、UP 主拆车、扭转刚度）

```bash
python3 thirdparty.py                            # 校验+列出证据库
# 证据库：thirdparty_tests.json（人工核验后入库，不自动抓视频）
```

能进，但**必须过四条硬规则**（config `thirdparty_policy` 同步维护）：

| 规则 | 内容 |
|---|---|
| R1 可核验 | platform + url + date + claim 必填，链接必须能点开看到结论；缺一整条作废 |
| R2 分口径 | independent_test（平台自购/双车对撞，±1.0）> up_review（UP 主拆车，±0.5）> vendor_claim（厂商口径，±0.3） |
| R3 封顶 | 单车合计 ±1.5 分（10 分制），其中厂商口径合计 ±0.6——一个爆款视频改不动大局 |
| R4 相对性 | 双车对撞只证明「同条件下两车相对」，对方不在候选池时**只入库不评分** |

打分只走 `adjust` 通道（封顶后写进候选记录，报告出「第三方证据明细」表，逐条带链接，
被质疑可撤）。为什么不用直接改 scores：adjust 是已有机制，warehouse/报告/回测全链路行为一致。

**扭转刚度的定位**：与被动安全正相关（乘员舱完整性、碰撞能量管理路径），但**不是碰撞分数**——
C-IASI/C-NCAP 的结论只有官方规程能给出；且主流刚度数据是**厂商申报口径**
（极狐阿尔法 S5 51897、小米 SU7 51000 N·m/deg 均为厂方宣传），第三方实测稀缺。
所以刚度进 `vendor_claim` 口径，safety 上限 ±0.3，只作辅助佐证。
注意：第三方内容还会被记错——「Model Y 撞极狐S」实际是两次不同测试
（2021-07 懂车帝 汉EV vs 阿尔法S、2022-03 Model Y vs 阿尔法T），这正是 R1 要求链接的原因。

pipeline 集成：`pipeline.py --forecast forecast.json`（每榜尾部附「未上市预测区」，
summary.json 增 `forecast` 字段供月度对比与回测）；monthly.py 自动跑
备案→预测→出榜（失败不阻断正式榜）。

### `notes_tool.py` — 新闻层沉淀（把「检索→填字段→入库」变成流程）

```bash
python3 notes_tool.py --todo                      # 未沉淀车型+缺哪些字段+建议检索词
python3 notes_tool.py --export-template t.json    # 导出待填模板
python3 notes_tool.py --add t.json                # 校验通过才合并入库
python3 notes_tool.py --show                      # 覆盖率与 conf 分布
```

数据落在 `filings_notes.json`（key=备案通用名称）。校验规则写死在工具里：
price_expect 必须是 [lo,hi] 数字区间、len_m ∈ 2.5–6.5、cls 必须是官方二级分类词表、
**conf=A/B 必须给 url**（A=官方口径，B=双源一致，C=单一来源或推断）——
没有来源的数据收不进去，这是防脏数据的第一道闸。

第 411 批实测：`--todo` 报 7 款待沉淀 → 检索补齐（理想i6 24.98–26.98 万官方价、
理想MEGA 50.98 万 Home 版、极氪009光辉 78.9 万 MPV、魏牌V8X 官方中大型SUV/插混 23.98 起、
捷途环游者 紧凑型SUV 10–14 万、αS5 2027 款 11-16 上市）→ `--add` 全过，覆盖 15/15。

### warehouse.py 扩展 — 备案/预测/证据入库存档，回测变成一条命令

```bash
python3 warehouse.py --ingest-filings filings.json      # 备案 → dim_filing
python3 warehouse.py --ingest-forecast forecast.json    # 预测 → fact_forecast
python3 warehouse.py --ingest-thirdparty --candidates cands.json   # 证据 → fact_thirdparty
python3 warehouse.py --ingest-board 202611 --candidates cands.json # 当期真实名次 → fact_board
python3 warehouse.py --backtest                          # 预测 vs 真实名次
```

四张「能力沉淀」表（与正式六表分开，`--build` 会先搬走再放回，不会清历史）：

| 表 | 内容 | 回答什么问题 |
|---|---|---|
| `dim_filing` | 每批备案车型（参数+级别推定+新闻口径） | 这台车什么时候报备的、报备时什么参数 |
| `fact_forecast` | 每批预测（概率/名次区间/价格状态） | 当时预测它第几 |
| `fact_board` | 每期真实名次快照 | 实际第几 |
| `fact_thirdparty` | 第三方证据（口径/delta/applied） | 哪些加分来自视频证据 |

`--backtest` 的命中定义写死在代码里（防回测时临时改口径）：Top10 命中=真实 ≤10 且
p_top10≥0.5 判「进」；名次命中=真实落 [p10,p90]；带外判定=预测带外且真实未入池。
月度任务的 ingest 必须放在 `--build` **之后**（build 重建正式表，放前面会被清掉）。

## 边界与合规

抓取频率克制（月度级、0.4s/页）、不绕任何验证，仅供个人研究与导购参考；
各站点条款归原方所有。候选池主体为人工维护，见 README 已知边界。

### `fetch_complaints.py` — 车质网投诉（L2 层自动化，borrowed from car_crawler）

```bash
python3 fetch_complaints.py --pages 80        # 增量抓最新页，按投诉编号去重累积
python3 fetch_complaints.py --skip-fetch      # 只用缓存聚合（离线）
```

来源：开源项目 car_crawler（MIT）的车质网爬虫逻辑，按本项目架构改造——
**feapder+MySQL+Redis+Chrome → requests+lxml+JSONL**，无重依赖。
原仓库 README 宣称的投诉/评级爬虫实际已被剥离（items 还在、spiders 被删），
其 aqsiqauto.com 数据源实测已下线，只有 12365auto.com 这条活的。

关键设计：
- **按投诉编号去重追加** JSONL 缓存——月度任务每次抓最新 80 页（≈2400 条），
  缓存随时间累积出投诉趋势，报告里写明缓存实际覆盖区间，不谎称"近90天"；
- **匹配候选池用车名归一**（filings.find_in），覆盖率如实报告（首跑 28/39）；
- **密度=投诉/万台**（除以 trend_sales）——投诉量没有分母就没有意义；
- 样本 <5 的车型不比较；**不改三档判定**，只作为 review 层参考证据。

集成：pipeline `--complaints complaints.json`（报告尾部"投诉反馈"参考区 +
summary.complaints 机读）；monthly 步骤 4c 抓取 → 5 出榜 → 6c 入库
（fact_complaints 月度快照，已在 build 保留清单 CAP_TABLES 里）。

### `backfill.py` — 历史回填与品牌画像（车型/主机厂长期权重）

```bash
python3 backfill.py --sales --from 202310        # 逐月纯电销量回填（37个月实测全成）
python3 backfill.py --sales --month 202610       # 月度任务增量补当月
python3 backfill.py --filings --since 2022-01    # 备案史回填
python3 backfill.py --brand-stats --asof 202610  # 品牌历史画像 → fact_brand_stats
```

**数据边界（实测，不伪造）**：
- 懂车帝逐月纯电销量：**2023-10 起真实可用**；2023-09 以前 API 静默回退到最新月
  （数据看起来完整其实是同一个月复制 N 遍）——用最新月签名比对检测并跳过。
  2022 年无免费逐车型源，宁缺毋滥。
- 工信部备案：**2023-12（第378批）起**可解析（更早批次附件里没有免税目录）。
  第378批是大目录批（844 行），首见日期近似为 2023-12。

**品牌历史画像**（fact_brand_stats，随月度任务刷新）：
- 字段：近6月纯电销量/份额、备案款数、**命中率=备案后6个月内月销≥300 的比例**；
- 品牌口径统一用懂车帝侧（备案名先匹配车系再取品牌——归类名 join 会静默断掉）；
- forecast.py 的品牌锚点升级为两级：在榜得分（65%）+ 历史画像（35%，仅历史样本
  ≥2 款才参与）——「当下产品力」与「这家厂过去报备的车有多少卖起来了」分开度量，
  混合方式写进每款车的依据里。实测：奕派EP7 品牌锚 78.9→81.3（东风奕派 5款
  100% 命中），进 Top10 概率 69%→72%。

### fetch_cncap.py / auto_levels.py / fetch_bili.py — 三条自动化通道（v5.7）

| 模块 | 干什么 | 状态 |
|---|---|---|
| `fetch_cncap.py` | C-NCAP 官网首页 swiper **服务端渲染可直接解析**（推翻旧结论），最新批次 17 款自动入库，与人工汇总表交叉验证 17/17 数值一致 | ✅ 自动 |
| `auto_levels.py` | OpenCLI autohome 的 level 字段（官方二级分类）自动写 levels.json；品牌词表随用随补，冲突不覆盖 | ✅ 自动（品牌映射待补全） |
| `fetch_bili.py` | B站搜索（免登录）→ 人工确认队列（标题/UP主/播放量排序）；CC 字幕有则抓；**AI 字幕需登录态，不做** | ✅ 机器初筛 + 人工确认 |

数据边界实测：C-IASI 结果列表为 JS 异步加载（需一层 XHR 逆向，暂缓）；
B站弹幕不取（情绪不是事实，本项目不碰弹幕/评论接口）；抖音 robots 全禁 + 需签名逆向，不做。
法律边界见 README 合规声明：不破解签名、不模拟登录态、不绕验证码、限速、
开源仓库不含抓取的数据本体。

## 被动安全气囊：事实列与受限修正（v5.8 · 方案 A）

### 结论先行：重要，但不进 safety 主分

侧气囊 / 头部气帘 / 前排中央（远端）气囊确实是重要的被动安全配置：

- NHTSA 对 73,228 例致命事故的回归：侧气帘＋躯干气囊让近侧碰撞死亡率下降
  **30.0%**（轿车，95% CI 22.8–36.6%），驾驶员单独算 32.8%；IIHS 口径为
  头部保护侧气囊降驾驶侧死亡率 37%（SUV 52%）、胸腹保护 26%。
- 侧碰约占事故 1/3，却占致命/重伤的 30–40%。
- Euro NCAP 2020 起把 far-side 纳入成人乘员保护，2023 版协议规定「中央气囊展开
  不正确」会取消 far-side 加分；C-NCAP 2024 版乘员保护里「侧面远端乘员保护」8 分、
  「保压气帘性能要求」3 分，所有车型都做侧碰＋柱碰。

**但气囊是拿分手段，得分率是结果。** 有官方成绩的车再按配置加分，等于同一份保护
效果算两遍；用 L3 配置表替代 L1 实测，也和 `thirdparty.py` 的 R5「厂商申报参数
只作辅助佐证」冲突。所以方案 A 是：**事实列 + 仅无成绩车的受限修正**。

### 实现

| 文件 | 作用 |
|---|---|
| `airbags.json` | 按 trim 核验的三态配置库（true / false / **null=未核验**），每条带 source + url + date + quote；`policy` 写明 A1–A7 规则 |
| `airbags.py` | `validate / apply / coverage / report / --todo`；判「有无成绩」以 `cncap_scores.json` 为准 |
| `pipeline.py` | `airbags.apply()` 放在 `thirdparty.apply()` 之后、闸门之前；报告尾部出事实表；`--no-airbags` 供回测对照 |
| `leaderboard.py` | `top_table` 加「气囊 侧/帘/中」事实列；`review_report` 加提示级硬伤与未核验披露 |
| `build_html.py`（四榜产物脚本） | HTML 同步加列与口径说明 |

**关键技术修正**：初版方案写的是走 `thirdparty.adjust`，但 `adjust` 只平移加权总分，
MCDA 矩阵里 `scores.safety` 仍是常数，权重依旧失效。落地时改为直接改
`scores.safety`（仅无成绩车、|Δ| ≤ 0.3、写 `safety_note` + `safety_confidence=low`），
`apply()` 幂等，重复调用不叠加。

规则：A1 有官方成绩 → Δ=0（只展示）；A2 任一项 null → Δ=0 且不触发硬伤；
A3 侧气囊/气帘是基本盘，明确缺失才 −0.3；A4 前排中央（远端）气囊且无成绩 → +0.2；
A5 单车封顶 ±0.3；A6 **「N 气囊」不映射到布尔字段**（MG 07「全系 6 气囊」、
海豹06EV「7 vs 11 两源冲突」是库里刻意保留的两个反例）；A7 不改闸门与三档。

### 10 月链路实测验收（202610，39 款）

| 指标 | 结果 |
|---|---|
| 配置核验覆盖 | **10/39（25.6%）**，29 款列入待补清单 |
| 触发受限修正 | 小鹏MONA L05、马自达EZ-60（各 +0.2，均为无官方成绩且有前排中央气囊） |
| safety 维 sd | 0.348 / 0.379 / 0.368 / 0.442 → 0.348 / **0.365** / 0.368 / 0.442（几乎不变） |
| 加权名次 | 仅中型 SUV 榜 #7/#8 互换（深蓝S07 ↔ 马自达EZ-60），其余三榜不变 |
| 三档名单 | **0 变化**；Kendall τ 中型 SUV 0.809 → 0.816，其余不变 |
| 报告 | +7,038 字，含事实列、逐条依据（可点开）、待补清单、口径冲突披露 |

**诚实结论**：本期气囊字段的价值是**事实透明与可审计**，不是改变排名。
月度 202610 的 safety 维本来就有区分度（人工分 sd 0.35–0.44），
SKILL.md 里「四榜 safety 落在 8.7、sd 0.00」指的是跑过 `sync_cncap` 的
四榜独立产物，两者不是同一条链路——**不能拿气囊去补一个本链路并不存在的常数问题**。
若覆盖率上去后 sd 仍不改善，就说明这个价位段气囊确实无区分度，应只保留事实列、不给权重。

### 顺带查出的链路问题（v5.8 记录，v5.9 已修）

月度 `monthly.py` **曾没有调用 `sync_cncap.py`**：202610 的 39 款车 `safety_basis`
全为 `None`，`crash` 文本滞后（深蓝L06、零跑C11、长安启源A07、日产NX8 在
`cncap_scores.json` 里已有成绩，文本仍写「无官方成绩」），人工 safety 分与官方
得分率未对齐（如极狐阿尔法T5 92.7% 对应 9.0，候选池写 9.5）。
`airbags.py` 因此以成绩表判「有无成绩」，并把冲突车型在事实表里显式披露。
**v5.9 已把该步骤接入月度链路并全量重跑**，见下节。

---

## v5.9 · 安全分对齐、细分维度决策表与官网配置事实库

### 1 `sync_cncap` 接进月度链路

插入点在官方级别/价格对齐之后、`pipeline.py` 与 `warehouse.py --build` 之前，
让报告、候选池与数据库用同一份安全分。失败不阻断但会在 INDEX 披露。

**接入时发现的坑比漏接本身更严重**：`sync_cncap.py` 原本对无成绩车做纯中位插补，
39 款里只有 8 款有成绩，同榜有成绩车型 <3 时回退全池中位 → 31 款全部落到 8.7 附近，
safety 维 sd 从 0.35–0.44 掉到 0.07–0.26，**18% 权重实际失效**（SKILL.md:742 记的
「四榜 safety 落 8.7、sd 0.00」正是这个坑）。所以新增 `--fill-mode` 三档：

| 模式 | 中型车 | 中型SUV | 中大型车 | 中大型SUV | 评价 |
|---|---|---|---|---|---|
| 原人工分 | 0.348 | 0.379 | 0.368 | 0.442 | 有区分度但无证据支撑 |
| `median` | 0.077 | 0.260 | 0.070 | 0.112 | 旧行为，权重失效，仅作对照 |
| **`blend`（默认）** | **0.208** | **0.276** | **0.210** | **0.414** | 官方成绩覆盖 + 保留相对序 |
| `manual` | 0.359 | 0.305 | 0.462 | 0.736 | 只覆盖有成绩车，其余保留人工分 |

`blend` = α·原人工分 + (1−α)·中位插补，默认 α=0.5，可用 `--blend-alpha` 调；
无成绩车一律 `safety_basis=imputed_blend` / `manual_unverified` 且 `safety_confidence=low`，
`safety_note` 写清口径来源。三种模式都可回退对照。

### 2 202610 全量重跑验收

`monthly.py --force --month 202610` 端到端跑通（2.8 分钟），`sync_cncap` 步骤 ✓。
三个非阻断步骤 ✗（乘联会大盘、备案 JSON 导出、投诉抓取），出榜后复用同月归档的
`forecast.json` / `complaints.json` 补齐分区，`run.log` 有完整记录。

| 项目 | 结果 |
|---|---|
| C-NCAP 命中 | 8/39；31 款 blend 插补；1 款 `confirmed_none` |
| 官方成绩显著修正 | 7 款（|Δ|≥0.3）：深蓝L06 7.6→8.9、长安启源A07 7.2→8.4、日产NX8 7.4→8.9、极狐阿尔法T5 9.5→9.0、丰田bZ5 9.0→8.0、零跑C10 8.9→8.6、零跑C11 8.3→8.0 |
| 三档名单 | **0 变化** |
| 加权名次 | 同档组内互换：中型轿车 #3/#4/#6、中型SUV #4–#8、中大型轿车 #5–#7；中大型SUV 无变化 |
| Kendall τ | 0.789→0.744、0.816→0.799、0.924→0.814，0.926 不变（区分度压缩的代价） |
| 报告 | 58,979 字（v5.8 50,206），新增细分维度决策表、事实库节、15 条气囊逐条依据 |

**结论**：官方成绩改变了逐名排序，但没有改变「可直接买 / 按偏好取舍 / 证据不足」的
推荐结论——这正是三档 + 同档组设计的作用。τ 小幅下降属于把无证据人工分换成有证据
官方分的正常代价，比继续挂着失效权重可信。

### 3 气囊库扩容

`airbags.json` 从 10 → **25 条（25/39，64.1%）**，新增 15 款按 trim 核验，
触发受限修正从 2 → 3 款（新增红旗天工05，+0.2）。补录纪律：

- 只采信**逐项参数表**或官网「全系标配」声明；`source/url/date/quote/source_type` 必填。
- 两源冲突或单源未标 trim → 记 `null` + `conflict`，**不推断、不加分**。实例：宋Ultra EV
  （智车派标「前排中间气囊 标配」但 trim 不明）、日产NX8（网上车市标无 vs 软文称标配）。
- 「N 气囊」营销总数一律不映射（别克E5「6 气囊」、零跑C16「11 气囊」）。
- 跨动力借用（A07/NX8/S07 用增程版配置）标 `series_partial` 并写明。
- 14 款仍待补，多为 2026-11 新上市或预测车型，官网逐配置页尚未放出；`airbags.py --todo` 有清单。

### 4 细分维度：为什么不做「有数据就加一点分」

用户提议把轮胎品牌、制动距离、维修经济性、售后态度、保养经济性、底盘用料、试驾感受、
麋鹿成绩、防爆胎、电耗、空间、NVH、智驾、主动安全、流畅度、马力做成加分项。
**不做**，五个失效模式：① 缺数据非随机（MNAR），实际在给营销曝光度打分；
② 厂商选择性披露，只加不减会奖励会宣传的品牌；③ 大半已被现有 7 维吸收，双计；
④ 覆盖率 10–30% 的维度方差由「有没有数据」决定，会劫持 MCDA 权重；
⑤ 制动/麋鹿跨媒体条件不统一，主观项无标准化口径。

替代方案落成 `spec_facts.py` + `spec_facts.json`：

| 处置 | 项数 | 维度 |
|---|---|---|
| 已吸收·不加分 | 6 | 电耗、空间、智驾能力、主动安全、系统流畅度、马力 |
| 仅事实列 | 4 | 轮胎品牌型号、保养经济性、底盘用料、高速防爆胎 |
| 封顶通道·双向 | 2 | 刹车制动距离、麋鹿测试成绩 |
| 有官方口径·待准入 | 1 | 维修经济性（中保研 C-IASI 维修经济性指数） |
| 用户偏好滑杆 | 1 | NVH |
| 不采集 | 2 | 试驾感受、售后服务态度 |

**准入门槛 G1–G4**：官方标准化口径（G1）+ 覆盖率 ≥70%（G2）+ 按 trim 可核验来源（G3）
+ 加减双向对称（G4）。不达标**整条维度禁用**，而不是把缺失记 0 分。本期 3 个待准入
维度覆盖率均 0%，全部禁用（`blocked_dims` 写进 `summary.json`）。

**红线**：`SCORING_ENABLED=False`，`apply()` 只写 `c['spec_facts']`，并在返回前对
`scores/total/adjust/airbag_delta` 做前后深比较断言，改动评分字段直接抛 `AssertionError`。
事实库的公信力来自「它不可能改排名」。报告主链出精简决策表，逐条依据走
`spec_facts.py --report --out spec_facts.md`。

### 5 遗留问题（需单独授权再动）

**四榜独立 HTML 仍用旧纯中位插补**：`runs/car-ev-4boards/candidates_trend.json` 的
safety sd 为 0.000 / 0.050 / 0.075 / 0.260，18% 权重失效；而月度已改为 blend。
两者口径不同，**跨产物比较安全分无效**，HTML 里已明确披露。统一需从
`_v58before/candidates_aligned.json` 回填原始人工分再跑 blend，会改动四榜名次，
影响面比本次大，列为后续待办。HTML 第②条「中大型车全部没有官方碰撞成绩」也已
订正为「中大型两榜第一档全空」并说明日产NX8 有 92.2%。

---

## 6 具体配置推荐与配置阶梯（v6.0）

### 问题与结论

候选池只按一个 `trim`（带内推荐配置）打分，`cell_brand` 却是**车系级字符串**
（MG 07 写「清陶（半固态）/宁德（800V版）」）。这掩盖了买车时真正要做的选择：
同一车系不同配置的电池容量、电芯供应商、电压平台可能完全不同。
用户提出的两条线索都已查证：

| 车型 | 核实结果 | 出处 |
|---|---|---|
| MG 07 纯电 | 610/650 版 = 苏州清陶 67kWh 半固态 + 400V/3C；845 版 = 宁德时代 91kWh 三元锂 + 800V/5C。从评分配置 12.69 万到 845 版需 **+2.30 万** | 易车逐车款参数配置表 `car.m.yiche.com/mg07/peizhi/` |
| 腾势 N8 | 26.99→27.99 万 = **+1.00 万 / +24.36kWh / +203km CLTC**（20 英寸轮毂无其他选装；21 英寸为 970km），电芯均为弗迪 | 易车逐车款参数表 + 汽车之家车家号 26876988 |

**该列，但不能加分**。四个具体失效模式：层级错位（买哪款车 vs 买哪个版本）；
配置性价比是场景函数（同一笔 +1 万，媒体结论相反）；MNAR（有逐配置表的都是高曝光车型）；
「低配二线、高配宁德」概括不成立（零跑C10 是同配置多供应商混装，MG07 是技术路线分层）。
电池包由整车厂集成，公开数据不足以按电芯品牌拆分长期可靠性，
所以**不给供应商排一线/二线/三线，也不映射分数**，只记「是谁、什么路线、上市多久」。

### 实现

`trims.json` + `trims.py`（架构复用 `spec_facts.py`）：

- 按 trim 记录 `price / battery_kwh / battery_type / cell_supplier / cltc_km / charge /
  motor_kw / key_configs / group / note`；每条 entry 带 url + quote + date + launch_date。
- `supplier_class` 只分类**证据形状**：`single_named` / `multi_batch` / `trim_split` /
  `new_tech_route` / `conflict` / `undisclosed`，不是供应商质量等级。
- 跃迁规则 J1–J4：同年款 `group` 内比较（J2b，避免跨年款换代误判）、
  `0 < Δprice ≤ 1.5 万`、`ΔkWh/万元 ≥10` 或 `ΔCLTCkm/万元 ≥100`、目标须在价格带内。
  超过 1.5 万但 ≤3.0 万判 `platform_step`，**只陈述事实与场景分支，不给单一建议配置**。
- 建议只从「评分配置」出发（R2b），建议配置必须比评分配置更贵；
  其它支线的加价差异只进事实表、不冒充建议；带外车型绝不参与名次。
- **红线** `SCORING_ENABLED=False`：apply() 只写 `c['trim_ladder']`，返回前对
  `scores/total/adjust/airbag_delta/price/price_guide/trim/cell_brand` 做深比较断言。
  「评分配置」保持原值，不替换、不改 `price_basis`、不动闸门。
- CLI：`--validate / --todo / --report --out`；主链 `--no-trims` 回测对照。
- pipeline 出主报告精简节 + `out/trims.md` 完整逐配置表；
  `leaderboard.top_table` 给有阶梯的车打 `<sup>配</sup>` 角标并加脚注；
  四榜 HTML 增专章（MG07 逐配置表、腾势N8 带外示例、供应商不排等级说明）。

### 本期验收（202610，只重跑出榜段）

- 在榜 4 款（MG 07 纯电 / 深蓝L06 / 零跑C10 / 日产N7）+ 带外示例 1 款（腾势N8），
  逐配置核验 **4/39（10.3%）**，识别 **7** 条跃迁，带内加价建议 **1** 款（深蓝L06：
  12.99→13.99 万 / +12.7kWh / +110km）。
- **三档名单 0 变化**；过闸 36 / 落榜 2 一致；四榜前 10 名次**完全一致**；
  Kendall τ 四榜全部不变（0.744 / 0.799 / 0.814 / 0.926）；报告 58,979 → 61,652 字。
- 顺带查出**日产 N7 评分配置口径冲突**：候选池 `trim.name`=625 Pro、`trim.price`=14.99 万，
  逐配置表中 625 Pro 为 13.99 万、14.99 万对应 625 Max 激光雷达版。
  价格会进闸门，故只披露不擅改，列下期人工核对。
- MG 07 的「91 度是同级别最大电池」只在**本库已核验的 4 款**中成立，
  未穷举全级别，故不宣称「市面最大」；清陶半固态上市约 3 个月只写「待市场验证」，
  不判劣、不扣分。
- 腾势 N8 同一笔 +1 万被车家号 26876988 称「六款中单位成本最划算」、
  车家号 26881166 写「只为续航加 1 万，我觉得没必要」。
  **媒体结论相反，正是配置性价比不能进默认权重的实证**，已写进 HTML 与报告。

### 待办（v6.1 已结清，详见下节）

- ~~补 35 款逐配置表~~ → v6.1 补到 **35/39（89.7%）**，剩 4 款在汽车之家车系库中查无此车系，明确留待补。
- ~~核对并修正日产 N7 的 `trim.name` / `trim.price` 错配~~ → v6.1 已在月度 202610 与四榜两份候选池同步修正，均留 `trim_fix` 记录。
- ~~四榜独立 HTML 安全分口径统一~~ → v6.1 已从 `candidates_4b.json` 原始人工分重建 `blend`，与月度口径一致。

## 历史演进摘要（v6.1 – v8.3.9）

> 逐版详情见 `@references/evolution.md`；以下仅留标题与一句核心结论。

## v6.1 · 逐配置自动补录、安全口径统一与燃油/混动四榜（2026-11-14）

> 数据源为汽车之家车系参数页的 SSR 结构化矩阵 `var config = {...}`，按 `specid` 对齐 款型名 / 官方指导价 / 电池能量(kWh) / CLTC / 电池类型 / 电动机功率。

## v6.2 · 按外部评审做的披露强化（2026-11-14，基准名次零变化）

> 用户拿一份外部模型对燃油/混动四榜的评审来问「怎么看」。逐条对着磁盘产物核过后： **8 条批评里 6 条成立、2 条读错**，还顺带查出我们自己的一个文案 bug。

## v6.3 · L1 碰撞证据层与入池漏斗解耦（2026-11-14）

> 按「把该做的都做了」的授权，把上一轮列的四件事逐条落地；其中两件**会改名次**， 均已量化披露，并归档 v6.2 产物（`*_v62before.*`）供对照。

## v7.0 · 统一榜单：打分榜唯一主榜，事实榜降级参考列，价位段子榜（2026-11-19）

> 旧链路并行产出「事实榜」（只按 kWh/万元、电耗排序）和「打分榜」，用户混淆「哪个是排行」。 用户明确决定：**以后所有排行、比较都以打分榜为准**。事实指标不再单独成榜。

## v8.0 · 总候选池：单一事实源，根治「临时拼池漏车」（2026-11-19）

> 出「中型纯电 SUV 全价位打分榜」时，候选池沿用了上次「Model Y 同级事实榜」的 12 款 （偏 15–34 万），T6(14.99万)、极狐T5、零跑C10、深蓝S07、bZ5 等整批 12–18 万车 **从未进池**——不是算错分，是根本没被纳入。
（榜型与能源形式由 `energy_router.py::classify(query)` 自动判定，未提能源默认 B 类全 5 种含油混，禁止问用户——见第零步。仅"级别和价位完全没给、无法定位是什么榜"时才需用户补充基本信息，但那也不涉及能源选择。）
- 榜型/能源形式一律由 energy_router 自动判定，不问用户（A/B 类、能源选择都不问）；仅"级别+价位完全没给"无法定位榜单时才问基本信息。

## v8.1 · 按需候选摄入 `--intake`：搜榜→有效销量→入池→复用/待采（2026-11-19）

> 上一轮提议把 `--ingest` 接进月度自动化，用户否决：**自动化不符合 skill 的模式**。 改为 skill 内**按需触发**的一条命令——每次提问手动调用，不挂任何定时器/automation。

## v8.2 · 多源交叉核验 cross_verify：所有数据源都查、比对、冲突网查确认（2026-11-19）

> 用户指出：候选摄入只查懂车帝一个源不够——**「别只查一个，要所有数据源都查， 最后比对，对不上的网上找资料确认」**。此前 `--intake` 只用懂车帝销量榜， 而 skill 里其实早已落盘 12 个车型级事实源，却从未交叉比对。

## v8.3 · 分段汇总总榜：无价位段的排行榜默认分段→各段取前几→汇总成总榜（2026-11-19）

> 用户规则：**「以后排行榜如果没有价位段，就分几个价位段，每个价位段按前几排名， 最后把这几个榜单汇总成总榜」**。此前 v7 的统一榜虽有价位段子榜，但那是「全价位混排主榜 + 各段全量分组视图」，缺少「各段各取前几 → 拼成一张带分段配额的总榜」这个默认展示模板。

## v8.3.3 · 纯产品力总榜：双榜并存，剔除性价比单看产品力（2026-11-19）

> 「是否再增加一个剔除性价比的总榜，这样剔除价位的影响可以单纯对比产品力」。 这不是推翻 v8.3.2 的铁律——铁律针对**主榜**（8 维全方面、含性价比）不可被剥离； 用户要的是**额外并列一张**明确命名的辅助榜，专门回答「不看价格谁的产品力更强」。

## v8.3.4 · 发布前 A/B 回归修复与全能力覆盖测试（2026-11-19）

> 发布候选（v8.3.3）与已发布版（v5.6.1）做同输入 A/B 回归时，发现 2 处**渲染层退化** （不改分、不改名次，但会输出误导性结论），且原测试只覆盖 4 个问题、未覆盖 skill 其余能力。

## v8.3.5 · 榜单 HTML 可视化内置（2026-11-19）

> 主榜链路（`pipeline.py` / `board_v2.py`）此前只出 Markdown；燃油榜和电池榜虽自带 HTML， 但用户要看可视化页面时，只能靠各 run 目录里写死车型/文案的一次性 `build_*.py`—— 这些脚本没进发布包，安装用户拿不到 HTML，是真实能力缺口。

## v8.3.6 · 单价位段跳过分段汇总，保留纯产品力榜（2026-11-19）

> v8.3 的「分段汇总总榜」是为**没给价位段**的提问设计的：先分段、各段取前几、再汇总， 避免全价位混排被高端车垄断。但用户给出价位段（如「12–18万」）后，所有候选只落入一个段， 分段汇总就退化成把主榜原样再列一遍——没有信息增量，还多占一屏。

## v8.3.7 · 给价位段时价位段子榜也跳过，Markdown 补产品力榜（2026-11-19）

> v8.3.6 已让「分段汇总总榜」在单价位段时跳过，但**价位段子榜**仍在显示： 给定 12–18万 后它输出 3 个段（2 个空段 + 1 个把主榜原样重列的段）， 且价格缺失的 3 款车在子榜里被丢掉——零信息增量还制造误导。

## v8.3.8 · 单段无数据时两块榜直接不渲染（2026-11-19）

> v8.3.7 让价位段子榜和分段汇总在单价位段时「跳过」，但仍在页面留了两段「已跳过」说明—— 用户指出：没有数据就直接不显示，说明文字本身也是噪音。

## v8.3.9 · 总分维度明细 + 事实列覆盖披露（2026-11-19）

> 用户问「为什么没有事实榜数据」和「能不能把总分每一项列出来」。 查证：v7.0 起事实榜按用户决定降级为参考列（不再单独成榜），本榜候选只有指导价/电芯/销量 三个字段有数据，kWh/电耗/CLTC/800V 无数据源——显示「—」是对的（不猜不造）， 但页面没说明，容易被误读成「数据丢了」。
