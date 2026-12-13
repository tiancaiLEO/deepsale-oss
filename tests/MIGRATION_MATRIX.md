# 1A 迁移对照表 · 附录 1B–1E 选中的 34 个来源

**用途**　把已审施工文档里的取舍落成一张可核对的表：旧函数或断言 → 保留或修正的含义 → 负责包 → 新实现 → 新用例 → 实测结果。

**范围**　1A 只做基准。本文件不含任何生产代码，也不含任何实测结论。第 4–6 栏是施工计划，不是已完成事实。

## 证据等级

| 标记 | 含义 |
|---|---|
| `[结构]` | 主控只读核实过该符号存在。仅此而已。 |
| `[文档]` | 附录或 `EXECUTION_PLAN.md` §5.2 明确写了该行为。 |
| `[待核实]` | 附录未载该符号的确切语义。本表不替它编造断言，留给负责包先核实再实现。 |

**后三栏状态**　`新实现` 与 `新用例` 一律以 `计划：` 开头；`实测结果` 一律为 `待验`。改表时不得把计划写成结果。

## 对照表

| 旧函数或断言 | 保留或修正含义 | 负责包 | 新实现 | 新用例 | 实测结果 |
|---|---|---|---|---|---|
| `config:sheet_for` | 修正：只读本工作区显式配置的表信息，去掉全局目录、凭据搜索和按进程名清理。[结构][待核实] | 1B | 计划：`core/deepsale/workspace.py` | 计划：`tests/test_workspace_isolation.py` | 待验 |
| `credentials:get_credential` | 修正：仅从显式指定处取凭据，不回退搜索；保留脱敏规则。[结构][待核实] | 1B | 计划：`core/deepsale/workspace.py` | 计划：`tests/test_workspace_isolation.py` | 待验 |
| `runtime:SingleInstance` | 保留：单实例与进程归属判断；身份按工作区而不是按端口。[结构][文档] | 1B | 计划：`core/deepsale/runtime.py` | 计划：`tests/test_workspace_isolation.py` | 待验 |
| `run_lock:single_writer` | 保留：单写者锁，阻止两个进程同写一个工作区。[结构][文档] | 1B | 计划：`core/deepsale/runtime.py` | 计划：`tests/test_lead_codes.py` | 待验 |
| `contracts:SourceLocator` | 保留：证据定位由平台、对象类型与稳定来源标识共同确定。[结构][文档] | 1B | 计划：`core/deepsale/models.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `providers.base:SourceItem` | 保留：只读驱动返回的原始项，不含判定结论。[结构][文档] | 1B | 计划：`core/deepsale/drivers/base.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `adapters.xiaohongshu:XiaohongshuAdapter` | 修正：输出通用对象与扩展字段，不在主键里写平台专属字段。[结构][文档] | 1B | 计划：`core/deepsale/adapters/xiaohongshu.py` | 计划：`tests/test_platform_agnostic.py` | 待验 |
| `db:_stable_identity_keys` | 保留：区分评论与帖子。修正：内容哈希不得单独作为合并依据。[结构][文档] | 1B | 计划：`core/deepsale/store.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `m4_ingest:card_to_row` | 修正：入库前先规范对象类型，不再把一切都写成帖子。[结构][文档] | 1B | 计划：`core/deepsale/store.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `codes:issue` | 保留：工作区内事务发号；重跑沿用原编号。[结构][文档] | 1B | 计划：`core/deepsale/codes.py` | 计划：`tests/test_lead_codes.py` | 待验 |
| `bsk_xhs_chain:prefilter_list_item` | 保留：廉价预筛只看任务规则，不调用判官。[结构][文档] | 1C | 计划：`core/deepsale/prefilter.py` | 计划：`tests/test_prefilter.py` | 待验 |
| `recall_filter:filter_items` | 修正：召回过滤并入预筛职责，不另建一条并行流程。[结构][待核实] | 1C | 计划：`core/deepsale/prefilter.py` | 计划：`tests/test_prefilter.py` | 待验 |
| `borderline:worth_promoting` | 待核实：附录只把该模块列入判定与重判，边界语义须在 1C 动手前核实。[结构][待核实] | 1C | 计划：`core/deepsale/judge.py` | 计划：`tests/test_judge_contract.py` | 待验 |
| `admission:content_hash` | 修正：哈希只作辅助证据；不同来源的相同文案不得据此合并。[结构][文档] | 1C | 计划：`core/deepsale/admission.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `rejudge:queue` | 保留：技术失败进入重判队列，回写同一对象；已有人工结论受保护。[结构][文档] | 1C | 计划：`core/deepsale/rejudge.py` | 计划：`tests/test_rejudge.py` | 待验 |
| `claims:enforce_voice_in_source` | 保留：引用必须能回指原文，删掉原文即不合格。[结构][文档] | 1C | 计划：`core/deepsale/claims.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `evidence_packet:build_evidence_packet` | 保留：证据包校验，缺失信息标未知。[结构][文档] | 1C | 计划：`core/deepsale/evidence.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `timeval:compute` | 保留：时效计算。[结构][待核实] 单位与边界条件待核实。 | 1C | 计划：`core/deepsale/timeval.py` | 计划：`tests/test_judge_contract.py` | 待验 |
| `discovery:extract_task_spec` | 保留：任务条件固定进批次快照，供预筛与判定共用。[结构][文档] | 1C | 计划：`core/deepsale/tasks.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `packs.base:IndustryPack` | 保留：行业包与版本。[结构][文档] | 1C | 计划：`core/deepsale/packs/base.py` | 计划：`tests/test_pack_selection.py` | 待验 |
| `packs.rule_registry:active_rules` | 修正：按工作区与任务加载，去掉进程全局的当前行业。[结构][文档] | 1C | 计划：`core/deepsale/packs/registry.py` | 计划：`tests/test_pack_selection.py` | 待验 |
| `egress_gate:check` | 保留：外发前校验，默认关闭。[结构][文档] | 1C | 计划：`core/deepsale/gates.py` | 计划：`tests/test_risk_and_egress.py` | 待验 |
| `risk_guard:can_start_round` | 保留：停批判断放在实际调用前。[结构][文档] | 1C | 计划：`core/deepsale/gates.py` | 计划：`tests/test_risk_and_egress.py` | 待验 |
| `run_guard:on_failure` | 保留：失败冷却。[结构][文档] | 1C | 计划：`core/deepsale/gates.py` | 计划：`tests/test_risk_and_egress.py` | 待验 |
| `note_ledger:should_skip` | 保留：已读跳过，复用前复核时效。[结构][文档] | 1C | 计划：`core/deepsale/ledger.py` | 计划：`tests/test_risk_and_egress.py` | 待验 |
| `review_apply:_queue_action` | 修正：保存“仅审核”意图；重放不得沿用允许发卡的默认值。[结构][文档] | 1D | 计划：`core/deepsale/review.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `push_confirm:claim` | 保留：每个目标同一任务只被一个发送者领取。[结构][文档] | 1D | 计划：`core/deepsale/delivery.py` | 计划：`tests/test_delivery.py` | 待验 |
| `execution:start` | 待核实：执行入口与本实例归属的关系须在 1D 动手前核实。[结构][待核实] | 1D | 计划：`core/deepsale/delivery.py` | 计划：`tests/test_delivery.py` | 待验 |
| `tencent_outbox:enqueue` | 保留：写表出口入队；补表只补表，不触发发卡。[结构][文档] | 1D | 计划：`core/deepsale/sinks/table.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `stage_b_feedback:parse_feedback` | 修正：A 已联系、B 未联系、C 不感兴趣、D 已成单；撤销授权是独立动作，不是 B。[结构][文档] | 1D | 计划：`core/deepsale/feedback.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `export:_safe_cell` | 保留：CSV 单元格清洗；只导出已通过项。[结构][文档] | 1D | 计划：`core/deepsale/export.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |
| `cli:cmd_review` | 保留：CLI 人审走同一业务入口，不另写一套判断。[结构][文档] | 1D | 计划：`core/deepsale/cli.py` | 计划：`tests/test_cli_review.py` | 待验 |
| `serve:do_POST` | 修正：只沿用起批、查询、审核语义；去掉固定端口与外部服务探测。[结构][文档] | 1E | 计划：`core/deepsale/service.py` | 计划：`tests/test_host_isolation.py` | 待验 |
| `api_v1:funnel` | 修正：漏斗按 A 已联系、D 已成单统计，不再用 A 计成单。[结构][文档] | 1E | 计划：`core/deepsale/stats.py` | 计划：`tests/test_sample_contract.py`（样例契约） | 待验 |

