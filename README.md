# Car recommendation

> 可信购车榜单引擎：口径闸门 / MCDA 稳健性检验 / 10 维打分统一榜 / 总候选池 / 多源交叉核验 / 证据分层 / 历史回测。
> 无模型调用，同一输入必得同一输出。当前版本 **v10.88.2**（新增**单车评价器**：问「腾势Z怎么样」→ 同级对照 + 各自优缺点 + 值不值得买，未入池的车只给事实不给假结论；并修打包门禁在中文 Windows 上因编码问题一直崩、`EXCLUDE_GLOBS` glob 语义失效导致备份文件可能静默进包、包内 `social_signals` 缺依赖断链）；v10.88.1 把 MCDA 对拍工具 `verify_mcda` 从空转修实（品类自动识别 + MOORA/PROMETHEE/SPOTIS 参考调用适配 + 常数列披露 + `bug_regression::t192` 回归）；v10.88.2 起 `summary.json` 落盘 `final_scores`（与主表同源的逐车最终分快照，只读披露，`verify_mcda --summary` 直读；BUG-193）。历史要点见 `@references/evolution.md`。

## 这是什么
WorkBuddy 用户级 skill。核心是「车型排行榜全链路」：按需搜榜入池→取数→闸门→8 维打分→稳健性→三档→审查→报告，
外加 工信部备案抓取/上榜预测/第三方视频证据/被动安全配置核验/数据仓库回测；
**v9.7.40 起附跨能源形式选车适配比较器 + 实际续航物理估算**（燃油/油混/插混/增程/纯电同台比较，物理模型算真实续航）。**榜单链路全程无模型调用**，
同一输入必得同一输出。原多模型辩论引擎已于 2026-11 移除——为什么不用 LLM 直接排名，见 SKILL.md《为什么出榜流程不含 LLM/辩论》。

现行榜单口径（v7→v9.5）：**打分榜是唯一权威名次来源**——原先单独按 kWh/万元、电耗排的「事实榜」已取消，
降级为打分主榜里标注「参考·不计分」的事实列；所有排行/比较/推荐都从打分榜取名次。
候选池收敛为单一事实源 `master_pool.json`，支持按提问搜榜摄入、12 源交叉核验。
**v9 起维度评分从「只看硬件配置单」升级为「硬件 + 可核验体验/持有成本证据」**：智驾/操控/车机/三电四维
按第三方实测与多源口碑调整（`experience_facts.json`，证据分级加权、无证据不插补），
保值率作为持有成本补偿进 `value` 维（`residual_values.json`）。页面展示区块统一由 `board_view.py` 注册表管理。
逐版演进见 `@references/evolution.md`，当前代码结构见 `SKILL.md`《代码结构》与 `MODULES.md`。

## 安装
把本文件夹复制到 `~/.workbuddy/skills/` 下（安装身份沿用 omni-debate），重启会话即可被识别。

## 依赖（别人怎么装）
Python 3.10+。依赖没有打包进 zip，是标准的 Python 包管理方式：

    pip install -r requirements.txt          # 必需：requests、olefile

可选功能各自由依赖开关，**缺了不阻断出榜**，只少对应步骤并在 run.log 写明：

    pip install akshare                      # 乘联会大盘校验（装不上加阿里云镜像）
    npm install -g opencli                   # 汽车之家级别/价格对齐（fetch_specs.py）

最小说明：只装 requests + olefile，`pipeline.py`（闸门→打分→三档→审查→报告）
和 `forecast.py`/`warehouse.py` 全部可用；akshare 只影响大盘快照，opencli 只影响对齐一步。

## 需要配置什么

**什么都不用配。** 榜单链路无模型调用、无 API key、无密钥文件。

