# 第二期 2A · 离线全流程与客户私有偏好使用说明

本阶段只提供**离线样例源 + 离线样例判官 + 本地模拟出口**，不连接真实平台、真实模型、企微/飞书或任何外部业务服务；所有真实集成在 2B 之后按阶段接入。接口与侧栏均沿用同一工作区 SQLite 主账本与同源代理 `/deepsale/api/v1`。

## 启动隔离实例

```powershell
# 1. 在本工作区外的隔离目录创建显式实例根
$root = "<绝对路径，仅本次隔离测试使用>"

# 2. 启动引擎（仅绑定 127.0.0.1 动态端口，不占用保留端口）
.venv\Scripts\python.exe -B -m deepsale.service --root $root --mode self-hosted

# 3. 侧栏插件从显式环境变量读取本工作区，不读取默认 DSH 配置
#    DEEPSALE_WORKSPACE_DIR=<实例根>/workspaces/default
```

在真实 DSH 宿主中安装插件时，请始终使用独立的 `DSH_HOME`、`DSH_AGENTS_HOME` 和全新浏览器配置。

## 控制台接口（全部经同源代理）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/packs` | 动态发现内置与工作区行业包及版本，排除模板与内部样例包，无默认回退 |
| GET | `/api/v1/workspace` | 本地工作区目录、`deepsale.db` 路径与大小、`exports/` 导出历史（路径可复制，不返回密钥） |
| GET | `/api/v1/readiness` | 就绪体检：如实标识离线样例/未接入能力与熔断状态；风险事实源为 `gates.RiskGuard` 的 `run/risk.json` |
| POST | `/api/v1/risk/resume` | 显式 `actor=human` 人工解除熔断；不清空额度、冷却、当日计数与累计命中，异常状态仍拒绝放行 |
| POST | `/api/v1/runs` | 立即返回 `run_id`；仅支持 `source=sample` 与显式行业包；按工作区互斥并冻结任务与包版本 |
| GET | `/api/v1/runs`、`/api/v1/runs/{id}` | 阶段、计数、异常与结果；重启后遗留任务明确标记 `interrupted` |
| POST | `/api/v1/runs/{id}/stop` | 中途停止；已入库/已判计数保留 |
| GET | `/api/v1/rejudge/queue`、POST `/api/v1/rejudge/run` | 仅技术失败项；复用原任务/版本与 `rejudge.apply`；已人审/交付/过期版本不覆盖 |
| GET | `/api/v1/deliveries` | 待推送/待执行/失败/待核对/已模拟交付列表，预览内容与版本 |
| POST | `/api/v1/deliveries/authorize` | 显式选择本地模拟目标、预览内容、`actor=human` + 布尔 `confirm=true` 后仅走本地模拟出口（可选 `execute=false` 生成待执行任务） |
| POST | `/api/v1/deliveries/{id}/execute` | 执行待执行/重试任务：一律要求 `actor=human` + 布尔 `confirm=true`，可带 `target` / `content_revision` 校验；仅本地模拟出口 |
| POST | `/api/v1/deliveries/{id}/cancel` | 撤销待推送授权；已模拟交付不可撤销 |
| POST | `/api/v1/deliveries/{id}/feedback` | 已模拟交付后登记 A/B/C/D；A 不计成交，仅 D 计成交，重复回执不重复累计 |
| GET/POST | `/api/v1/packs/{pack}/preferences` | 读取/保存五项选填客户私有偏好（编辑、清空、留空零侵入）；写入需显式 `actor=human` + 布尔 `confirm=true` |
| GET | `/api/v1/packs/{pack}/suggestions` | 服务端按当前工作区包重算 `pending_suggestions`（≥2 次、自动去噪） |
| POST | `/api/v1/packs/{pack}/suggestions/confirm` | 仅接受显式勾选的有效建议 ID；遗漏/空勾选不会退化成全量应用；不采信客户端伪造 `profile` |
| GET | `/api/v1/leads` | 支持 `state`、`task_id`、`pack`（`name@version`）、`batch_id`、`limit` 筛选 |
| POST | `/api/v1/export` | 导出真实 CSV/HTML 到工作区 `exports/`，并在 `/workspace` 导出历史可查 |

审核路由为 `POST /api/v1/leads/{code}/review`：普通通过默认 `scope=review_only`，只进入待推送，不隐式授权或发卡；快捷与自定义拒因通过 `reason_code` / `reason_text` 入库。
审核请携带所见 `task_id` 与 `content_revision`；服务端拒绝过期版本，兼容旧调用在未带版本时仅按 `rev-1` 处理，不能批准未见的新版本。若声明 `batch_id`，服务端会联查该批次的任务、来源与内容，错配拒绝且零写入。自定义拒因使用 `reason_code=human_reject`；无有效业务拒因的噪声文本不会生成建议。
审核未带 `batch_id` 时，服务端在同一事务内按任务、来源与当前内容确定实际观察批次并持久化；预览、授权、交付与导出统一复用该批次，不再回退 `first_batch_id`。`/rejudge/run` 仅在请求体完全缺少 `task_id` 时允许全量；显式空白、空串或 `null` 返回 400 且零改写。同一 `task_id` 跨包起批后重判按失败项所属原批次匹配回放材料，不取“最后一次任务回放”。

