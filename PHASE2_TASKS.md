# 第二期施工明细 · 全链路功能/接口/按钮对齐与 2A–2F 规范（排在 Phase 1.1 之后）

[阶段 1.1 审批单](phase1_1_design.md) · [第二期审批单 v3](phase2_design.md) · [产品规划](EXECUTION_PLAN.md) · [第一期终验报告](docs/verification/1F.md)

**开工前提**　先完成 [阶段 1.1](phase1_1_design.md)（高客单深度意图判定与持续校准底座、4 包跨包稳定盲评达标）并合并 `main`；本期直接复用阶段 1.1 交付的 `prompt_builder.py`、`llm_judge.py`、`feedback_profile.py` 与纯声明式行业包，且须等产品负责人最终确认本期审批单后开工。全程继续执行三方分离治理：**DSH（OpenCode Go · DeepSeek V4.1 Flash Max）施工 → 独立只读 Antigravity Review 红队闸门 → 总控干净副本独立复验**。

---

## 一、全流程链路核对表（防脱节总图：用户动作 → 后端支撑 → 侧栏界面/按钮）

每个环节写死上下游接口与前端动作，避免“房子建好后再拆墙补线”：

| 用户流程环节 | 后端模块与 HTTP 接口（全部经 `/deepsale/api/*` 同源代理） | 前端侧栏界面 / 关键按钮与展示 | 落地子阶段 |
|---|---|---|---|
| **0. 就绪检查与数据存放** | `GET /api/v1/workspace`（返回模式/客户/工作区目录/`deepsale.db` 路径与大小/`exports/` 路径与历史导出文件，**零明文密钥**）；`GET /api/v1/readiness`（模型/BSK 登录态/TikHub 开关与预算余量/企微飞书配置/风控熔断状态）；`POST /api/v1/settings/test-llm`；`POST /api/v1/sinks/test`；`POST /api/v1/risk/resume` | **「设置」视图**：① 本机数据存放卡片（展示工作区目录、`deepsale.db`、`exports/` 路径 + 一键复制）；② 判官/抓取源（BSK 免费 / TikHub 付费+预算上限）/IM 通道配置状态与测试按钮；③ BSK 未登录提示（给出隔离登录指引）；④ 触发风控熔断时显示原因 + **「人工解除熔断」按钮** | **2A** 骨架与数据路径展示 → **2B** 接真判官/BSK/TikHub/熔断恢复 → **2C** 接 IM 连通测试 |
| **1. 提需求与选行业包** | `GET /api/v1/packs`（列出内置+工作区行业包、版本及 `draft/trial/active` 状态）；2D 增加「深潜销售」Preset + `deepsale_run` 对话工具 | **「任务」视图**：选行业包（显示正式/试用标签）、写目标与城市、选抓取源（样例 / BSK 免费 / TikHub 付费）、**「开始跑批」按钮** | **2A** 侧栏 → **2D** 对话 Preset |
| **2. 后台异步抓取与随时停止** | `POST /api/v1/runs`（异步启动后台跑批立即返回 `run_id`，防止真抓+真判超时）；`GET /api/v1/runs` 与 `GET /api/v1/runs/{run_id}`（实时阶段与计数）；`POST /api/v1/runs/{run_id}/stop`（写 `stop.flag` 优雅停止）；`drivers/xhs_bsk.py`、`drivers/xhs_tikhub.py`、`env_guard.py`、`query_planner.py` | **「任务」视图运行条**：实时阶段进度（`抓取中 → 预筛 → 判官中 → 完成/已停止/熔断`）+ 已抓/预筛/已判计数 + **「立即停止」按钮**（刷新页面不丢状态） | **2A** 异步运行框架与 UI → **2B** 接真 BSK / TikHub |
| **3. 预筛、真判官与待重判救回** | `llm_judge.py`（纯 stdlib 调 OpenAI 兼容 API，读工作区 `secrets.env`，复用 1C 证据核验与缓存）；`GET /api/v1/rejudge/queue`；`POST /api/v1/rejudge/run`（复用 1C `rejudge.apply`，只重判技术失败项） | **「待审核」顶部提示条**：有超时/解析失败项时显示「N 条待重判」+ **「一键重试判定」按钮** | **2A** 接口与 UI 按钮 → **2B** 接 Magpie `DeepSeek V4.1 Flash` 真判官 |
| **4. 侧栏人工审核与拒因采集** | 复用 1E `GET /api/v1/leads`、`POST /api/v1/leads/{code}/review`（强制 `actor="human"`，记录 `reject_reason` 供调词与标错校准） | **「待审核」视图**：线索编号、平台标签、原帖链接、原文引用证据、未知项、**「通过（进入待推送）」按钮**、**「拒绝」按钮 + 快捷拒因标签**（同行广告/全职求职/非目标城市/过期/预算不符/自定义） | **2A** 完整交付 |
| **5. 待推送确认与真实发卡** | `GET /api/v1/deliveries`（待推送/已推送/失败/待核对列表）；`POST /api/v1/deliveries/authorize`（生成或校验待推送单）；`POST /api/v1/deliveries/{id}/execute`（挂载 1D 单领防重发 + 实时 `material_hash` + `sinks/wecom.py` / `sinks/feishu.py`）；`POST /api/v1/deliveries/{id}/cancel`；`GET /api/v1/leads/{code}/copy`（生成只读话术） | **「待推送」视图**：列出已通过线索及对话 `deepsale_push` 建的待确认单；每条支持选出口目标（企微/飞书）、预览/一键生成话术、**「确认推送执行卡」按钮（含二次确认弹窗）**、**「取消」按钮**；发送明确失败显示 **「重试」按钮**，状态不明显示「待核对（禁止盲发）」 | **2A** 队列/弹窗/取消骨架 → **2C** 接真企微/飞书发卡 → **2D** 接话术与对话建单 |
| **6. 线索库、本地导出与回执漏斗** | 复用 1E `POST /api/v1/export`（落盘工作区 `exports/*.csv` 与 `*.html`）+ `GET /api/v1/funnel`；新增 `POST /api/v1/deliveries/{id}/feedback`（复用 1D `feedback.py` 防重与防否定成单） | **「线索库」视图**：按状态/任务/行业包筛选；**「导出 CSV / HTML」按钮**（返回本机路径并可复制）；已推送线索卡片提供 **A（已联系）/ B（未联系）/ C（不感兴趣）/ D（已成单）快捷回执按钮**（Webhook 用户无需回调也能闭环漏斗） | **2A** 线索库/导出/快捷回执与漏斗联动 |
| **7. 定时自动跑批与拒因调词迭代** | `scheduler.py` + `GET/POST/PATCH/DELETE /api/v1/schedules` + `POST /api/v1/schedules/{id}/trigger`（每 1h/2h/每日、与手动跑批互斥、重启仅恢复本工作区、零写宿主机计划任务）；`GET /api/v1/diagnose`（拒因直方图与调词建议） | **「设置 → 定时任务」面板**：新建/启停/删除定时规则（1h / 2h / 每日）、**「立即试跑一次」按钮**、最近执行记录与下次运行时间；**「看板」视图**：展示漏斗 + 拒因分布与换词建议 | **2C** 定时任务全落地 → **2D** 诊断工具联动 |
| **8. 行业包 5 步孵化与人控转正** | `packs` 版本生命周期（`draft/trial/active`）；`POST /api/v1/packs/{pack}/eval` & `deepsale pack eval`；`POST /api/v1/packs/{pack}/promote`（仅限显式 `actor="human"` + 指定 `workspace` + `version`） | **「行业包 / 孵化」面板**：查看版本状态（`trial`/`active`）、**「查看评测对比」按钮**、**「确认转正此版本」按钮**（不点或刷新永不自动转正） | **2E** 全落地 |