## 上手几条命令
    # 单车评价（v10.88.0）：问「XX 车怎么样」——同级对照 + 各自优缺点 + 值不值得买
    python3 vehicle_review.py "腾势Z"
    python3 vehicle_review.py "深蓝L06" --json
    # 统一榜单（v7+）：打分主榜 + 事实参考列 + 价位段子榜 + 分段汇总总榜
    python3 board_v2.py --selftest
    python3 board_v2.py --candidates <带scores候选池.json> --facts <事实参数.json> --per-band 10 --out runs/x
    # 总候选池（v8+）：检索 / 体检 / 按需摄入 / 交叉核验
    python3 master_pool.py --selftest
    python3 master_pool.py --query --cls 中型SUV --power BEV --out subset.json
    python3 master_pool.py --audit
    python3 master_pool.py --intake --month 202610 --months 6 --min-sales 1000 --power BEV --price-max 40 --apply
    python3 master_pool.py --verify --dcd-cache 快照.json --verify-out 报告目录
    python3 cross_verify.py --selftest
    # 原始月度 / 校验链路
    python3 monthly.py --dry-run            # 看月度链路会跑哪个月
    python3 airbags.py --validate           # 校验被动安全配置库（三态字段/来源完整性）
    python3 trims.py --validate             # 校验具体配置阶梯库（url/quote/年款分组完整性）
    python3 trims.py --todo --candidates <候选池.json>   # 列待补逐配置表的车型
    python3 pipeline.py --category car_ev --candidates <候选池.json> --out runs/x

## 生成物重建（新装包首跑必看）

发布包不含 `data/gen/`（可重建的生成物），首跑先体检再生成：

```bash
python3 bootstrap_data.py --check     # 缺哪些、怎么建、要不要联网、指纹是否过期
python3 bootstrap_data.py --apply     # 自动重建缺失项（每项一个命令，失败逐条报告）
python3 bootstrap_data.py --apply --all --force   # 版本升级后全部重算
```

6 个可重建生成物：`trims.json`（逐配置阶梯）、`master_pool.json`（总池）、`ice_crash.json`（碰撞）、
`cell_facts.json`（电芯）、`universe_car_midsedan_allprice.json`、`fact_library.json`；
后两个需前置输入（先跑 discover / 需 car_all 原始库），`--check` 会写明。

4 个人工事实库（无法用代码重建，均为逻辑数据名、不随包；首次运行自动建空骨架，按 SKILL.md 命令重建）：人工三态配置库、车辆物理参数库、人工基线池等；
另加 `heatpump_facts.json`（v10.67.0：热泵空调三态逐车事实，参数页「空调/冰箱 → 热泵空调」
id=8417，逐车带 source_url，未采到记 null 不推断为无）。它只在开发树维护、按零 JSON 纪律不入包；
缺它时模型退回「半热泵半 PTC」并在页面明示「事实库未随包」。

## 里面对电动车榜硬编码的东西（换品类要改）
- `car_ev.json`：纯电中型/中大型四榜的口径配置
- `car_ev_1218_quality.json`：8 维打分权重配置（含品控 10%，v4 品控版）
- `baseline_car_ev.json`：人工维护的候选池
- `master_pool.json`：总候选池（67 款，单一事实源，带 cls/power/body/价位段/证据等级标签）
- `rank_v2_policy.json`：统一榜策略（事实参考列定义、价位段边界 18/28 万、分段取前 N、问答指南）
- `board_view.py`：页面展示唯一事实源（BLOCKS 注册表 + 必要区块契约 + 公共文案/判定）
- 事实参考库（kWh/电耗/CLTC，73 款，运行时数据不随包，防漏喂）
- `experience_facts.json`：体验证据库（四维 24 条，带 URL/日期/来源分级）
- `experience_score.py`：体验证据 + 保值率的评分修正（只动五维，写审计字段，无证据不插补）
- `residual_values.json`：三年保值率库（中汽流通协会×精真估）
- `data_sources.json`：13 渠道接入状态注册表（含 UGC 合规风险说明）
- `PHEV_SCENE_GUIDE.md`：插混按场景选车指南（方法论附注，不进评分）
- `verified_overrides.json`：多源核验后网查确认的最高优先级回填表（每条带 url/date/note）
- `cell_facts.json`：电芯品牌单一事实源（`sync_cell_brand.py --apply` 回填，冲突只报不改）
- `airbags.json`：按带内推荐配置核验的气囊三态库（true / false / null=未核验），每条带可点开的 url + 核验日期
- `trims.json`：按具体配置记录的指导价 / 电池容量 / 电芯供应商 / 技术路线 / 上市时长，每条带 url + quote + 核验日期
- 新增品类参考 `car_midsuv_bev.json` 的结构，代码不用改