交付标识约定：`execute` / `cancel` 只接受明确的 `task-N` 或 `auth-...` 标识；`feedback` 只接受交付标识（`delivery-N` 或数字 `delivery_id`）。请求中声明的 `target`、`content_revision`、`payload_hash` 先于任何状态变化校验，错配返回 4xx 且零写入。仅当服务端确认授权后材料损坏时才阻断任务并返回 409，不会同时报告成功。线索库的导出固定包含当前工作区全部已通过项（不受界面状态/任务/包筛选影响），界面与导出回执会明确标注该范围；已模拟交付线索在待推送卡和线索库都可直接登记 A/B/C/D 快捷回执。
任务标识严格匹配 `task-[1-9][0-9]*`（拒绝 `task-0_1`、符号、空白等整数别名）；`/export` 若指定 `task_id` 或 `object_keys`，回执 `scope=filtered` 并如实说明对应筛选范围，仅无筛选时才标记 `workspace_all_approved`。偏好确认时已确认建议会按当前有效拒因统计刷新出现次数并按频次重新排序，未勾选的新建议不会被自动写入；8 条上限内如实返回生效/未生效 ID。

## 客户私有偏好规则

- 五项：协作方式（`work_mode`）、签约与开票主体（`contract_entity`）、明确不接的细分品类或服务形态（`excluded_subtypes`）、最低客单价红线（`min_budget_note`）、其他明确地域或硬性资质红线（`extra_exclusions`）。
- 全部选填：留空不产生任何覆盖文件或额外限制。
- 所有编译提示词都附带 `EXPLICIT_ONLY` 防误杀护栏：仅作者原文明确写出禁忌条件才排除，未写明只在 `missing_fields`/`unknowns` 提醒，绝不因路人评论或竞争吐槽拒单。
- 已确认建议最多保留 8 条，客户底线提示词优先置顶；配置只写入当前工作区 `config/feedback_overrides/<pack>.json`，不修改公共行业包。
- 新批使用新规则指纹；旧批判定与重判队列按原指纹保护，过期版本重判会被跳过。
- 已确认建议按稳定 `suggestion_id` 合并并更新计数，不会重复写入同义提示；五项底线优先置顶并按有效频次控制在 8 条以内，接口返回实际生效与未生效 ID，侧栏据实显示。切包会立即清空旧表单并丢弃过期响应，当前包版本绑定完成前禁止保存。

## 离线回放边界与合成对照

离线样例判官只使用可控合成判定材料，不调用真实模型。真实提示词入口 `prompt_builder.build_judge_messages` 会把客户私有偏好与 EXPLICIT-ONLY 防误杀总则送入系统提示，判定入口 `judge.decide_disposition` 使用受控合成材料运行；回归测试以“显式写明公对公/驻场”与“未提及签约主体/工作方式”的成对合成样例证明显式冲突可被拒绝、未提及只保留缺失项且不被关键词硬杀。该回放不能替代 2B 的真实模型效果验收，`/api/v1/readiness` 的 `judge.boundary` 已明确标注此边界。

## 侧栏五视图

P2B-1 起侧栏固定为 `任务`、`线索处理`、`线索库`、`数据看板`、`设置` 五段导航（视觉/交互对标老 DeepSale 插件；后端与行为口径不变）：`任务`（选包/自然语言目标/城市/高级折叠选项/起批/进度/停止，主界面不显示内部 ID 与机器指标）；`线索处理`（待审核/待推送/已推送 2C 占位；审核抽屉证据/链接/未知项/`通过`与`拒绝`+选填自然语言原因/待重判提示与一键重判；推送卡片本地模拟目标/二次确认/执行/取消/重试/A-D 回执）；`线索库`（对已加载 ≤500 条线索的前端本地搜索与范围说明、状态/任务/包筛选、原帖链接、CSV/HTML 导出，导出固定为全工作区已通过项）；`数据看板`（漏斗、计数与回执，缺失显示 `—`）；`设置`（连接与工作区、来源与就绪/BSK 限额、付费源默认关闭与预算、模型连通、本机数据与导出历史、五项偏好与建议勾选、关键词调词折叠区）。窄屏自适应，加载/空态/错误均有反馈，来源链接仅允许 `http(s)`；诊断与机器字段仅放默认折叠详情或设置，不展示密钥与私有绝对路径。

## 本地模拟出口说明

所有交付记录的目标限定为 `simulated_local`，响应始终标记 `simulated=true`、`real_outbound=false` 并附带“无真实外发”提示；不伪造企微/飞书成功。待执行/重试的二次确认面板会展示并锁定实际目标、内容与版本，切换目标或版本会使确认失效并需重新核对。

风险体检读取无副作用，不会重写正常 `run/risk.json`；异常存储（损坏 JSON 或字段类型错误）保持原文件并 fail-closed，人工恢复以原子校验拒绝并返回 409。
风险状态中的 `day` 必须是有效的 `YYYY-MM-DD` 日期，`resumed_at` / `last_round_at` 必须是可解析时间；无效日期或损坏状态一律判定异常且人工恢复拒绝，原文件保持不变。