---

## 二、老仓 P2 核心模块的逐项取舍（老仓只读，绝不修改老仓）

| 老仓来源模块 | 去向与负责包 | 精简与改造要点 |
|---|---|---|
| `packs.design_queries`、`packs.design_rules` | **2A** | 脱敏为 `packs/design/`（`pack.yaml` + 可选 `rules.py` + `golden_cases.json`）；去掉对 `travel_rules` 的隐式继承与私人表 ID |
| `packs.travel_rules`、`packs.travel_v0` | **2A** | 脱敏为 `packs/travel/`（保留服务族优先级与目的地/时效口径，去私人映射）+ 新增 `packs/_template/` 空白模板 |
| `plugin/src/client/index.js`（5 视图精简抽取） | **2A** | 在第一期零依赖 `plugin/src/client/index.js` 基础上精简补齐上表全部 5 视图与按钮（任务/进度/停止、待审/快捷拒因/待重判、待推送/确认推卡、线索库/导出/ABCD 回执、看板与设置含数据存放路径与就绪体检），100% 同源代理、零 8520 直连 |
| `xhs_detail_comments`、`cover_ocr`、`env_guard`、`discovery_route` | **2B** | 抽出只读 `drivers/xhs_bsk.py`（独立 `BSK_HOME`、仅读公开页与首屏评论、0 写操作）+ `env_guard.py`（按工作区 2 次熔断、支持 `POST /api/v1/risk/resume` 人工恢复、Windows 无黑窗）+ 可选封面 OCR 降级 |
| `early_stop`、`query_adapt`、`query_memory`、`query_pool`、`query_regen`、`query_stats`、`topic_seeds` | **2B** | **7 合 1 精简**为单一轻量 `query_planner.py`（首轮拆词 + 按拒因直方图改写表达 + 词表对账 + 早停），彻底消除全局活动行业耦合 |
| `providers.tikhub` | **2B** | 抽出只读 `drivers/xhs_tikhub.py`（App V2 只读搜索/详情/评论），强制挂接 1C `EgressGate` + `BudgetLedger`（默认锁闭 0 费、用户自配 Key+预算开闸放量、重试计入、重启可对账），经同一 `XiaohongshuAdapter` 输出同构 `LeadSignal` |
| `wecom_app`、`wecom_merged_card`、`wecom_text` + 飞书适配 + `scheduler` | **2C** | 抽出脱敏可配置的 `sinks/wecom.py` 与 `sinks/feishu.py`（挂接 1D `delivery.py` 单领授权链，凭据只读本工作区 `secrets.env`，无配置不阻断本地闭环）；落地按工作区隔离的 `scheduler.py`（`interval` 1h/2h、`daily`、`once`，与手动跑批互斥锁、重启只恢复本工作区，不注册宿主机 Windows 计划任务） |
| `plugin/preset/cordis.patch.yml`、`plugin/src/node/agent.js`（8 工具）+ `exec_analysis`/`llm_copy` 轻量语义 | **2D** | 脱敏交付「深潜销售」Preset + 8 个核心工具（`deepsale_run`、`deepsale_status`、`deepsale_leads`、`deepsale_review`、`deepsale_push` 仅建待确认单、`deepsale_stop`、`deepsale_diagnose`、`deepsale_copy`），全部经 `ops.js` 走同连接 HMAC 挑战访问同一引擎 |
| `experiment`（1,863 行） | **不迁（砍掉）** | 历史离线脚本不迁入；评测与前后对比由 2E 的 `deepsale pack eval` 轻量实现替代 |