## 被动安全配置为什么不进主分（v5.8）
侧气囊、头部气帘、前排中央（远端）气囊确实重要（NHTSA：侧气帘＋躯干气囊让近侧碰撞死亡率降约 30%）；
但 C-NCAP 2024 版乘员保护已含侧碰、柱碰、侧面远端乘员保护 8 分、保压气帘 3 分——
**气囊是拿分手段，得分率是结果**，再按配置加分等于重复计入。所以本项目：

- 报告出「气囊 侧/帘/中」**事实列**，不计入加权；
- 只对**无官方碰撞成绩**的车给 `scores.safety` 一个受限增量（|Δ| ≤ 0.3，标 low confidence，逐条可撤销）；
- 有成绩的车一律不叠加；「N 气囊」营销口径不映射到布尔字段；
- 未核验的写 `null`，不判劣、不造差异，`airbags.py --todo` 列待补清单。

详见 SKILL.md《被动安全气囊：事实列与受限修正（v5.8 · 方案 A）》及 `airbags.json` 里的 A1–A7 规则。

## 细分维度为什么不进主分（v5.9）

有人提过把轮胎品牌、制动距离、维修经济性、售后态度、保养经济性、底盘用料、试驾感受、
麋鹿成绩、防爆胎、电耗、空间、NVH、智驾、主动安全、流畅度、马力等十几项做成
「成绩好就加一点分，没数据或不确定不加分」。**本项目不做**，理由不是保守，是五个具体失效模式：

1. **缺数据不是随机的（MNAR）**：高曝光、营销预算足的车型披露的参数与实测远多于冷门车型，
   「有数据就加分」实际在给曝光度打分。
2. **选择性披露**：厂商只公布最优条件下好看的数字，缺的往往是不好看的；只加不减会系统性奖励会宣传的品牌。
3. **双重计数**：马力/电耗已在 `powertrain`，空间在 `space`，智驾/主动安全在 `adas+safety`，
   流畅度在 `cabin`，制动/麋鹿在 `control`——再加一次是同一份表现付两次分。
4. **稀疏噪声劫持权重**：覆盖率 10–30% 的维度，方差几乎全由「有没有数据」决定；
   十几个这样的维度叠加，MCDA 会被"谁被报道得多"主导。
5. **不可归一化**：100-0 制动跨媒体的胎温/载重/路面/初速不同；麋鹿只有少数媒体测；
   试驾、售后、NVH、流畅度是主观或口碑口径，样本小且立场不同。

替代方案写成了可执行的 `spec_facts.py` + `spec_facts.json`：

- **16 项决策表**，分六类处置：已吸收·不加分（6）、封顶通道·双向（2）、仅事实列（4）、
  用户偏好滑杆（1）、不采集（2）、有官方口径·待准入（1，中保研 C-IASI 维修经济性指数）。
- **维度级准入门槛 G1–G4**：官方标准化口径 + 覆盖率 ≥70% + 可核验来源 + 加减双向对称。
  不达标就**整条维度禁用**，而不是把缺失记 0 分。本期 3 个待准入维度覆盖率都是 0%，全部禁用。
- **红线 `SCORING_ENABLED=False`**：`apply()` 只写 `c['spec_facts']`，并在返回前对
  `scores/total/adjust` 做前后深比较断言——事实库在代码层面不可能改排名。
- 官网/逐项参数配置照收（按 trim、带 url + quote + 日期），只进事实列与待补清单。

主观项（NVH、试驾）不做成默认权重，交给读者用 `--sliders` 自己拉。

## 安全分对齐（v5.9）

月度链路此前漏了 `sync_cncap.py`，安全分一直是人工值。现已接入并按
`--fill-mode blend`（α=0.5，人工分与中位各半）处理无成绩车：

