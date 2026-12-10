# DeepSale-OSS 执行规划（PRD + 研发施工依据）

- **项目 / 仓库名**：`deepsale-oss`（公开开源仓库，MIT 协议）
- **核心定位**：基于 **DeepSeek Harness (DSH)** 插件与预设能力的开源、多平台、多行业 AI 意图销售线索系统，同时服务「开源客户自部署」与「FDE 开发者多客户托管推送」两种使用场景。
- **执行方式**：以 **Antigravity（主控架构师 / 验收官）+ DSH（主力开发 / 插件真机测试员）+ Codex（发版前安全终审）** 协同落地。

---

## 一、产品双入口 & 双使用模式

### 1. 用户交互双入口（基于 DSH 架构）
底层统一为 **`@deepsale/dsh-plugin`（`ops.js` 唯一调用层） → 本地 Python 引擎（8520）**，DSH 启动时由插件后台自动拉起引擎，对外暴露两个协同入口：

| 入口 | 形态 | 核心职责 |
| --- | --- | --- |
| **入口 1：侧栏 UI 面板**（「深潜销售」插件） | DSH 原生侧栏 5 个 Tab（任务 / 线索处理 / 线索库 / 数据看板 / 设置） | 日常高频可视化操作：查看采集源状态、新建/开关定时跑批、查看漏斗指标、人工审核线索卡、改需求/换词再跑、一键推卡 |
| **入口 2：对话模式**（「深潜销售」Agent Preset） | DSH 模式下拉框切换的专属预设模式（注册 8+ 个 Agent 工具） | 自然语言驱动复杂任务：初次安装引导配置、**新行业包孵化 SOP（访谈 → 建包 → 试跑 → 校准）**、临时找客指令、异常诊断与话术生成 |

> **核心安全红线**：坚持人在环机制（`requestPush` / `decidePush`）——Agent 绝不越过人直接向外部 IM（如企业微信）发卡，必须人工确认后才推送。

### 2. 两种使用模式与底层隔离逻辑

| 维度 | 模式 A：客户自部署（Self-Hosted） | 模式 B：FDE 开发者托管推送（Agency / Multi-Client） |
| --- | --- | --- |
| **操作对象** | 开源用户 / 企业自己在电脑的 DSH 上安装运行 | 开发者（FDE）在自己电脑运行，为多个不愿折腾安装的客户远程推送线索 |
| **用户怎么用** | 进 DSH 插件 UI + 对话模式自助配置、审核、跑批 | 客户**零安装**，只在自己的企业微信 / 腾讯智能表 / 飞书收结果并跟进 |
| **工作区与数据隔离** | 默认单工作区 `default`（UI 隐藏客户切换器，界面极简无负担） | 开启多客户模式，**一客户一独立物理目录（分库 + 分配置 + 分凭据 + 分出口）**，UI 顶部显示客户切换器 |
| **典型抓取源** | 默认免费只读 `bsk`（小量）；量大切付费 `tikhub` | 优先付费 `tikhub`（批量稳定、零小号封号风险、按客户独立预算核算） |
| **交付出口** | 默认内置看板 + 本地导出；可选配自己的企微 / 腾讯表 / 飞书 | 绑定**每个客户各自独立的**企微群/机器人、腾讯智能表、飞书多维表格或带证据链 HTML 报告 |

#### 物理隔离目录规范（兼容双模式，杜绝客户串台）
```text
~/.deepsale/
├── global.yaml                      # 全局模式开关 (mode: self-hosted | agency) & 公共路径探测
└── workspaces/
    ├── default/                     # 模式 A 默认单租户目录（客户自部署零感知）
    │   ├── workspace.yaml           # 绑定的行业包、平台/源配置、出口配置、定时计划
    │   ├── deepsale.db              # 独立 SQLite 线索库
    │   ├── secrets.env              # 独立凭据（不入 Git）
    │   ├── packs/                   # 该工作区微调/孵化的行业包与词库
    │   └── exports/                 # 导出的线索包
    └── clients/                     # 模式 B 多客户托管目录（FDE 专用，严格物理隔离）
        ├── <client_a>/              # 独立库 + 独立凭据 + 独立出口
        └── <client_b>/              # 全链路按 workspace_id 强校验，零串台
```

---

## 二、多平台原生底座 & 行业包孵化 SOP

### 1. 多平台原生架构（Day 1 建对地基，小红书跑通后零拆迁接 Boss 直聘）
```mermaid
flowchart TB
    IN1["DSH 侧栏 UI 面板"] --> OPS["插件唯一调用层 ops.js + 8520 代理 (透传 workspace_id)"]
    IN2["DSH 深潜销售 Preset 对话模式"] --> OPS
    OPS --> API["Python 引擎 8520 (按 workspace_id 路由至独立库与凭据)"]

    subgraph SRC["双层采集层: PlatformAdapter × FetchDriver"]
        P1["小红书 Adapter (Phase 2 首发)"] --> D1["BSK 驱动 (免费只读)"]
        P1 --> D2["TikHub 驱动 (付费批量/低风控)"]
        P2["Boss 直聘 Adapter (Phase 4 首个新平台)"] --> D3["招聘信号抓取驱动 (设计/外包需求)"]
        P3["新平台扩展口 (标准化接口)"]
    end

    API --> SRC
    SRC --> SIG["平台无关统一信号 LeadSignal (platform / signal_type / city / evidence_url / platform_meta)"]
    SIG --> CORE["核心引擎: 证据门控判官 → 去重 → 词效反馈学习 → 人审队列"]
    PACK["行业包三件套: pack.yaml + 可选 rules.py + golden_cases.json"] --> CORE
    CORE --> SINK["可选出口 Sink: 内置面板/HTML/CSV (默认) + 企微 / 腾讯表 / 飞书 (按工作区独立绑定)"]
```