---

## 三、逐包施工与退回红线（2A → 2F）

### 2A · 示范包脱敏 + 异步运行框架 + 全流程主干侧栏 UI（纯离线可全验）
- **施工内容**：
  1. 交付脱敏 `packs/design/`、`packs/travel/`、`packs/_template/`；实现 `GET /api/v1/packs` 动态发现内置包与工作区包（新增文件夹即识别，缺包不回退默认行业）。
  2. 扩展 `service.py`：新增**后台异步跑批执行器**（`POST /api/v1/runs`、`GET /api/v1/runs`、`GET /api/v1/runs/{run_id}`、`POST /api/v1/runs/{run_id}/stop`）、**工作区数据路径与就绪体检接口**（`GET /api/v1/workspace`、`GET /api/v1/readiness`、`POST /api/v1/risk/resume`，严禁返回明文密钥）、**待重判队列接口**（`GET /api/v1/rejudge/queue`、`POST /api/v1/rejudge/run`）、**待推送管理与回执接口**（`GET /api/v1/deliveries`、`POST /api/v1/deliveries/authorize`、`POST /api/v1/deliveries/{id}/cancel`、`POST /api/v1/deliveries/{id}/feedback`）。
  3. 扩展零依赖 `plugin/src/client/index.js`：补齐第 1 节核对表的 5 大视图与按钮（任务起批/实时进度/停止、待审核+快捷拒因+待重判重试、待推送+选目标+二次确认弹窗、线索库+一键导 CSV/HTML+A/B/C/D 快捷回执、漏斗看板与设置页展示本机工作区/`deepsale.db`/`exports/` 路径与就绪体检）。
