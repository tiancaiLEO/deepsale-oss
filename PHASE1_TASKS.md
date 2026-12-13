# 第一期施工明细 · 旧仓取舍、代码抽取与独立验收

[审批单](phase1_design.md) · [阶段目标与七项工程验证](EXECUTION_PLAN.md#phase1-done) · [业务样例和实测方法](EXECUTION_PLAN.md#dsh-proof)

**第一期 v7 已批准。** 已完成核心文件静态盘点和首轮取舍。DSH 逐包实现及首测，直接向主控回报。独立只读审查员核对范围、版本、结果、遗漏和先后顺序。Codex 亲自复验并记录放行或退回的依据。只在前一包经过放行后派下一包。进度见[项目状态](PROJECT_STATE.md)。

## 先把真实调用链找全

本轮按 Git 跟踪文件统计，核心目录有 105 个 Python 文件（含子包），脚本目录另有 74 个。测试目录共 156 个 Python 文件，含归档、辅助脚本和自带运行入口的测试。文件数不能充当用例数。仅检查源码和断言，未启动参考程序、调用私有服务或运行旧测试。

| 从哪里追 | 读到的依据 | 开源版的决定 |
|---|---|---|
| 手动与定时跑批 | 插件 `ops.startRun` 和 `scheduler.run_task` 最终都能到 `api_v1.start_run`。后者调用 `prod_sdr_run`，再由 `m3_bsk_thin_chain` 组织预筛和判定，`m4_ingest.upsert_cards` 入库 | 从脚本抽出批次、停止条件、判定到入库的衔接，合成输入也走这条流程。P2 接真实驱动和定时器 |
| 旧版并行路径 | `serve` 仍加载 `acquire_v03`、旧 `pipeline`，详情使用 `sales_action_v04`。旧 CLI 也引用 `pipeline` | 逐项提取必要行为。新 CLI、插件、重试和后续定时入口共用一套业务逻辑。旧路由、旧引擎、历史脚本不整体搬入 |
| 重复对象 | `db._stable_identity_keys` 区分评论和帖子，`m4_ingest.card_to_row` 却固定写帖子 | 先规范对象类型再入库，适配器负责平台字段，主表不猜类型 |
| 人审和失败补偿 | `review_apply._queue_action` 没有保存仅审核意图，`flush_actions` 重放时会沿用允许发卡的默认值 | 每个出口单独授权。只有写表许可时，重试路径也只能写表 |
| 反馈与统计 | `wecom_merged_card` 和 `stage_b_feedback` 定义 A 已联系、D 已成单，旧 `api_v1.funnel` 的 `deal` 却使用 A | 依已确认的反馈含义分开统计。只回 A 时成单数为 0，另一个交付回 D 后成单数为 1 |
| 宿主双入口 | 侧栏 `apiPost` 存在固定地址直连，命令经 `ops` 调用。旧状态命令还查询腾讯表 | 提取轻量侧栏和命令注册方式，统一经插件调用本实例。查询本地状态不依赖外部配置 |

<a id="packages"></a>

## 施工包与退回条件

**开工约束。** Codex 先确认批准版本及工作区。在调用 DSH 施工前，给子进程独立配置和可写范围，剔除私有插件、凭据、数据及服务地址。参考仓只作只读查证，不复制目录、历史、配置、数据库、抓取内容或真实测试材料。实施代码只进开源仓。每批抽取都要脱敏、补测试、审差异，运行环境不能导入参考仓。详见[同机隔离](EXECUTION_PLAN.md#coexistence)。

**按函数和行为取舍。** 原文引用核对、CSV 单元格清洗等独立逻辑优先抽取原实现并脱敏。发号、判定、发送领取等与旧表结构或全局配置耦合的代码，保留约束，改写存储和调用。分户上下文、通用信号及单文件 HTML 按开源目标补建。每次合并都从调用入口追到实际写库点，确认没有第二套规则仍在运行。

### 1A　把取舍变成可检查的基准

- **输入**为下方的[来源清单](#inventory)、上述调用链和[合成业务样例](EXECUTION_PLAN.md#sample)。Codex 先逐条确定期望，标明沿用、修正、推迟或不迁。对旧注释和断言冲突的地方，记录实际行为与新口径。
- **DSH** 先在 `tests/` 建独立合成输入、预期输出及隐私测试。仅对 `tests/test_no_secrets.py` 纠正 `.gitignore` 的误排除，保持真实凭据的忽略规则。断言按包落地，不运行或整套复制旧测试。每个保留项登记“旧函数或断言 → 要保留的行为 → 负责包 → 新实现 → 新用例 → 实测结果”。最后三栏随施工填写。
- **我验收** 用虚构敏感标记确认扫描能报警，清洁样例通过。核对新副本包含 `tests/test_no_secrets.py`。预期值不得由待测代码生成。静态推导的旧预期与新版本实测分栏，不能声称新旧系统都已跑过。

### 1B　抽出信号、存储和编号

1. **工作区与安全启动。** 在 `core/deepsale/` 实现 `WorkspaceContext`。自部署限定默认目录，托管逐户分 SQLite、配置、凭据、行业包、排期、锁、缓存、回调归属和出口。保留运行锁和进程归属判断。先做最小启动和退出，核对实例身份、工作区及服务地址。在本期首次联调前，让模拟旧实例持续跑计时任务，检查冲突。跨目录、共享库、未知客户、回退私有地址都必须失败。
2. **从输入到落库。** 将 `SourceItem`、`_stable_identity_keys`、`_upsert_one` 和 `codes.issue` 中的可用规则拆出。只读 `FetchDriver` 提供合成原文，`PlatformAdapter` 转为 `LeadSignal`。将来源对象、任务、批次关联和线索编号分开存，工作区内事务发号。重跑保留原编号、既有人工决定和批次历史。
3. **我验收** 对照 `run_stage12_tests`、`test_ingest_code`、`test_local_codes`、`test_lead_code_deadlock`。7 次观察入库为 6 个对象，同帖两条评论都在，岗位保留扩展字段。重跑、并发发号、同文不同来源和不配腾讯表均要通过。检查主表与模型无小红书专属字段，核心不依赖某个平台适配器。

### 1C　合并预筛、判定与失败恢复

1. **从取数到判定。** 把 `prefilter_list_item`、`apply_semantic_verdict`、`_quote_in_source`、`_auto_review` 的职责分开。预筛看任务规则，判定核对原文、时效、地域和意图，入库只记录结果。模拟模型只返回判定材料，不能直接提供最终入库状态。保留 `rejudge.queue` 与 `_apply` 的技术失败重判和回写保护。
2. **行业与消耗。** 每批固定条件和包版本，取代全局活动行业。缓存按工作区、内容、有效条件、规则及判官版本区分，复用前复核时效。已读冷却、判定缓存、重复入库分别检查。把 `note_ledger.should_skip`、`risk_guard.can_start_round`、`egress_gate.check` 放到实际调用前。测试手动、模拟定时和重试共用的拦截逻辑，付费请求先核对开关和可用预算。
3. **我验收** 依 `test_prefilter`、`test_auto_review`、`test_rejudge`、`test_repeat_skip`、`test_risk_wall_control`、`test_egress_default` 改写用例。6 个对象分成 3 条待审、2 条明确拒绝、1 条技术失败。旧流程有把超时记作拒绝再重判的路径，开源版将其单列，避免混入买家质量统计。删掉引用原文不能继续合格。有效缓存命中额外模型调用为 0，重判只处理技术失败项。两户同名异规则包交错跑，再移除示范包跑新包。风控暂停、无预算、超额或写操作均不得触发外发。

### 1D　合并人审、交付与导出

1. **人审与本地导出。** 提取 `review`、`_upsert_one` 的人工决定保护及 `export._safe_cell` 的清洗规则。通过 `ReviewChannel` 保存决定和所审版本。SQLite 记录为准，CLI 从同一业务入口完成人审。单文件 HTML 和 CSV 只导出已通过条目，显示证据和批次。每个出口由 `SinkAdapter` 处理，导出与发卡分开计数。
2. **模拟外部通道。** 提取 `push_confirm.claim` 的单次领取逻辑。授权绑定客户、线索、版本、内容及目标，发送前重验。普通通过不创建外发任务。已明确失败才按原授权重试，结果不明先核实。模拟手机回复、单向写表、发卡和 A/B/C/D 回执。表内改动不得改变审核。
3. **我验收** 按 `test_review_no_crosstalk`、`test_push_confirm`、`test_no_resend`、`test_tencent_outbox` 及本期新增反例复核。通过帖子、拒绝一条评论、保留一条待审，两份导出仅有该帖子。改稿、换群、撤销、晚到回调、伪造人工标记均不能越权。补表只补表，双击只产生一次模拟交付。并跑两客户，核对同号不同决定和独立记录。

### 1E　把同一套核心接进真实 DSH

- **DSH** 从轻量侧栏提取起批、证据列表、审核操作，从 `ops.js` 和 `agent.js` 提取调用与命令注册。插件与引擎核对实例身份和工作区。侧栏与只读命令共用服务，服务和 CLI 共用 1B–1D 的业务逻辑，禁止另建演示专用流程。
- **我验收** 在独立 DSH Web 实测[四个宿主场景](EXECUTION_PLAN.md#dsh-proof)。同一标记串起起批、审核、命令查回和重启。关掉专属引擎、换入身份错误的测试服务后，两入口不得假成功。甲乙会话分别核对同号线索。命令注册仅证明插件能在对话框查状态，完整自然语言预设另验。

### 1F　独立复验和交付

- **DSH 首测交接** 固定候选版本、运行说明、测试输入、每项原始记录及未通过项。Codex 复核变更和依赖，从不含私有仓、私有环境变量及运行数据的干净副本换样例重跑，核对同机隔离和故障恢复。只使用模拟旧实例做故障注入。
- **拒收条件** 新增第二套判定或入库流程、把旧分支换名保留、引擎读私有资源、只在演示数据上通过、缺正式入口记录、失败未解释或缺证。对照生产入口、依赖与运行记录判定精简效果。模块数与 `git diff --stat` 只做说明，绝不限制文件数。
- **证据格式** 每项写预期、实测、结论、命令、真实退出码、按类别统计的收集数及通过/失败/跳过数、可打开的产物位置。必须核实用例被收集并执行，关键用例跳过不算通过。重做五条红线反例，隐私检查含 `pytest tests/test_no_secrets.py` 和全仓扫描。阻断参考仓写入的测试使用隔离替身。

| 给产品负责人的结果 | 对应工程验证 | 交什么 |
|---|---|---|
| ① 精简前后对照 | 1、3、7 | 旧行为到新代码和实测用例的对应表、刻意改变的规则及理由、去掉哪些重复路径、跨平台与多行业样例结果 |
| ② 独立开源版本及隔离报告 | 2、4、5、6 | 可复现的候选版本、空环境运行记录、分户和误发反例、模拟旧任务连续运行记录、隐私与五条红线结果 |
| ③ 真实 DSH 运行证明 | 产品 DONE，复核 4、5、6 | 主控独立录屏、同批记录和一页总判定，列明真实与模拟范围、失败及缺证。任一项未过就退回 |

<a id="inventory"></a>

## 附录　老仓核心文件的首轮取舍

按主要去向逐一核对 105 个来源文件。1B–1E 从其中 34 个选取局部代码或改写行为，18 个留待 P2、10 个留待 P3 评估，43 个旧实现不迁。数字只统计旧仓来源，每个文件只列一次。新仓文件数依职责决定。“不迁”不代表私有版没有调用它。**不删除私有仓的任何文件。**

| 负责包或取舍 | 来源模块（省略 .py） | 取舍依据 |
|---|---|---|
| 1B · 工作区与运行边界 | `config`、`credentials`、`runtime`、`run_lock` | 提取进程归属、单写者和脱敏规则。重写配置读取，去掉全局目录、凭据搜索和按进程名清理。 |
| 1B · 对象、来源与存储 | `contracts`、`providers.base`、`adapters.xiaohongshu`、`db`、`m4_ingest`、`codes` | 保留证据定位、去重、冲突保护和本地发号。新建通用表和样例映射，去掉帖子专用主键、外部表依赖及行业兜底。 |
| 1C · 判定与重判 | `bsk_xhs_chain`、`recall_filter`、`borderline`、`admission`、`rejudge`、`claims`、`evidence_packet`、`timeval` | 拆出预筛、证据校验、时效、判定和重判。平台解析、行业词和联网调用分开。 |
| 1C · 任务与行业选择 | `discovery`、`packs.base`、`packs.rule_registry` | 保留任务条件与规则版本，改为每个工作区按任务加载。 |
| 1C · 运行限制 | `egress_gate`、`risk_guard`、`run_guard`、`note_ledger` | 保留默认关闭、停批、已读跳过、失败冷却。预算与状态按客户持久化。 |
| 1D · 审核、发送与反馈 | `review_apply`、`push_confirm`、`execution`、`tencent_outbox`、`stage_b_feedback`、`export`、`cli` | 保留操作归属、单次领取、回执和输出清洗。分开审核与授权，改用本地记录和模拟出口。 |
| 1E · 宿主与服务 | `serve`、`api_v1` | 只沿用起批、查询、审核等接口语义。去掉固定端口、外部服务探测及兼容路由。 |
| P2 · 真实采集与行业校准 | `providers.tikhub`、`cover_ocr`、`xhs_detail_comments`、`env_guard`、`discovery_route`、`packs.design_queries`、`packs.design_rules`、`packs.travel_rules`、`packs.travel_v0` | 真实驱动重验只读与预算。设计、旅游提炼成可移除示范包，图片和评论解析按样本验证。 |
| P2 · 真实排期与词表迭代 | `scheduler`、`early_stop`、`query_adapt`、`query_memory`、`query_pool`、`query_regen`、`query_stats`、`topic_seeds`、`experiment` | 只保留任务运行、记账和调词所需行为，复验导航重试与词表对账。 |
| P3 · 正式交付、诊断与话术 | `wecom_app`、`wecom_callback`、`wecom_merged_card`、`wecom_text`、`tencent_leads_sync`、`quota`、`exec_analysis`、`exec_store`、`llm_copy`、`agents` | 按明确授权接入真实通道，重验内容、话术、诊断和反馈。 |
| 不迁 · 平行流程与旧协议 | `acquire`、`acquire_v03`、`engine`、`pipeline`、`radar`、`sales_action`、`sales_action_v04`、`bsk_discovery`、`commercial`、`evidence`、`intent`、`scoring`、`semantic`、`verifier`、`service_semantics`、`vertical`、`source_plan`、`packs.__init__` | 不另建采集、判定、注册或销售动作流程。若发现独有必要规则，先补用例，再并回同一实现。 |
| 不迁 · 额外来源与专属依赖 | `providers.cache`、`providers.obc`、`providers.tavily`、`sources.tavily_public_web`、`sources.xhs_search`、`webssr`、`packs.aivideo_pack`、`packs.aivideo_rules`、`sample_data` | 不引入额外来源、硬编码行业或旧数据。样例重新合成。 |
| 不迁 · 旁路与额外能力 | `acceptance`、`anomaly`、`author_dedup`、`decision_rules`、`digest`、`enrichment`、`escalations`、`feedback_learning`、`field_copy`、`retrieval`、`session_ctx`、`stale_feedback`、`tencent_repair`、`tencent_trace_sync`、`trace`、`workflow` | 不移植跨任务全局作者去重、自动改规则、专用修表等功能。必要告警、追溯和统计在主流程记录。 |

**目录之外的补充。** 脚本按调用点取行为，重点追踪 `prod_sdr_run`、`m3_bsk_thin_chain`、`m4_ingest_cards`、`pack_round`、`design_hourly_round`、`flush_actions`、`wecom_callback_server`。旧的计划任务、守护进程和运维修复脚本不随开源版启动。插件与预设另查侧栏、宿主代理、命令、八个工具及其说明，第一期只接 1E 所列能力。P2 复验真实采集、导航失败重试和词表对账，P3 复验完整双入口与真实交付。