## 刻意修正的旧行为

| 旧行为 | 新口径 | 依据 |
|---|---|---|
| `m4_ingest.card_to_row` 把对象类型固定写成帖子 | 入库前按来源规范对象类型 | 附录 1B；`EXECUTION_PLAN.md` §5.2 |
| 旧漏斗用 A 计成单 | A 只表示已联系，成单看 D | 附录 1D；1A 验收行 |
| `review_apply._queue_action` 不保存仅审核意图 | 每个出口单独授权，重放不改授权范围 | 附录 1D；§5.2 审核与交付 |
| `rule_registry` 假定一进程一个行业 | 按工作区与任务加载包与版本 | 附录 1C；§5.2 行业由任务选择 |
| 内容哈希可直接当作合并依据 | 哈希不作唯一合并键，按平台、对象类型、稳定来源标识去重 | §5.2；附录 1C |

## 推迟与不迁

数量与分流直接引用附录，不在此重复取舍依据。

| 去向 | 数量 | 引用 |
|---|---|---|
| 本期 1B–1E | 34 | 本表，见上方 34 行 |
| 推迟 P2 | 18 | 附录“P2 · 真实采集与行业校准”“P2 · 真实排期与词表迭代” |
| 推迟 P3 | 10 | 附录“P3 · 正式交付、诊断与话术” |
| 不迁 | 43 | 附录“不迁 · 平行流程与旧协议”“不迁 · 额外来源与专属依赖”“不迁 · 旁路与额外能力” |

<!-- inventory-check: 34 + 18 + 10 + 43 = 105 -->

## 本包自查

- 只动 `.gitignore` 与 `tests/`。未写生产代码，未改主控文档。
- 34 行覆盖 1B–1E。`[待核实]` 只出现在附录未载具体语义处，未补写断言，数量见下方核对行。
- 样例输入与人工预期分目录存放：`tests/fixtures/` 与 `tests/expected/`。
- 隐私检查覆盖跟踪文件与候选新文件，路径与内容同查。

<!-- evidence-gaps: 6 rows marked 待核实 -->