- **验收与退回条件**：两示范包离线回归与并发全绿；移走示范包跑自定义包核心 0 改动；异步跑批可中途停止且重启不破坏库；真浏览器实测侧栏 5 视图与全部按钮切换流畅、0 JS 报错、无外部 IM 配置照常完成本地审核/回执/导出并在设置页看到本机存放路径；`test_no_secrets.py` 0 命中。

### 2B · 小红书双线真抓取（BSK 免费线 + TikHub 付费线）+ Magpie 真判官 + 调词迭代
- **施工内容**：
  1. **真实大模型判官**：实现 `core/deepsale/llm_judge.py`（纯 stdlib `urllib`，从工作区 `secrets.env` 读取 `DEEPSALE_LLM_BASE_URL` / `DEEPSALE_LLM_API_KEY` / `DEEPSALE_LLM_MODEL`），挂接 `POST /api/v1/settings/test-llm` 连通检测，100% 复用 1C `claims` 逐字核验、`evidence`、`admission` 缓存与 `rejudge` 超时保护（本机实测统一配置 Magpie `DeepSeek V4.1 Flash`，代码零硬编码私有路由）。
  2. **免费线 BSK**：实现只读 `drivers/xhs_bsk.py`（独立 `BSK_HOME`、登录态检测、节流、首屏评论、封面 OCR 可选降级、**硬禁任何点赞/评论/私信/反爬绕过**）+ 工作区 `env_guard.py`（2 次熔断 + 侧栏「人工解除熔断」联动）+ `query_planner.py`（拒因调词、早停、词表对账），接入 2A 异步运行器。
  3. **付费线 TikHub**：实现只读 `drivers/xhs_tikhub.py`，强绑定 `EgressGate` + `BudgetLedger`（默认锁闭 0 外发请求，支持在侧栏/任务里显式开闸并设预算上限，重启可对账），经同一 `XiaohongshuAdapter` 输出与 BSK 完全同构的 `LeadSignal`（SQLite 主表 0 小红书专属列）。
- **验收与退回条件**：
  - 离线全套单测与红队用例全过（默认关闭 TikHub 0 外发、超预算/并发抢额 0 超支、写操作拦截、环境 2 次熔断与人工恢复、调词不越界）；
  - **真机双线实测**：① 先用 **BSK 免费线** 异步抓取小红书样本 + Magpie `DeepSeek V4.1 Flash` 真判官跑通，验证实时进度、停止、原帖引用/拒因、待重判一键重试、重跑缓存 0 重复消耗；② 再切到 **TikHub 付费线**（小额测试预算上限）真抓样本，验证跨驱动同帖去重并产出 **BSK vs TikHub 真实效果与单条成本对照表**。

#### 2B 补充验收清单（2026-12-20 已批准，按顺序放行）

**选帖与业务筛选分开验收（2026-12-21 补充）。** 两个渠道共用线索去重、业务预筛、证据核验和判官。付费前要用笔记字段、明确的笔记卡片或官方笔记路径核对目标。不得仅凭通用编号和标题请求详情，也不得只认一种字段名。混合页中的非笔记、身份待确认项和重复项不占详情名额，继续从当页寻找有效笔记。检查后续证据能否补齐身份，并用含关联商品和作者的真笔记结构做正向对照。分列原始返回量、已确认笔记、重复、非笔记或冲突、待确认、实际取详情及进入待审核数量。身份未确认和预算未取均不记为业务拒绝。仅有合成样本时不推算平台真实漏采比例。

