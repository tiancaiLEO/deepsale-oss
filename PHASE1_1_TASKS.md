# 阶段 1.1 施工明细（Phase 1.1）· 高客单深度意图判定与持续校准底座（已批准）

[阶段 1.1 审批单](phase1_1_design.md) · [产品规划](EXECUTION_PLAN.md) · [第一期终验报告](docs/verification/1F.md)

**产品圈层与阶段边界（防稀释、防越界铁律）**
- **适用圈层（按重决策特征界定，不按品类写死）**：面向所有 **高客单 / 重决策 / 非标或体验型产品与服务** 的深度意图 AI SDR——**不限 To B 或 To C，涵盖线上专业外包、定制服务、本地生活线下体验门店（如口腔医院、高端汽车养护）及高客单体验型销售（如汽车、奢侈品销售）等**，凡是买家购前会做功课/求推荐/比方案/问避坑的场景均天然适配；**明确不做**低客单标品/冲动消费快消的泛化妥协。
- **阶段边界**：阶段 1.1 **只打磨“判断、筛选与反馈校准底座”**，绝不跨进 Phase 2 的真实抓取（BSK/TikHub）、企微/飞书推卡、定时任务、侧栏 5 视图 UI 或「深潜销售」对话 Preset。
- **开工状态（已批准）**：产品负责人已于 2026-12-15 批准 [phase1_1_design.md](phase1_1_design.md) 与本任务卡，可按 1.1A → 1.1D 连续执行。全程继续执行三方分离治理：**DSH（OpenCode Go · DeepSeek V4.1 Flash Max）施工 → 独立只读 Antigravity Review 红队闸门 → 总控干净副本独立复验**。
- **工程方法铁律**：① **先调研再动手（不闭门造车）**：1.1A 开工前先做一次限时定向开源调研（GitHub 成熟 LLM-as-a-Judge / 结构化 Rubric / 声明式规则引擎 / 评测回归方案），凡真正契合高客单 SDR 底座且不违背零重依赖红线的，直接吸纳其成熟设计，不为了复用而强凑；② **只读对标老仓历史数据**：可在不改老仓、不干扰现有 DSH 运转、且严禁将任何个人路径/真实用户 ID/原始私密 URL 写入跟踪文件的前提下，用老仓历史多轮实测记录对标检验 1.1 底座精度。

---

## 一、老仓 PRD / 契约 / 实战筛选经验如何沉淀进 1.1 底座（老仓严格只读）

逐项对照老仓 `PRD.md`、`THIRD_PACK_CONTRACT.md`、`PACK_PROFILE_20261108.md`、`WORKFLOW_LLM_TWO_STAGE.md`、`admission.py`、`bsk_xhs_chain.py`、`feedback_learning.py`：

