# 1A 迁移对照表 · 附录 1B–1E 选中的 34 个来源

**用途**　从[施工清单](../PHASE1_TASKS.md#inventory)追溯到负责包、计划实现、验证用例和结果。

**范围**　1A 只核对取舍和预期。后续每包通过复验时，再写入实际实现、测试路径和结果。

## 证据等级

| 标记 | 含义 |
|---|---|
| `[静态]` | 主控只读核对了旧源码。行号对应盘点时的版本，目标行为须由后续包验证。 |
| `[结构]` | 该符号存在。仅此而已。 |
| `[文档]` | 附录或 `EXECUTION_PLAN.md` §5.2 明确写了该行为。 |
| `[待核实]` | 附录未载该符号的确切语义。本表不替它编造断言，留给负责包先核实再实现。 |

## 对照表

| 旧函数或断言 | 保留或修正含义 | 负责包 | 新实现 | 新用例 | 实测结果 |
|---|---|---|---|---|---|
| `config:sheet_for` | 旧版查行业表映射，空包回落固定行业，未知包或未绑定表会报错。改为按工作区和任务显式选表，缺配置只阻止写表，本地仍可运行。[静态] 33–41 | 1B | `core/deepsale/workspace.py` | `tests/test_workspace_isolation.py` · `tests/test_b2_delivery.py` | 已验（1B，`6e81185`，无腾讯表配置照常本地入库发号） |
| `credentials:get_credential` | 旧版先读环境再查默认文件，找不到就返回空值。改为只读本工作区指定的凭据，缺失时禁用相应出口。[静态] 57–70 | 1B | `core/deepsale/workspace.py` | `tests/test_workspace_isolation.py` · `tests/test_b1_regressions.py` · `tests/test_b2_delivery.py` | 已验（1B，`6e81185`，仅读本工作区 `secrets.env`，跨户与越界链接拒绝） |
| `runtime:SingleInstance` | 保留实例锁及进程归属核验，按工作区区分实例。端口相同不能证明进程归属。[文档] | 1B | `core/deepsale/runtime.py` · `core/deepsale/service.py` | `tests/test_workspace_isolation.py` · `tests/test_b1_peer_proof.py` · `tests/test_coexistence.py` | 已验（1B，`6b8e8e1` / `6e81185`，模拟旧实例零请求，端口冲突与错配拒连） |
| `run_lock:single_writer` | 保留：单写者锁，阻止两个进程同写一个工作区。[文档] | 1B | `core/deepsale/runtime.py` · `core/deepsale/store.py` | `tests/test_workspace_isolation.py` · `tests/test_lead_codes.py` · `tests/test_b2_contract.py` | 已验（1B，`6e81185`，并发首开/发号/跨进程首开零错误） |
| `contracts:SourceLocator` | 保留：证据定位由平台、对象类型与稳定来源标识共同确定。[文档] | 1B | `core/deepsale/models.py` | `tests/test_sample_contract.py` · `tests/test_ingest_sample.py` · `tests/test_b2_contract.py` | 已验（1B，`6e81185`，主表与模型 0 小红书专属字段） |
| `providers.base:SourceItem` | 保留：只读驱动返回的原始项，不含判定结论。[文档] | 1B | `core/deepsale/drivers/base.py` · `core/deepsale/ingest.py` | `tests/test_ingest_sample.py` · `tests/test_b2_contract.py` | 已验（1B，`6e81185`，付费与写操作驱动默认闭闸拦截） |
| `adapters.xiaohongshu:XiaohongshuAdapter` | 修正：输出通用对象与扩展字段，不在主键里写平台专属字段。[文档] | 1B | `core/deepsale/adapters/xiaohongshu.py` · `core/deepsale/adapters/__init__.py` | `tests/test_ingest_sample.py` · `tests/test_b2_delivery.py` | 已验（1B，`6e81185`，帖子/评论/通用岗位共用 `LeadSignal` 与扩展字段） |
| `db:_stable_identity_keys` | 旧版评论用自身标识或来源定位，帖子还可按规范链接匹配。新主键按平台、对象类型及稳定来源标识区分，评论不能按父帖合并。[静态] 395–427 | 1B | `core/deepsale/store.py` | `tests/test_ingest_sample.py` · `tests/test_b2_contract.py` · `tests/test_b2_delivery.py` | 已验（1B，`6e81185`，7 次观察入 6 对象，同帖两评论独立，同文异源不合并） |
| `m4_ingest:card_to_row` | 修正固定写入帖子类型的行为。沿用同模块 `_upsert_one` 对已有人审结论的保护，重跑保留原编号和批次关联。[静态] 122、218–241 | 1B | `core/deepsale/store.py` · `core/deepsale/ingest.py` | `tests/test_ingest_sample.py` · `tests/test_b2_contract.py` · `tests/test_b2_delivery.py` | 已验（1B，`6e81185`，规范对象类型入库，重跑保留原编号、历史批次与既有决定） |
| `codes:issue` | 保留：工作区内事务发号；重跑沿用原编号。[文档] | 1B | `core/deepsale/codes.py` · `core/deepsale/store.py` | `tests/test_lead_codes.py` · `tests/test_b2_contract.py` · `tests/test_b2_delivery.py` | 已验（1B，`6e81185`，两户 `DS-000001` 独立发号与决定，失败事务回滚不跳号） |
| `bsk_xhs_chain:prefilter_list_item` | 保留：廉价预筛只看任务规则，不调用判官。[文档] | 1C | `core/deepsale/prefilter.py` | `tests/test_prefilter.py` | 已验（1C，`6485aa2`，广告/全职岗位给出明确拒因，0 模型调用） |
| `recall_filter:filter_items` | 旧版按标题排噪，返回保留项和过滤数。并入任务所选行业包的预筛，保留过滤计数。[静态] 66–74 | 1C | `core/deepsale/prefilter.py` | `tests/test_prefilter.py` | 已验（1C，`6485aa2`，保留项/被拒项与过滤计数一致） |
| `borderline:worth_promoting` | 仅因软性理由被拒且有买方求助时允许复核。明确反证、招聘或卖方信号均阻止提升。复核仍须过证据检查和人审。[静态] 65–85 | 1C | `core/deepsale/judge.py` | `tests/test_judge_contract.py` · `tests/test_p1c_repair_judge.py` | 已验（1C，`6485aa2`，仅在判定层执行，强制要求 VERIFIED 买方证据，拦截招聘/卖方/空 claims/`in-house` 反例） |
| `admission:content_hash` | 旧版对标题和正文生成摘要。新缓存还要区分工作区、任务条件、规则和判官版本，使用前复核时效。摘要不决定对象身份。[静态] 42–43 [文档] | 1C | `core/deepsale/admission.py` · `core/deepsale/store.py` | `tests/test_judge_contract.py` · `tests/test_p1c_repair_judge.py` | 已验（1C，`6485aa2`，含平台/对象类型与有效任务条件，复用前复核时效，命中落库且 0 额外模型调用） |
| `rejudge:queue` | 旧版从拒绝中挑技术失败，`_apply` 按帖子更新。改为单列技术失败，按工作区、对象及版本回写，写前再查人审决定与交付记录。[静态] 78–93、156–195 | 1C | `core/deepsale/rejudge.py` · `core/deepsale/store.py` | `tests/test_rejudge.py` · `tests/test_p1c_repair_judge.py` | 已验（1C，`6485aa2`，仅处理 `needs_rejudge`，非失败项与已有人审/交付项硬拒绝且 0 模型调用） |
| `claims:enforce_voice_in_source` | 保留：引用必须能回指原文，删掉原文即不合格。[文档] | 1C | `core/deepsale/claims.py` | `tests/test_judge_contract.py` | 已验（1C，`6485aa2`，删改原文引用片段即校验失败） |
| `evidence_packet:build_evidence_packet` | 保留：证据包校验，缺失信息标未知。[文档] | 1C | `core/deepsale/evidence.py` | `tests/test_judge_contract.py` | 已验（1C，`6485aa2`，禁用状态键硬拒绝，区分 `VERIFIED`/`INFERRED`/`UNKNOWN` 与 `structured_city` 来源） |
| `timeval:compute` | 按任务指定的当地时区和发布日期解释相对时间，日期无法确定时标未知。超过需求截止判过期，超过最晚销售行动时间但尚未过期时标紧急。时间规则随行业包加载。[静态] 336–447 | 1C | `core/deepsale/timeval.py` | `tests/test_judge_contract.py` | 已验（1C，`6485aa2`，注入固定时钟，`valid`/`urgent`/`expired`/`unknown` 全部通过） |
| `discovery:extract_task_spec` | 保留：任务条件固定进批次快照，供预筛与判定共用。[文档] | 1C | `core/deepsale/tasks.py` | `tests/test_pack_selection.py` · `tests/test_p1c_repair_judge.py` | 已验（1C，`6485aa2`，目标/平台/包版本/有效任务指纹/城市/时效固化为不可变 `TaskSpec`） |
| `packs.base:IndustryPack` | 保留：行业包与版本。[文档] | 1C | `core/deepsale/packs/base.py` | `tests/test_pack_selection.py` · `tests/test_p1c_repair_packs_and_store.py` | 已验（1C，`6485aa2`，不可变包定义与 `MappingProxyType` 规则指纹） |
| `packs.rule_registry:active_rules` | 修正：按工作区与任务加载，去掉进程全局的当前行业。[文档] | 1C | `core/deepsale/packs/registry.py` | `tests/test_pack_selection.py` · `tests/test_p1c_repair_packs_and_store.py` | 已验（1C，`6485aa2`，两户同名异规则包并发隔离、移走示范包可跑新包、越界包名零探测） |
| `egress_gate:check` | 保留：外发前校验，默认关闭。[文档] | 1C | `core/deepsale/gates.py` · `core/deepsale/state.py` | `tests/test_risk_and_egress.py` · `tests/test_p1c_repair_gates.py` | 已验（1C，`6485aa2`，默认闭闸、20 线程并发原子预留 0 超支/0 泄漏、结算扣 `spent`、重启可对账） |
| `risk_guard:can_start_round` | 保留：停批判断放在实际调用前。[文档] | 1C | `core/deepsale/gates.py` · `core/deepsale/state.py` | `tests/test_risk_and_egress.py` · `tests/test_p1c_repair_gates.py` | 已验（1C，`6485aa2`，日上限/冷却/撞墙停批跨重启保留，并发写 `risk_hits` 单调不回退） |
| `run_guard:on_failure` | 环境异常另行处理。同一错误连续出现时暂停并上报，连续失败达到重试上限时停止。[静态] 103–140 | 1C | `core/deepsale/gates.py` | `tests/test_risk_and_egress.py` · `tests/test_p1c_repair_gates.py` | 已验（1C，`6485aa2`，区分连续同错与总连续失败，交替错码不误停，阈值跨重启保留） |
| `note_ledger:should_skip` | 已读记录在有效期内跳过，失败记录在冷却期内跳过，失效来源停止重开。按工作区保存，独立于判定缓存。[静态] 113–131 | 1C | `core/deepsale/ledger.py` · `core/deepsale/state.py` | `tests/test_risk_and_egress.py` | 已验（1C，`6485aa2`，按工作区持久化，独立于判定缓存，跨户零串台） |
| `review_apply:_queue_action` | 修正：保存“仅审核”意图；重放不得沿用允许发卡的默认值。[文档] | 1D | `core/deepsale/review.py` | `tests/test_review_and_export.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，保存 `review_only` 意图；离线 `replay` 强制显式 `actor="human"`；重放不扩授权、不默认发卡） |
| `push_confirm:claim` | 保留：每个目标同一任务只被一个发送者领取。[文档] | 1D | `core/deepsale/delivery.py` | `tests/test_delivery.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，20 独立连接并发 `execute_delivery` 严格 1 送达 / 19 抑制、0 错误） |
| `execution:start` | 旧版优先读表，缺记录时查本地，会按编号猜行业并使用默认接收人。保留未批和已交付拦截，改由本地记录及针对目标、版本的明确授权决定交付。[静态] 288–436 | 1D | `core/deepsale/delivery.py` | `tests/test_delivery.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，凭本地人工通过与目标/版本绑定授权交付；发送前实时重算 `material_hash` 并校验 `actor="human"` 与 `scope="im_card"`） |
| `tencent_outbox:enqueue` | 保留：写表出口入队；补表只补表，不触发发卡。[文档] | 1D | `core/deepsale/sinks/table.py` · `core/deepsale/sinks/__init__.py` | `tests/test_feedback_and_sinks.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，单向写表出站盒同事务原子领取与归属/哈希校验，补表不发卡，10 连接并发严格写 1 行） |
| `stage_b_feedback:parse_feedback` | 沿用 A 已联系、B 未联系、C 不感兴趣、D 已成单。撤销授权单独处理，保留已交付事实。[静态] 10–26 [文档] | 1D | `core/deepsale/feedback.py` | `tests/test_feedback_and_sinks.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，四态口径准确，拦截否定成单；撤销授权独立处理并保留已交付事实） |
| `export:_safe_cell` | 保留：CSV 单元格清洗；只导出已通过项。[文档] | 1D | `core/deepsale/export.py` | `tests/test_review_and_export.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，仅导出人工 `pass` 项；CSV 单元格、动态表头及零宽/NUL 前缀均转义，扩展键不覆盖规范列；单文件 HTML 无外链） |
| `cli:cmd_review` | 保留：CLI 人审走同一业务入口，不另写一套判断。[文档] | 1D | `core/deepsale/cli.py` | `tests/test_cli_review.py` · `tests/test_p1d_repair_blockers.py` | 已验（1D，`6342c3a`，复用同一审核/交付入口；未注册客户零建库拒绝、空 `--actor` 拒绝、`--code`/`--task` 绑定核验） |
| `serve:do_POST` | 修正：只沿用起批、查询、审核语义；去掉固定端口与外部服务探测。[文档] | 1E | `core/deepsale/service.py` · `core/deepsale/launcher.py` · `plugin/src/node/index.js` · `plugin/src/node/ops.js` | `tests/test_host_isolation.py` · `tests/test_stats_and_service.py` · `tests/test_p1e_repair_blockers.py` | 已验（1E，`6c92265`，动态回环端口且硬禁 8520、同连接 HMAC 挑战防替身/重连、跨户 Header/Body/Query 403、HTTP Framing 防走私、真实隔离 `dsh web` 四场景 42/42） |
| `api_v1:funnel` | 修正：漏斗按 A 已联系、D 已成单统计，不再用 A 计成单。[文档] | 1E | `core/deepsale/stats.py` · `core/deepsale/cli.py` · `plugin/src/node/agent.js` | `tests/test_stats_and_service.py` · `tests/test_host_isolation.py` | 已验（1E，`6c92265`，纯本地 SQLite 统计；`A` 仅计 `contacted` 绝不计 `deal`，`D` 计 `deal`；CLI、HTTP、侧栏与 `/deepsale-status` 四处口径一致） |

## 刻意修正的旧行为

| 旧行为 | 新口径 | 依据 |
|---|---|---|
| `m4_ingest.card_to_row` 把对象类型固定写成帖子 | 入库前按来源规范对象类型 | 附录 1B；`EXECUTION_PLAN.md` §5.2 |
| 旧漏斗用 A 计成单 | A 只表示已联系，成单看 D | `api_v1.funnel` 和 `stage_b_feedback` |
| `review_apply._queue_action` 不保存仅审核意图 | 每个出口单独授权，重放不改授权范围 | 附录 1D；§5.2 审核与交付 |
| `rule_registry` 假定一进程一个行业 | 按工作区与任务加载包与版本 | 附录 1C；§5.2 行业由任务选择 |
| 旧判定使用标题与正文摘要 | 判定缓存加入工作区和规则等条件，对象去重另用稳定标识 | `admission.content_hash`、`db._stable_identity_keys` 和 §5.2 |
| 超时被记作拒绝再重判 | 超时单列待重判，只从质量拒绝率剔除 | 附录 1C |
| 空行业包回落固定行业，未绑定表时报错 | 任务明确选包，无表仍可在本地运行 | `config.sheet_for` 和 §5.2 |

## 推迟与不迁

数量与分流直接引用附录，本表只做指引，不重复取舍依据。34 行与附录 1B–1E 的模块归属由测试逐条比对，不在此手抄计数。

| 去向 | 引用 |
|---|---|
| 本期 1B–1E | 本表上方 34 行 |
| 推迟 P2 | 附录“P2 · 真实采集与行业校准”“P2 · 真实排期与词表迭代” |
| 推迟 P3 | 附录“P3 · 正式交付、诊断与话术” |
| 不迁 | 附录“不迁 · 平行流程与旧协议”“不迁 · 额外来源与专属依赖”“不迁 · 旁路与额外能力” |