1. **先解决真实采集阻塞。** 既有 BSK 原帖详情已返回业务失败，不再重试。按追加批准的顺序，先用原条件的真实关键词搜索，成功后只取当次新帖详情及首屏评论。独立界面批使用 BSK 新帖做同帖对照，占用该批详情名额。两批各至多 1 次搜索、2 次详情和 2 次首屏评论，合计至多 10 次、0.10 美元。首错停测关闸，不重试、不翻页。记录 HTTP 与业务状态、解析分支、字段类型与长度、父子帖号及作者一致性、评论归属、引用和去重结果。每次请求须受授权、预算及独占标记约束，保留累计账本、历史回执、冷却和脱敏诊断。禁止把 HTTP 成功或合成数据算作业务通过。
2. **双线双盲对照。** 预先固定行业包及版本、需求、城市、关键词、时间范围、采样上限及判定口径。分开报告同帖配对和自然搜索样本。总控随机编号，隔离保存映射。评审材料去掉来源、链接、身份和既有结论，保留判定所需的脱敏证据。判官与独立盲评方互不可见，分别锁定结果后揭盲，分歧单列复核。列出搜索、详情、评论、去重、预筛、送审、拒绝、待重判和故障数。按来源给出重复率、有效线索率、判定一致性、耗时、采集与模型费用及每条有效线索成本，写明分母、缓存命中和样本偏差。人工准确率仅用有人工标签的样本计算，无分母标为不可计算，代理评价单列。
3. **工程验收。** DSH 提交代码与回归，独立 Codex 会话只读审查并复跑反例，总控在干净副本对同一提交复验全套测试、五条不变量、隐私与防硬编码。核对发布侧栏与源码一致。缺任一真实路径证据均保持未通过。
4. **独立用户验收。** 工程通过后另开独立 DSH 会话，使用 Computer Use 在隔离真实宿主里操作。按普通用户可见的入口依次检查就绪、配置与路径，选择行业和城市，输入需求，切换来源及预算，启动、观察、停止和重开，核对证据与拒因，审核、反馈、重判、调词，检查待推送预览、线索库、导出、回执、漏斗、缓存与重启持久化。覆盖空结果、异常提示、客户隔离和付费锁。逐项记录预期、实际、脱敏截图及结果。故障注入和模拟数据须单列，真实账号不主动触发风控。禁止用脚本直调接口替代界面操作，禁止实际对外发卡。
5. **缺陷闭环与交付。** 每个问题登记复现步骤、影响、修复提交、回归及原界面复验结果。变更后重审受影响范围并复核最终提交。交付中文验收报告、双盲对照、命令与退出码、费用账、脱敏界面证据和缺陷清单。所有 2B 验收项通过且无未关闭缺陷，总控才能合并。阻塞时保留现状并上报，不把 2B 缺口移到 2C。

### 2B-1 · UI/UX 对标老 DeepSale 插件 1:1 改造与用户视角验收（排在 2B 收口之后、2C 之前）

> 执行工作文档（冻结）：[`docs/2B-1_UI_EXECUTION.md`](docs/2B-1_UI_EXECUTION.md)；验收记录：[`docs/verification/2B-1.md`](docs/verification/2B-1.md)。