| 模式 | 中型车 sd | 中型SUV sd | 中大型车 sd | 中大型SUV sd | 说明 |
|---|---|---|---|---|---|
| 原人工分 | 0.348 | 0.379 | 0.368 | 0.442 | 无证据支撑，但保留区分度 |
| `median` | 0.077 | 0.260 | 0.070 | 0.112 | 旧行为：31 款落到同一数，18% 权重失效 |
| `blend`（默认） | 0.208 | 0.276 | 0.210 | 0.414 | 官方成绩覆盖 + 保留相对序，全部标 low |
| `manual` | 0.359 | 0.305 | 0.462 | 0.736 | 只覆盖有成绩车，其余保留人工分 |

三种模式都可回退对照，α 可调。C-NCAP 官网首页最新批次可自动解析，
历史批次仍需人工汇总；C-IASI 全量成绩表已于 v6.3 接入（见下节）。

## 具体配置推荐：为什么列、为什么不加分（v6.0）

榜单只按一个「带内推荐配置」打分，容易掩盖买车时真正要做的选择：
**同一车系不同配置的电池容量、电芯供应商、电压平台可能完全不同。**
例如 MG 07 的 610/650 版是苏州清陶 67kWh 半固态 + 400V/3C，
845 版是宁德时代 91kWh 三元锂 + 800V/5C；腾势 N8 加 1 万多 24.36kWh。

**结论：该列，而且这是很值得补的一层；但不该把它变成加分项。**

1. **层级错位**：榜单回答「买哪款车」，配置推荐回答「这款车买哪个版本」。写进加权分等于用配置性价比替代整车评价。
2. **配置性价比是场景函数**：同一笔 +1 万换大电池，有无家充、南方北方、通勤长途结论相反。
   腾势 N8 这一笔被一篇媒体称「六款中单位成本最划算」，另一篇明确写「只为续航加 1 万没必要」——
   没有唯一正确答案就不能进默认权重。
3. **MNAR 同样存在**：放出逐配置表的是高曝光车型，缺表就吃亏等于给披露完整度打分。
4. **「低配二线电池、高配宁德」的概括不成立**：零跑 C10 逐配置表写的是
   「国轩高科/亿纬动力/中创新航」**同配置多供应商混装**，选配置也规避不了；
   MG 07 是**技术路线分层**（半固态 vs 三元锂 + 400V vs 800V），不是供应商等级。
   电池包由整车厂集成，公开数据不足以按电芯品牌拆分长期可靠性——
   所以本项目**不给供应商排一线/二线/三线，也不映射任何分数**，
   只分类证据形状、只记「是谁、什么路线、上市多久」。

落成 `trims.py` + `trims.json`：

- 按 trim 记录指导价 / 电池容量 / 电芯供应商 / CLTC / 补能 / 电机 / 上市时长，每条带 url + quote + 日期；
- 识别「加价-增配跃迁」：同年款内、每万元 ≥10kWh 或 ≥100km、目标须在价格带内；
  超过 1.5 万加价阈值判 `platform_step`（换整条三电路线），**只陈述事实与场景分支，不给单一建议配置**；
- 建议只从「评分配置」出发，其它支线的加价差异只进事实表；主观取舍按场景分支交还读者；
- 「评分配置」保持候选池原值，不替换、不改 `price_basis`、不动闸门；
- 带外车型（如腾势 N8，26.99–32.99 万）只作算法演示，绝不参与四榜名次。

**红线**：`SCORING_ENABLED=False`，`apply()` 只写 `c['trim_ladder']`，返回前对
`scores/total/adjust/price/trim` 做深比较断言。主报告出精简节，
逐配置表、带外示例与来源链接出 `out/trims.md`；`--no-trims` 可作回测对照。
本期 2026-10 首版核验 4/39 款；逐配置覆盖演进见 `@references/evolution.md`。

## 版本演进史

> v6.1 – v10.x 逐版标题与核心结论见 `@references/evolution.md`；v6.1–v8.3.9 一句话摘要见 `@references/detail.md` 末尾。