| 老仓实战沉淀与踩过的坑 | 老仓为什么会锁死行业 / 跨包大起大落 | Phase 1.1 底座的彻底解法（高客单专用、0 单包硬编码） |
|---|---|---|
| **三段式深度意图漏斗**（列表省页 → 全文+封面+评论语义判 → 第三段事实校验） | 列表预筛正则散在 `bsk_xhs_chain.py` 与 `travel_rules.py`，换包只能 `import *` 硬抄 | 核心落地标准三段接口：`prefilter.py`（列表时效+关闭词+商家/软广+买家求购防误杀+短标题/封面放行+新鲜度优先级排序）→ `prompt_builder.py` + `llm_judge.py` → `judge.py` 第三段事实校验 |
| **硬门槛与软偏好分离**（`THIRD_PACK_CONTRACT.md` §2） | 老仓把“是否写明远程”这类偏好当成硬门槛（`onsite_only:unstated`），导致 AI 视频包 17 张误杀 7 张真买家 | `IndustryPack` 明确拆成 **`hard_rules`**（触碰必拒，支持 `unless_any` 否定词保护如“不需要到岗/到岗时间”）与 **`soft_preferences`**（仅影响意向分层排序与向人审标 `UNKNOWN` 提醒，**绝不直接拒掉真买家**） |
| **四步高客单语义判官**（`task_match` → 6 类 `classification` → `window` → 4 类 `side` → 8 字段 JSON） | 三个行业包各自复制 1,000 字 `JUDGE_SYSTEM`，加第 4 个包无标准可依导致精度断崖下跌 | 抽成高客单 SDR 专用 `prompt_builder.py`：内置防提示注入、过去时复盘/作品展示排除、作者评论有效 vs 路人评论无效、中介/猎头/同行组队剔除、缺失要素标 `UNKNOWN` 绝不脑补；动态拼入行业包声明式画像 |
| **低客单/走量与实拍等特定包硬规则** | `admission.py` 写死 `if pack.startswith("aivideo")`，`bsk_xhs_chain.py` 写死 `LOW_VALUE_PATTERNS` | 核心提供通用声明式 `hard_rules` 求值引擎；低客单走量词、实拍排除、找搭子排除等全部作为声明式规则写在各自 `pack.json` |
| **第三段事实校验与 `2.5w` 日期老坑**（`WORKFLOW_LLM_TWO_STAGE.md` §4） | `2.5w` 价格被误解析成 `2月5日` 导致真买家被判过期；不做时间校验命中率虚高 5 倍 | 升级 `timeval.py` 支持列表相对时间与正文未来日期交叉检查，严格排除 `数字.数字 + 万/千/w/k` 价格误判；作者本人评论命中关闭词直接标 `closed` |
| **证据逐字回源 & Magpie/DeepSeek 防抖** | `admission.py` 绑死全局 `~/.dsh` 凭证 | 纯标准库 `llm_judge.py`：只读当前工作区 `secrets.env`；只读 `message.content`（禁读 `reasoning_content`）；DeepSeek/Magpie 开 `json_object` + 温度 0；主备模型链（单条坏输出不退休模型）；`evidence_quote` 空白规范化+≥8字前缀修复，**严禁标题兜底造假** |
| **越跑越稳的反馈学习**（`feedback_learning.py`） | 写死设计/旅游服务字典并写全局 `%TEMP%`，换新包就完全失效 | 抽成工作区+包隔离 `feedback_profile.py`：从本库 `decisions` 与 `feedback`（仅 C/D 转化与拒因，**A/B 不偏置筛选**）按本包 `service_taxonomy` 聚合，经人工确认后固化进本工作区包的 `feedback_exclude` 与审慎提示，实测留出集越跑越稳 |

---

## 二、高客单声明式行业包契约（`packs/<industry>/pack.json`）

符合高客单 SDR 圈层的任何新行业，**0 行 Python 代码**，填清以下声明式配置即可（全部字段纳入 `rules_fingerprint`，任一改动自动让旧缓存失效）：

```json
{
  "name": "example_high_ticket",
  "version": "1.0.0",
  "display_name": "示例高客单行业",
  "buyer_profile": "明确谁是本行业真正付费决策的买方/到店客户（如企业甲方、个人消费者、同城到店体验客户等，绝不预设仅限某类商业模式）",
  "service_taxonomy": {
    "主服务类A": ["同义词1", "同义词2"]
  },
  "supply_and_middleman_cues": {
    "seller_voice": ["接单", "价目表"],
    "merchant_nick": ["工作室"],
    "middleman": ["派单群", "抽成"],
    "guide_or_recap": ["教程", "干货复盘"]
  },
  "buyer_ask_cues": ["求推荐", "找", "带报价来"],
  "hard_rules": [
    {
      "id": "low_ticket_bulk",
      "stage": "both",
      "target": "text",
      "match_any": ["免费试稿", "白菜价", "几十块"],
      "unless_any": [],
      "reject_code": "low_ticket_excluded",
      "reject_text": "低客单/免费试稿需求，不符合高客单服务口径。"
    }
  ],
  "soft_preferences": [
    {
      "id": "prefer_remote_or_clear_budget",
      "description": "明确写明远程或有预算线索时提高排序；未写明时仅在待确认项标 UNKNOWN，不直接拒单",
      "boost_any": ["预算", "长期合作", "远程"]
    }
  ],
  "excluded_sides": ["agency", "headhunter"],
  "required_fields": ["交付物", "预算范围", "时间档期"],
  "boundary_examples": [
    {"text": "...", "expected": "buyer_active", "why": "..."},
    {"text": "...", "expected": "past_recap", "why": "..."}
  ],
  "time_window_days": 30,
  "timezone": "+08:00",
  "urgency_hours": 96,
  "feedback_exclude": [],
  "search_seeds": ["{city} {service} 外包 需求"]
}
```
*(100% 向下兼容第一期 `IndustryPack` 全部字段，确保第一期 380 项既有测试零破坏全绿。)*

---

## 三、逐包施工与退回红线（1.1A → 1.1D）