- **范围与红线**：在现有 `plugin/src/client/index.js` 展示层原地改造并重建 `plugin/lib/client.js`；不改后端 `core/`、接口契约、数据库、任务/审核/交付/风控/隔离逻辑；不改动老仓库（只读）；不新增依赖/框架；保留 Fix47 滚动、Fix48 可打开链接与全部人工确认/本地模拟/安全门禁。验收截止到 **2B 推送卡片（本地模拟）**；2C 真实飞书/企业微信/MIIM 外发与真实回执不做不测。「已推送」子标签保留为 2C 占位，不伪造数据；不造归档状态；取消不相关快捷拒因，审核为 `通过 / 拒绝 + 选填自然语言原因`；线索库先上前端本地搜索（对已加载数据，如实标明范围）。
- **界面基准**：视觉/布局/品牌色/组件/文案风格 1:1 对标老 DeepSale 插件最终版（品牌 `深潜销售`、`#3FA9F5` / `#40a8f8`、左侧五段导航、页头、任务左右分栏、线索处理流水线/列表/审核抽屉、线索库搜索表格、看板卡片、设置行式布局）；只绑定现有 2B 真实能力，旧插件中超出 2B 的功能不做假控件。
- **界面功能映射**：任务页（新建/行业包中文名/城市/高级折叠项、任务列表与详情、真实跑批/停止、5–6 个人话指标）；线索处理（待审核、待重判提示、待推送、已推送占位、已拒绝；审核抽屉通过/拒绝+选填原因、打开原帖；推送卡片确认授权/本地模拟执行/取消/重试/回执）；线索库（搜索框、筛选、摘要表、原帖链接、导出）；数据看板（仅消费 `/status.funnel` 与 `/runs[].counts`）；设置（连接/来源/行业包/偏好/调词/模型/付费源关闭/风险恢复/本机数据与导出，危险项默认折叠）。主界面隐藏扩展 JSON、claims 原始结构、raw enum、内部 ID、计费/缓存/技术失败等机器字段，仅放默认折叠详情/高级。
- **工程管理与回滚**：顶层 `tiancaiLEO/deepsale-oss-phase-2` @ `863e1d6`（标签 `p2b-1-baseline-863e1d6`）在验收合并前不动；现有 UX 工作树建特性分支 `tiancaiLEO/oss-p2b-1-ui` 实现并按阶段小提交；Build 工作树对精确提交独立构建/全量回归/隔离真机 E2E；Review 工作树只读审查；独立 UI 检查 Agent 用 Computer Use 从用户视角验收并留证。失败可回滚到上一绿色提交或基线，合并后可通过 revert/退回基线标签恢复；不迁移数据库。
- **验收清单**：
  1. 五段导航/品牌视觉/响应式与 Fix47 滚动通过，长列表与抽屉可完整浏览；
  2. 通过 UI 新建并实际跑完一轮真实只读 BSK 小批任务（隔离环境），任务进度/计数/错误态正常，不使用历史线索充数；
  3. 审核：打开新产出待审线索，Fix48 原帖链接可真实打开；通过/带原因拒绝/空原因拒绝、计数联动正确；
  4. 待推送/推送卡片：二次确认、本地模拟执行、取消/重试、回执 A/B/C/D 与本地模拟标识正确；「已推送」为诚实 2C 占位；
  5. 线索库前端搜索/筛选/原帖/导出及导出历史可用且范围如实说明；
  6. 看板数字与接口一致、无伪造/缺失；设置各分组与安全门禁可用且不泄露密钥/私有路径；
  7. 客户端切换隔离、风险墙、空/错误/加载态不回归；
  8. 构建零差异、受影响前端测试更新后通过、后端测试零回归、隐私与防硬编码通过；改动仅限前端展示/前端测试/同步文档，独立 Review PASS 后才允许合并。

### 2C · 真实企微 / 飞书推卡 + 工作区定时任务（每 1–2 小时）+ 双示范包 ①→⑦ 全跑通
- **施工内容**：
  1. 实现 `sinks/wecom.py`（企业微信应用/Webhook 卡片）与 `sinks/feishu.py`（飞书交互卡片/Webhook），接入 `POST /api/v1/deliveries/{id}/execute` 与 `POST /api/v1/sinks/test`（连通测试绝不发业务线索卡），严格挂载 1D `delivery.py` 的人工授权、实时 `material_hash` 防篡改、单领防双击重发及 A/B/C/D 回执记录（凭据只读工作区 `secrets.env`）。
  2. 实现工作区隔离的 `scheduler.py` 与 `/api/v1/schedules`（列表/创建/启停/删除/立即试跑）+ 侧栏定时面板：支持设置 **每 1 小时 / 每 2 小时 / 每日** 定时跑批、手动与定时互斥锁（防撞批）、环境熔断自动暂停上报、进程重启仅恢复本工作区已启用的定时任务（**严禁写宿主机 Windows 计划任务**）。
  3. 在隔离真 DSH 沙箱中，用 **`design` 和 `travel` 两个示范包**双双执行完整手动闭环（抓取 → 判官 → 侧栏待审核 → 点通过进待推送 → 点「推送」让测试企微/飞书真收卡 → 登记回执更新漏斗），并实测定时任务按周期自动触发跑批（测试中可用短间隔验证触发后再配置 1h/2h 持久化核验）。