- **统一信号 `LeadSignal`**：核心模型与平台解耦。小红书「求推荐帖」与 Boss 直聘「急招设计岗位 JD」均映射为统一结构（`signal_id`、`platform`、`source_driver`、`signal_type`、`city/region`、`title`、`body`、`evidence_url`、`platform_meta`），下游判官、去重、审核、推卡、回执 100% 复用。

### 2. 行业包体系 & 成熟孵化 SOP
新行业绝不是填个配置文件就能跑好，每个行业包采用 **「配置 + 特殊钩子 + 校准评测集」三件套**，并内置 **DSH 对话式孵化 SOP**：
1. **三件套结构**：`pack.yaml`（目标画像、**城市/本地生活约束**、分平台直接需求词 + 间接意图词、排除词、判官 Rubric）+ 可选 `rules.py`（行业特殊硬规则）+ `golden_cases.json`（样本基准）。
2. **标准孵化 5 步 SOP**（在「深潜销售」对话模式内由 Agent 引导跑通）：
   - **① 业务访谈**：明确卖什么、客单价、是否限城市/同城、冷门场景下的间接意图词、同行伪需求特征；
   - **② 建包起草**：生成 `pack.yaml` 初版 + 种子词库；
   - **③ 小样本试跑（20～30 条）**：只读跑 1 批，产出待标样本；
   - **④ 人工标错校准**：人工快标「真线索 / 误判原因 / 漏抓方向」，Agent 自动调词形、补排除词、修 Rubric；
   - **⑤ 验收转正**：跑 `deepsale pack eval` 通过准确率与产出门槛后，才开启定时跑批或交付给客户。

---

## 三、复用与新建边界

> **原则：已验证跑通的核心算法与交互链路直接脱敏复用；只在开源化配置、双模式物理隔离、多平台抽象处做精准改造并独立实测。**

- **直接复用（仅脱敏/清硬编码）**：DSH 插件三层结构（`index.js` / `ops.js` / `agent.js` / `client/*`）、Preset 预设框架、判官/去重/风控/词效学习/人审确认单/调度核心、BSK 与 TikHub 驱动、企微与腾讯表同步逻辑、回归单测与防泄密测试。
- **精准改造**：`config.py` 改造为 `global.yaml` + `workspace_id` 路由；插件层去除静态行业包枚举，改为动态读取 `/api/v1/packs` 并透传 `workspace_id`；跨平台自动探测 Python/Node/BSK；企微/腾讯表改为可选 Sink。
- **新增并独立实测**：平台无关 `LeadSignal` 模型与 `PlatformAdapter / FetchDriver` 契约、双模式工作区隔离与 UI 切换器、行业包三件套与 5 步孵化 SOP、DSH 对话式配置向导（`deepsale init` / `deepsale doctor` / `--demo`）、FDE 独立 HTML/Excel 交付报告导出器、Phase 4 Boss 直聘适配器。

---

## 四、分阶段执行路线（Phase 0 → Phase 4）

### Phase 0：建仓立规与防泄密护栏（已完成）
- 初始化干净开源仓库与公开 GitHub 远端；
- 落盘 `README.md`、`LICENSE`（MIT）、`.gitignore`、`AGENTS.md`、`EXECUTION_PLAN.md`、`PROJECT_STATE.md`。

### Phase 1：脱敏提取核心引擎 + 双模式隔离地基
- **Antigravity**：定死 `LeadSignal`、`WorkspaceContext`、`PlatformAdapter`、`SinkAdapter` 核心接口契约。
- **DSH**：只读提取并脱敏核心引擎，落地单用户 `default` 与多客户 `clients/<id>` 物理隔离，内置本地 HTML/CSV 交付报告导出器与防泄密扫描测试。
- **验收**：双模拟客户并发隔离测试通过（分库、分凭据、零串台），单测与零隐私扫描 0 命中。

### Phase 2：小红书双源（BSK + TikHub）+ 行业包孵化 SOP
- **双 Worktree 并行**：
  - **WT-1**：小红书 Adapter + `bsk`（默认免费）与 `tikhub`（付费批量 + 显式开闸与预算护栏）双驱动；
  - **WT-2**：`design`、`travel` 脱敏示范包 + `_template` + 行业包孵化 5 步 SOP 与 `deepsale pack init / calibrate / eval`。
- **验收**：真实跑通小红书 `bsk` 与 `tikhub` 两种源；完整走通一次新行业包孵化校准流程。

### Phase 3：DSH 双入口打包 + 对话式配置向导 → 发布 `v0.1.0`
- **DSH 主攻 + 真机实测**：打通 `@deepsale/dsh-plugin`（动态行业包 + 可选多客户切换器）与「深潜销售」Preset；落地对话式配置向导（本地库初始化、源体检 `deepsale doctor`、企微/腾讯表/飞书可选配置、`--demo` 一键体验）。
- **发版终审**：调用 1 次 **Codex** 做安全/隐私/跨平台安装审查；**Antigravity** 完善中英文文档 → 正式发布 **`v0.1.0`**。

### Phase 4：首个新平台实战接入——Boss 直聘 → 发布 `v0.2.0`
- 新增 `adapters/boss_zhipin.py`（抓取招设计岗位等招聘意图信号 `signal_type="job_posting"`，附带城市/薪资/公司规模元信息），扩展 `packs/design/` 的 Boss 专属词库与判官规则。
- **验收**：核心引擎与表结构零改动，实现 `design` 包同时在 **小红书 + Boss 直聘** 双平台找客并汇入统一客户工作区与交付报告 → 发布 **`v0.2.0`**。