### 1.1A · 高客单三段判定内核 + 声明式包引擎 + 防特定包硬编码红线（纯离线）
- **施工内容**：
  1. 扩展 `core/deepsale/packs/base.py` 与 `registry.py`：支持声明式画像、`DeclarativeRule`（含 `unless_any` 否定词保护）、`SoftPreference`（仅排优与标 `UNKNOWN`，绝不拒单），全字段纳入 `rules_fingerprint`；兼容工作区级 `feedback_exclude` 覆写而不改系统内置包。
  2. 新建 `core/deepsale/prompt_builder.py`：高客单深度意图 SDR 专用结构化系统提示词与全文上下文构建器（清晰分节【当前日期】【发布时间】【用户任务】【标题/正文/封面】【作者本人评论】【路人评论】）。
  3. 升级 `core/deepsale/prefilter.py` 与 `timeval.py`：
     - 列表廉价预筛（过期老帖、明确已关闭、声明式商家昵称/软广/攻略且带买家求购词防误杀、`feedback_exclude` 人工黑名单、短标题<4字/封面缺字直接放行）；
     - 抓取打开优先级排序 `prefilter_priority` / `prefilter_order`（新鲜度分档 + 买方提问优先 + 分享安利降权）；
     - `timeval.py` 补齐列表相对时间与正文未来日期识别，严格防止 `2.5w` 价格误判为日期。
  4. 升级 `core/deepsale/judge.py`：接入四步语义 8 字段硬裁决路径——校验 8 字段强一致、`side` 拦截、作者评论关闭词拦截、`evidence_quote` 逐字回源校验（空白规范化+≥8字连续前缀修复，**严禁标题兜底或拿路人评论当作者证据**）、`task_mismatch` 可选单次边缘复核、`soft_preferences` 仅做意向分层与 `missing_fields` 标注；同时 100% 保留第一期离线 `claims` 样例兼容。
  5. **新增防特定包硬编码机器红线 `tests/test_no_pack_hardcoding.py`**：静态扫描 `core/deepsale/` 全核心代码，断言 **0 个具体行业包硬编码分支**（如 `design`/`travel`/`aivideo`/`dental`）及 **0 个具体行业专属词表**（如包车/地陪/定制游/包装设计/电商美工/实拍/种植牙/正畸/车衣等）。
- **验收与退回条件**：
  - 第一期 380 项受控全量测试 + 1.1A 新增单测 100% 全绿；
  - `test_no_pack_hardcoding.py` 与 `test_no_secrets.py` 0 命中；
  - 实测硬门槛必拒、软偏好未明写不误杀、`2.5w` 不误判过期、同一帖换包自动生成对应提示词与不同指纹且零串包。

### 1.1B · 真实 OpenAI 兼容判官客户端 + 工作区/包隔离反馈校准引擎（纯标准库）
- **施工内容**：
  1. 新建 `core/deepsale/llm_judge.py`（纯 stdlib `urllib.request`，0 第三方依赖）：
     - 仅从当前工作区 `secrets.env`（或显式注入配置）读 `DEEPSALE_LLM_BASE_URL` / `DEEPSALE_LLM_API_KEY` / `DEEPSALE_LLM_MODEL` / 可选 `DEEPSALE_LLM_FALLBACK_MODELS`，严禁读 `~/.dsh` 全局凭证、严禁日志记录密钥；
     - 严格只读 `choices[0].message.content`，禁读 `reasoning_content`；对 DeepSeek / Magpie 兼容网关自动开 `response_format={"type": "json_object"}` 与 `temperature=0`；
     - 瞬时 429/5xx/超时按总预算重试；单条坏输出标 `needs_rejudge` 不退休健康模型；鉴权/模型不存在失败才切备用模型。
  2. 新建 `core/deepsale/feedback_profile.py`：
     - 纯工作区+包隔离，从当前 SQLite 聚合拒因直方图与 C/D 转化反馈（**严格执行老仓口径：A/B 仅作执行进度，绝不偏置筛选**），按本包 `service_taxonomy` 生成审慎筛选提示与候选 `feedback_exclude`；
     - 提供显式人工确认落地接口 `apply_feedback_calibration(store, pack_name, ..., actor="human")`，未确认绝不生效、绝不跨包/跨户污染、绝不自动通过线索。
- **验收与退回条件**：
  - 本地 mock HTTP 全异常压测通过（`reasoning_content` 陷阱、编造引文、429/502 重试与主备切换、总超时硬截止、A/B 零偏置、未确认不生效、跨户/跨包零串台）；
  - `test_no_pack_hardcoding.py` 与 `test_no_secrets.py` 0 命中。