- **验收与退回条件**：未点审核/未点推送 0 发卡；双击推送严格 1 张卡；跨客户定时与推送零串台；测试企微或飞书真实收到带编号、原帖链接与原文证据的执行卡；Webhook 模式下侧栏快捷回执与漏斗精确同步；定时任务重启不丢配置且不干扰宿主机私有定时任务；**`design` 与 `travel` 两包均跑通 ①→⑦**。

### 2D · 「深潜销售」对话 Preset + 8 个核心工具（双入口打通同一引擎）
- **施工内容**：
  1. 脱敏交付 `plugin/preset/`（「深潜销售」Preset）与 `plugin/src/node/agent.js` 8 个核心工具（`deepsale_run`、`deepsale_status`、`deepsale_leads`、`deepsale_review`、`deepsale_push` 仅建待确认单不直接发卡、`deepsale_stop`、`deepsale_diagnose`、`deepsale_copy`），全部复用 `ops.js` 同连接 HMAC 挑战与引擎接口。
  2. 补齐引擎侧只读诊断（`GET /api/v1/diagnose`：按拒因分布与漏斗给出换词建议）与只读话术建议（`GET /api/v1/leads/{code}/copy`：基于原文证据生成跟进话术，绝不自动发送），并在侧栏「待推送」接入话术预览按钮、在「看板」接入拒因诊断。
- **验收与退回条件**：人在环红线压测——`deepsale_push` / 对话工具绝不能绕过人工确认直接发卡（仅建待确认单出现在侧栏「待推送」）；在「深潜销售」对话框提需求起批、停批、查状态、看诊断、写话术，与侧栏看到完全一致的批次、编号与漏斗数字。

### 2E · 行业包 5 步孵化 SOP + 第 3 个全新行业包跑通 ①→⑦
- **施工内容**：
  1. 实现按 `(workspace, pack, version)` 持久化的行业包生命周期（`draft` / `trial` / `active`）与版本保留。
  2. 实现 `deepsale pack eval`、`POST /api/v1/packs/{pack}/eval` 与 `POST /api/v1/packs/{pack}/promote`（仅接受显式 `actor="human"` + 指定工作区与版本），并在侧栏展示行业包版本状态、评测对比与「确认转正」按钮，贯通 5 步孵化流程（访谈 → 生成初版包 → 小样本真实试跑 → 侧栏标错校准升版本 → 前后对比与人控转正）。
  3. 现场孵化**第 3 个带城市限制的新行业包**，将其完整跑通一遍 ①→⑦（真抓取 → 真判官 → 侧栏审核 → 待推送推卡 → 反馈漏斗）。
- **验收与退回条件（人控转正两条铁律必过）**：① 忽略提示、超时或选继续试跑，重启后仍在 `trial`；② 明确同意转正后，**仅指定工作区的指定版本**变为 `active`，不影响其他工作区和旧版；第 3 个新包零改核心代码跑通 ①→⑦。

### 2F · 总控独立真机复验 + 产品负责人亲手端到端验收
- 总控从干净副本复跑全量测试、5 条红线反例（重点压测真实采集 0 写操作、TikHub 默认 0 费/超预算 0 费、对话工具 0 越权发卡、跨户定时/推送 0 串台、凭据接口 0 明文回传）；
- 提供一键隔离启动脚本拉起真 DSH 沙箱，由产品负责人亲自在浏览器验收 **3 个行业包（`design` + `travel` + 孵化新包）的完整 ①→⑦ + 定时闭环**，确认稳定后放行进入 Phase 3（陌生用户从 GitHub 下载空白安装进桌面端、自定义数据根目录、可选腾讯表只读单向同步 + 孵出第 4 个包打磨稳定发版 `v0.1.0`）。