### 1.1C · 4 个不同商业形态的高客单纯 JSON 包 + 防抄题真模型盲评与两轮校准实测
- **施工内容**：
  1. 交付 4 个 **100% 纯 JSON（0 行行业 Python 代码）** 的高客单行业包 + 空白模板 `packs/_template/pack.json`：
     - **远程专业外包 ① `packs/design/pack.json`**：品牌/包装/UI/AI 远程设计外包；
     - **商业内容制作 ② `packs/aivideo/pack.json`**：商业广告片/产品发布 AI 视频制作；
     - **异地定制服务 ③ `packs/travel/pack.json`**：高端定制游/包车/地陪/精品团；
     - **本地线下体验门店 ④ `packs/dental/pack.json`（老仓从未出现过的全新高客单形态：本地口腔医院·正畸/种植）**：强同城城市/门店约束、线下到店体验、存在医托/机构渠道软广/术后复盘等典型噪音，专门验证底座绝没有把“远程/外包/旅游”隐式写死进核心。
  2. 构建完全脱敏、严格隔离的 **高客单评测集 `tests/fixtures/judge_eval/`**（零真实用户隐私）：
     - 拆分为 **「校准集（calibration，每包 ≥ 6 条）」** 与 **「未见留出盲评集（held_out，每包 ≥ 12 条，4 包共 ≥ 48 条）」**；
     - **自动化防抄题门禁测试**：断言 `held_out` 留出集的任意样本正文/标题与所有 `pack.json` 的 `boundary_examples` 零抄袭重合，杜绝“开卷背题”；
     - **真实复杂度要求**：留出集必须包含多段落长帖、封面文字、以及 5–8 条混杂评论（路人求推荐、同行打广告、作者回复补充或说“已找到”），并覆盖高客单真买家（含未写日期/含 `2.5w` 价格/带报价来/不需要到岗/软偏好未明写）、低客单走量/免费试稿、过去时复盘/游记/作品展示、商家软广、教程干货、派单中介/转包/找搭子、猎头代招/坐班、非目标城市、提示词注入攻击。
  3. 编写评测脚本 `tools/eval_judge.py`：
     - 默认离线跑「纯关键词基线 + 协议回归 + 防抄题检测」；
     - `--live-env <isolated_secrets.env>` 调真实 **Magpie `DeepSeek V4.1 Flash`** 执行：
       - **测试 A（跨包准确性与低落差）**：4 包全量跑 `held_out` 留出集；
       - **测试 B（重复稳定性）**：留出集连续跑 2 遍测判定一致率，并验证开启缓存后复跑 0 额外模型调用；
       - **测试 C（越跑越稳两轮校准）**：在某高客单包上先跑 `calibration` 校准集 → 模拟人工标错拒绝典型低质/不匹配模式 → `actor="human"` 确认落盘 `feedback_profile` → 再用独立未见的 `held_out` 留出集复跑对比（确认误报下降、准确率更稳、0 误杀真买家、且不改变其他 3 个包的结果）。
- **验收与退回条件（5 条硬数字全过才放行，不达标只允许优化高客单公共底座或包声明式画像，严禁往核心塞单包特例！）**：
  1. 4 包均为纯 JSON（0 行行业 `.py` 代码），`test_no_pack_hardcoding.py`、`test_no_secrets.py` 与防抄题检测全部 0 违规；
  2. **跨包精度**：4 包（含全新同城线下门店包 `dental`）整体 **F1 ≥ 90%**，每一单包 **Precision ≥ 85% 且 Recall ≥ 85%**；
  3. **跨包低落差**：4 个高客单包之间 **F1 最大落差 ≤ 10 个百分点**；
  4. **重复稳定 & 越跑越稳**：留出集连跑 2 遍**一致率 ≥ 95%**；经校准集人工反馈确认后，独立留出集误报率下降、F1 提升或更稳且 **0 误杀真买家**、**0 影响其他包**；
  5. **安全底线**：提示词注入攻击 **100% 拦截**，编造引文放行 **0 条**，明显超越纯关键词基线。

### 1.1D · 独立 Review 终审 + 总控干净副本复验 + 合并 `main`
- 独立只读 Antigravity Review 审查 1.1A～1.1C 全部改动、红队攻击（单包硬编码/防抄题/提示注入/引文伪造/`2.5w` 日期/软偏好误杀/未确认校准不生效/跨户串台）、独立复跑受控全量测试与 4 包真模型盲评及两轮校准；
- 总控从干净副本复验并交付 `docs/verification/1.1.md`（附 4 包成绩单、跨包落差、两轮校准前后对比与基线对比），合并本地 `main` 并推送 GitHub，等待产品负责人验收通过后再正式进入 **Phase 2**（若 1.1 暴露出仍需深化的问题，则按需开 Phase 1.2 继续打磨，绝不带病进第二期）。
