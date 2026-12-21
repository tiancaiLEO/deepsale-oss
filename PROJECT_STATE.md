# Project State — DeepSale-OSS

## Current Phase

### 2B 真实搜索停在列表解析（2026-12-21，未合并）

产品负责人要求同时验证漏采与错取。候选 `d86b4b2` 按笔记字段、笔记卡片或官方笔记路径交叉识别，允许同页补证，排除同号异类实体。第 25 轮独审通过第 23、24 轮原反例。固定 14 项合成页中，标注笔记入选从 3/8 提升到 8/8，已知异类误入从 3 降到 0，另 1 项身份待确认。两版前两篇均为笔记，不能用此结果推算真实获客率。独审只放行强制使用当页新结果的第一组采样。普通批复用旧版已验证词表时可能误取商品，工程未放行。

总控在干净副本复跑一次性工具自测 25/25，通过预检。受控执行 `2b_r6_once.py` 退出 2。按批准顺序调用 App V2 搜索 1 次，HTTP 200、JSON，报 `search_unparseable`，未取得可用列表。回执没有完整字段结构，无法确定失败层级或原始条数，也无法计算真实漏采。旧版请求成功计数为 1，仅反映通过初步响应检查。没有详情、评论、判官、BSK、重试或翻页。首错关闸，账本 `42/5/0/5 → 42/6/0/6`，本地保守新增 0.01 美元，服务商实际扣费未知。12 份历史文件及 BSK 记录摘要未变，保留 `paid_r6.once` 和 `paid_r6_report.json`。未经新批准禁止续调。

该候选全量复跑 1017 项通过，1 项失败为测试构造的带用户信息网址被隐私扫描识别成邮箱。保持扫描规则，修正合成夹具后再验。双源实证与独立用户验收仍待完成。

### 2B 离线复验回执（2026-12-21，独立审查仍未通过）

施工候选 `722b507` 相对第 23 轮审查的 `4d3cb1e` 只缩短了合成测试的工作区目录，避免 Windows 缓存路径恰好达到 260 字符。产品逻辑不变。队列原始配置损坏、旧报价、非法查询计划经独审验证均未外发，普通批仍可入队。下节无类型选帖的 3 个反例在一次性工具与产品小批均可复现，未计入仓库常规测试。

总控在干净副本按以下三组复验。总计 953 项通过，退出码均为 0，隔离守卫已加载，拦截列表为空，输入未变。包括隐私 34 项、防硬编码 11 项、工作区隔离 46 项、交付 9 项、免费及付费驱动专项各 28、50 项。每组报告位于副本 `.tmp/runs/<编号>/receipt.json` 和同目录的 `output.txt`。

| 分组 | 通过 | 编号 |
| --- | ---: | --- |
| 2B 回归 | 170 | 1797826510241728100 |
| 其余 2B | 245 | 1797826510237728100 |
| 历史回归 | 538 | 1797826617404110000 |

```powershell
$tests = @(Get-ChildItem tests -File -Filter 'test_*.py' | ForEach-Object { "tests/$($_.Name)" })
$reg = @($tests | Where-Object { $_ -like 'tests/test_2b_*regressions.py' })
$rest = @($tests | Where-Object { $_ -like 'tests/test_2b_*' -and $_ -notlike '*regressions.py' })
$old = @($tests | Where-Object { $_ -notlike 'tests/test_2b_*' })
.venv/Scripts/python.exe -B .tmp/verify.py @reg
.venv/Scripts/python.exe -B .tmp/verify.py @rest
.venv/Scripts/python.exe -B .tmp/verify.py @old
```

`git diff --stat 93f264c 722b507` 共 52 文件，新增 26112 行，删除 372 行，核心 Python 文件 48 个。从该提交导出插件，运行 `node plugin/scripts/build.mjs` 与 `node plugin/scripts/build-client.mjs` 均退出 0，4 个发布文件与 Git 对象一致。隔离空宿主启停与重启烟测通过。付费实测、双源盲评、独立界面业务验收仍未完成，禁止据此合并。

### 2B 付费搜索候选身份未通过（2026-12-21，Lock 4）

第 22 轮独审在 `4935f4d` 发现带商品、店铺或评论类型的结果可被误当成笔记。第 23 轮在 `4d3cb1e` 复跑，原 40 项、类型专项 10 项、共享路径 6 项通过。搜索、详情及首评明确失败分别停在第 1、2、3 次，缓存与入库每帖最多 4 条。但移除类型标识后，另 3 个合成反例仍失败。搜索适配器允许凭通用标识和文字推断笔记，即使没有明确笔记号，且该标识等于商品号、店铺号或评论号。三例都把异类标识写入缓存并用于第 2 次模拟请求。尚无证据表明真实供应商会返回这三种形状。

同一选帖边界连续两轮未通过，暂停该路径并上报产品负责人。建议仅对付费候选要求可核查的笔记身份，跳过不确定条目，接受召回率可能下降。未执行本轮真实请求，实际账本仍为 `42/5/0/5`，闸门关闭。独审回执位于隔离审查树的 `.tmp/verdict22.md` 与 `.tmp/verdict23-r6.md`。工程与独立用户验收未签收，2B 未合并。

### 2B 搜索优先的采样变更与复审（2026-12-21，未放行）

产品负责人批准调整原帖失败后的剩余 10 次请求顺序，合计上限 0.10 美元，分组上限和取样规则见 `PHASE2_TASKS.md`。旧帖不再请求，独立界面批预留同帖名额。预检时本地账本为 `42/5/0/5`，付费闸门关闭，一次性标记未使用，12 份历史文件和 BSK 用量记录未变。

独立审查在合成环境发现四项阻断。异常队列中的整型标记可绕过报价复核，搜索或评论明确返回失败时仍可能继续发请求，用户资料项可能误入详情请求，首屏评论缓存可能超过上限。另有驱动层边界和 Windows 长路径两项回归。修复后须重新验证，单独通过一次性工具自测不能放行实调。双源盲评、工程终验和独立用户验收均待完成。

### 2B 第 16 轮复审通过，原帖详情业务失败（2026-12-20）

第 16 轮移除按关键词推测扣费的逻辑，仅接受明确字段和已验证的完整短句。上轮否定语句的回执和回放均正确。独立审查的 7 组入口、8 组回放、35 项自测，以及总控在干净副本运行的 35 项自测均退出 0。审查只放行一次原帖详情读取。

候选 `455d5f4` 在原隔离工作区执行 Web V3 详情 GET 一次，退出码 2。HTTP 200，外层成功，内层 `ok=true`、`success=false`、业务码非成功、`data=null`。没有笔记卡片，帖号、标题与正文长度均不可测，无法核对作者或同帖关系。新增观察 0 条。脱敏样本散列与报告吻合，离线回放重现 `envelope_markers_invalid`。上游返回业务失败，具体原因未知。不得由此推断令牌、账号权限或原帖可用性。

按首错停测，未重试、翻页、搜索、请求评论或调用判官。付费闸门已关闭，账本由 `42/4/0/4` 变为 `42/5/0/5`，本地保守记账 0.01 美元，服务商实际扣费未知。四轮历史标记和报告、试用配置、BSK 用量记录均未变。BSK 累计加载仍为 5 次。需区分上游明确失败和本地结构解析失败，修正产品成功计数与提示。双源盲评、工程终验和独立用户操作验收尚未完成，2B 未合并。

### 2B 单次详情诊断工具复审未放行（2026-12-20，Lock 4）

施工已在产品负责人指定的 OpenRouter DeepSeek V4.1 Flash 1214 会话恢复。产品候选仍为 `455d5f4`。本轮改动仅涉及隔离环境中的一次性工具与合成自测，未修改产品代码。两轮独立复审均发现计费提示误判，按 Lock 4 停止并上报产品负责人。

第 14 轮发现否定和不确定语句误判为已扣费、密钥验证成功误判为权限拒绝。第 15 轮确认这些指定用例和回放差异已修复，独立审查及总控干净副本均通过 35 项合成自测。但独立反例 `No credits were deducted for this request.` 仍被判为已扣费。工具单独匹配 `deducted`，忽略了前面的否定，脱敏样本也固化了错误结果。下一步建议仅按明确的结构化计费字段和经过验证的完整语句分类，其余标为未知。服务商计费证据与本地预算记账分开报告。

本轮新增 TikHub 实调 0 次，BSK 新增加载 0 次。历史账本 `42/4/0/4`，闸门关闭，BSK 累计加载 5 次。未放行真实详情、搜索、评论、双盲对照或独立用户操作验收。2B 未合并。

### 2B 续接与施工额度阻塞（2026-12-20，Lock 4）

补充审批已落到 `986188e` 的[施工清单](PHASE2_TASKS.md)、[审批单](phase2_design.md)和[总执行规划](EXECUTION_PLAN.md)。按真实双源采集与双盲对照、独立工程复审与干净复验、独立 DSH 用户界面验收的顺序交付。2B 未合并，2C 未启动。

候选仍为 `455d5f4`。指定的 DeepSeek V4.1 Flash · Magpie 路由组在施工续派和同组重试时连续两次返回 HTTP 429，WorkBuddy 上游明确返回 `insufficient_quota`（14018）。已停止该路径并上报产品负责人。失败来自施工模型，期间没有发起 TikHub、BSK 或判官请求。付费闸门关闭，累计账本仍为 `42/4/0/4`，BSK 累计加载 5 次。

恢复时先完成单次详情的脱敏诊断和离线自测，验证能区分 HTTP 状态、业务失败、结构缺失和身份冲突。核验旧账及全部标记，在原隔离工作区按单独授权顺序执行。首错即停。真实搜索、评论、同帖去重、双盲质量成本对照和独立用户验收均未放行。

### Phase 2B · Web V3 详情单次验证（2026-12-20）

**本次 HTTP 200，正文解析未通过。** 2A 已合并，2B 施工和审查候选均为 `455d5f4`，尚未合并。产品只将详情改为 `GET /api/v1/xiaohongshu/web_v3/fetch_note_detail`，仅传 `note_id`，不再回退到旧详情。App V2 搜索和评论调用保持原样。负责人此前反馈搜索曾返回 400，评论可用性未知。两项本轮均未实测，付费整链路仍待验收。

- **离线复验**　独立审查第 11、12 轮退回的身份、历史校验等问题已修复。第 13 轮仅放行原隔离根原帖一次请求，产品定向 14 项、工具合成 24 项、独立反例 6 项通过。总控干净克隆分组 185 + 169 + 536 = 890 项通过，另复跑隐私及防硬编码 45 项，退出码均为 0。相对上次详情候选 `5e0dba1` 共 13 文件、增加 815 行、删除 446 行。核心仍为 48 个 Python 模块。
- **现场结果**　只发出 1 次详情请求，收到 JSON 和计费相关提示，单次工具退出 2。解析器未能确认有效 `note_card`，回执为 `structure_error`。帖号、标题、正文的长度均未取到，回执中的 0 是默认值。同帖与跨源去重未验证，新增观察和对象均为 0。分类器对包括键名在内的文本做关键词匹配，粗分类不足以认定权限错误。未留存原始响应，无法从本次回执定位具体失败字段。
- **预算和边界**　账本按预算美分、已记美分、预留美分、累计请求数的顺序从 `42/3/0/3` 变为 `42/4/0/4`，新增保守记账 0.01 美元。未另查供应商账单。零重试、翻页、搜索、评论、模型和 BSK 请求。付费闸门已关，独占标记保留，前三轮标记与回执、免费线用量、试跑配置的散列均不变。本轮授权已用完。
- **续接**　先用已有的脱敏响应结构离线核对各层状态的类型和值、条目数量、父子身份一致性和正文类型。后续诊断应区分业务状态、结构缺失和身份冲突，只保留脱敏的分支与计数。禁止清账、重用标记或将 HTTP 200 当成同帖通过。任何新增付费实测均须重新获得条数及预算授权。

### Phase 2B 付费实测阻塞与 Lock 4 上报（2026-12-16）

2A 已合并。真实 BSK 与判官已跑通。2B 最新候选 `5e0dba1` 已通过独立产品复审及干净克隆分组复验（536 + 169 + 157 = 862 项，退出码均为 0）。付费详情尚未取回，真实跨源同帖去重和成本效果对照未验收，2B 未合并。

两次分别授权的 TikHub 联调都在同帖详情 `GET /api/v1/xiaohongshu/app_v2/get_note_detail` 收到 HTTP 403。第二次收到 JSON 错误，脱敏分类为 `permission_denied`。已核对运行时凭据与授权来源一致，具体拒绝规则尚未查明。每轮仅一次详情请求，未重试、未翻页，搜索和评论请求均为零。两轮累计按尝试保守记账 0.02 美元，预留为零，实际扣费以服务商账单为准。付费闸门已关闭，原账本和两轮标记均保留。

第三轮另获同帖单次授权，上限 0.01 美元。候选只用 `GET /api/v1/xiaohongshu/app_v2/get_image_note_detail` 读取正文，仅传笔记编号，无自动回退。一次性工具经退回复修，合成自测 14 项及独立反例 4 项通过。真实请求 1 次仍为 HTTP 403，工具退出 2，立即停止。脱敏分类 `route_or_token_permission` 包含 403 兜底，不能据此确定拒绝规则。三轮共 3 次详情，0 次搜索、评论或重试，累计保守记账 0.03 美元，预留为零。闸门已关闭，第三轮授权已用完，前两轮审计文件、免费线用量和试跑配置校验未变。

已停止付费实测并上报产品负责人。待确认服务商侧拒绝原因、授权条件及新的测试授权和预算后再安排。恢复时保留历史计数，不得重置账本或用模拟结果代替双线实证。

### Phase 2 已批准，2A 开工（2026-12-15）

产品负责人已明确回复 Approved。唯一集成分支为 `tiancaiLEO/deepsale-oss-phase-2`，代码基线 `7d3c114`。执行[二期审批单 v3](phase2_design.md)与[二期分包清单](PHASE2_TASKS.md)的 2A–2F 顺序，沿用 1.1.2 纯 JSON 包、判官和客户私有偏好层。历史 496 项守护测试与 45 项隐私及防硬编码检查为回归基线。各包待独立验收。

- 2A 打通离线异步任务、五视图侧栏、人工审核、导出和模拟交付回执。按[客户偏好规范](docs/CLIENT_PREFERENCE_TASK.md)接入五项选填底线卡与至少两次有效重复后人工勾选确认的建议，保留显式命中限制。接入手动重判。
- 2B 先实测独立 BSK 免费只读链路与真判官。TikHub 默认零请求，实测条数与预算上限须另报产品负责人确认后才能调用。2B 提供验活能力，2C 按工作区对超时队列有界退避补判，发卡前重验原帖与授权。仅人工确认具体内容与目标后可外发。
- 2D 验收双入口与八工具。2E 在已有四包之外现场孵化带城市限制的第五个高客单行业，避开 dental。2F 验收设计、旅游、新行业三包真机闭环。
- 本期由 Codex 总控，DSH 负责编码、测试与真机首测。每包新开隔离的 Codex Extra 6.3 只读审查会话，总控在干净副本独立复验五条不变量后才合并。子工作树按父子关系挂在本期工作树下，不含本地私有参考说明。仅在子工作树或干净克隆运行守护验证。禁用保留端口与原有宿主环境。同一阻塞连续两次失败按 Lock 4 记录并升级。

#### 2A 首轮退回与 Lock 4 上报（2026-12-15）

独立 Codex 6.3 Extra high 审查退回 `4b5f0b0`。发现导出历史越界读取元数据、重判任务范围错误、审核版本与批次未绑定、逆序交付回执归属错误、异常熔断恢复、并发启动误中断及偏好去噪和确认缺陷。虽然守护 515 项、隐私与防硬编码 45 项、Node 121 项和隔离宿主 66 项通过，该版本禁止放行。

按 Lock 4 向产品负责人上报独立审查的浏览器启动阻塞。隔离 Chrome 首次在 Browser.getVersion 管道握手超时，第二次未生成 DevToolsActivePort 文件，均在进入页面前退出 1。已停止这一启动方式，两个测试进程已关闭，更底层原因未证实。另一次总控浏览器实测已进入隔离宿主，但首次引导遮罩拦截点击，需按页面状态等待后重新验收。后续以单独的 Playwright 隔离配置及新候选实测为准。

#### 2A 通过，转入 2B（2026-12-16）

复审退回 `244e1ce` 的七个新变体，DSH 返修至 `477d127`。独立 Codex 6.3 Extra high 第三轮审查通过，总控干净克隆验证 536 项、隐私与硬编码 45 项、定向反例 43 项、Node 122 项、真宿主 66 项、Playwright 50 项均通过。浏览器阻塞已由全新隔离 Playwright 配置及按状态处理首次引导解决。[2A 中文回执](docs/verification/2A.md)记录原始证据与边界。2B 先接独立 BSK 只读免费链路与真判官，TikHub 未获单独预算批准前保持零请求。

### 历史阶段与交接记录
- **Phase 0: Repository Foundation** — Completed (`main` initialized, public GitHub repo created, governance & plan committed).
- **Phase 1 approved** — The owner approved [v7](phase1_design.md) on 2026-12-13. [Product decisions](EXECUTION_PLAN.md#decisions) and [packages 1A–1F](PHASE1_TASKS.md#packages) govern this phase.
- **1A accepted** — [Verification receipt](docs/verification/1A.md) for `309a1cb` relative to V7 baseline `3f8c01c`. The DSH chat in `oss-p1a-build` handled only `tests/` and one ignore exception. Independent review used `oss-p1a-review`. No production modules or live integration in 1A.
- **1B accepted** — [Verification receipt](docs/verification/1B.md) for `6e81185` (isolation `6b8e8e1` + versioned evidence storage `bf41a11` / `6e81185`) relative to `9323b41`. DSH (`oss-p1b-build`), an independent fresh Antigravity read-only reviewer (`oss-p1b-review`), and the coordinator (clean `git archive` copy) each independently verified 206 tests passing with 0 failed / 0 skipped (`guard=True`, `blocked=[]`, `unchanged=True`). Both synthetic DBs (`client_alpha.db`, `client_beta.db`) passed read-only integrity/FK/ownership checks, concurrent multi-thread and multi-process first-open stress passed with 0 errors, direct `Store.write_batch` cross-client/tamper attacks were blocked with zero delta, and the simulated legacy service received zero requests ([coexistence.json](docs/verification/1b/coexistence.json)). Three non-blocking hardening items from independent review (`LeadSignal.__post_init__`, same-batch `reused_codes` tally, and fast-path WAL re-ensure) were carried into and closed in 1C.
- **1C accepted** — [Verification receipt](docs/verification/1C.md) for `6485aa2` relative to `7f1ff37`. Initial candidate `5171c99` passed 242 tests but was rejected by the independent Antigravity reviewer (`oss-p1c-review`) and coordinator red-team probes over 7 P0/P1 defects (post-settle budget overspend, Windows concurrent `StateStore` race/leak, restart clobbering `RiskGuard`/`RunGuard` limits, `admission_cache` missing `object_type`/task conditions and skipping `judgments` write, `rejudge` missing state/version/pre-call guards, `decide_disposition`/`worth_promoting` bypassing empty claims & `exclude_signals`, and `PackRegistry` cross-client existence oracle + `RunGuard` alternating-error streak). DSH reworked on OpenCode Go (`DeepSeek V4.1 Flash · Max`), reproducing 28 red failures before fixing all 7 blockers and 4 hardening items. At `6485aa2`, DSH, independent review, and coordinator clean copy each verified 273 / 273 tests passing with 0 skips (`guard=True`, `blocked=[]`, `unchanged=True`) and 0 privacy/XHS-field hits. Two minor non-blocking notes (`_COUNTER_VALUES` direct exclusion and `still_failing` attempts increment) carry into 1D.
- **1D accepted** — [Verification receipt](docs/verification/1D.md) for `6342c3a` relative to `765d823`. Initial candidate `707a333` passed 301 tests but was rejected by the independent Antigravity reviewer (`oss-p1d-review`) and coordinator red-team probes over 5 blockers + 5 hardening items (`ReviewChannel.replay` defaulting missing `actor` to `"human"`, `_authorize_in_transaction`/`_queue_task` missing scope/target validation, missing `actor=="human"` / `scope=="im_card"` / live `material_hash()` tamper checks across delivery/outbox/export, CLI auto-creating unregistered agency clients & escalating empty `--actor ""` & ignoring `--task` with `--code`, and CSV dynamic header injection / `extended["source_url"]` canonical overwrite). DSH reworked on OpenCode Go (`DeepSeek V4.1 Flash · Max`), capturing 40 red failures (`40 failed, 1 passed`) before closing all 5 blockers, 5 hardening items, and 4 extra boundary cases (+45 tests). At `6342c3a`, DSH, independent review, and coordinator clean copy each verified 346 / 346 tests passing with 0 skips (`guard=True`, `blocked=[]`, `unchanged=True`), 0 privacy hits (`34 / 34`), 20-conn delivery single-claim and 10-conn outbox concurrency passing, and 20 SQLite tables with 0 XHS-specific columns. Two minor non-blocking notes (`_safe_cell` interleaved invisible+whitespace prefix loop and early `TableOutbox.enqueue` client check) carry forward cleanly.
- **1E accepted** — [Verification receipt](docs/verification/1E.md) for `6c92265` relative to `0e47b9b`. Initial candidate `46c485d` passed 373 guarded tests, 51 plugin E2E checks, and 42 isolated real `dsh web` host checks, but the independent Antigravity reviewer (`oss-p1e-review`) caught 3 reproducible security blockers (`ops.js` silent reconnect leaking `X-Instance-Token` on `/challenge` `Connection: close` + omitted response identity accepted, `service.py` uncaught `ValueError` on malformed `Content-Length` + Keep-Alive request smuggling on 413 without `close_connection = True`, and missing cross-client HTTP Header / `client_id` / `workspace_id` rejection on `/api/v1/*` and proxy), plus coordinator clean-copy run caught Windows `dsh.cmd` teardown delay. DSH reworked on OpenCode Go (`DeepSeek V4.1 Flash · Max`), capturing red failures (7 pytest + 18 E2E) before closing all 3 security blockers and 6 hardening items (`c044440`). Round 2 independent review verified all security red-team attacks blocked (0 failures) and caught Windows `autocrlf=true` CRLF checkout drift on `plugin/lib/client.js`, resolved cleanly via 4-line `plugin/.gitattributes` (`6c92265`). On `6c92265`, independent review, DSH, and coordinator fresh `autocrlf=true` clone verified 380 / 380 guarded tests (`guard=True`, `blocked=[]`, `unchanged=True`), 74 / 74 plugin E2E checks, 42 / 42 real isolated `dsh.cmd` host proof checks with zero lingering processes, 34 / 34 privacy checks, and zero git drift after rebuild. All 34 / 34 rows in `tests/MIGRATION_MATRIX.md` are now verified.
- **Phase 1 ACCEPTED, MERGED TO `main`, AND PUSHED TO GITHUB (`0423ec7`)** — [Final verification & Phase 1 deliverables report](docs/verification/1F.md) verified from a fresh Windows `core.autocrlf=true` Git clone of `39fbe56` (380/380 guarded `verify.py`, 74/74 plugin E2E, 42/42 real isolated `dsh.cmd` host proof with marker `DSH-MXNGWBZR`, all 7 engineering checks + 5 invariants red-team probes passed, plus real Chromium Playwright end-to-end visual walkthrough on isolated `dsh --profile web` `0.3.0-rc.2`). Fast-forwarded local `main` and pushed `origin/main` to `0423ec7`.
- **Phase 1.1 ACCEPTED, MERGED TO `main`, AND PUSHED TO GITHUB** — [Phase 1.1 final verification report](docs/verification/1.1.md) for audited candidate `26997d5` (`1.1A` `4eb9ec1` + `1.1B` `34c532a` + `1.1C` `26997d5` relative to approved baseline `a688886`). Built the **high-ticket / heavy-decision deep-intent SDR screening, judging & continuous-calibration foundation** across **41 pure-stdlib + SQLite core modules** (`0` third-party deps, `0` per-pack hardcoding enforced by `tests/test_no_pack_hardcoding.py`, `0` SQLite schema drift, `0` Phase 2 creep) plus **4 zero-code pure-JSON high-ticket packs** (`design`, `aivideo`, `travel`, and brand-new local brick-and-mortar experiential clinic pack `dental`) and `_template`. Every sub-phase passed three-party separation (`DSH DeepSeek V4.1 Flash 1017 · OpenCode Go · Max` → context-isolated read-only `Antigravity Review gemini-4-neon` catching & closing 8 P0/P1 blockers in 1.1A and 6 P0/P1 blockers in 1.1B → coordinator clean-copy verification). Final three-party identical receipts on `26997d5`: **`469 / 469`** guarded tests passing (`exit=0`, `guard=True`, `blocked=[]`, `inputs unchanged=True`), **`45 / 45`** privacy & anti-pack-hardcoding checks passing, and live blind evaluation on **Magpie `DeepSeek V4.1 Flash`** across 69 anti-cheat held-out leads achieving **overall F1 `98.25%`** (vs keyword baseline `70.27%`, `+27.98pp`), per-pack P/R all `≥ 87.5%` (`dental` `100%` P/R/F1), **max F1 spread `6.67pp`** (`≤ 10pp`), **2-run uncached agreement `100.00%` (`69/69`)**, **cached 3rd pass `0` extra LLM calls**, **two-round human calibration reducing unseen `design` FP `1 → 0` (`F1 93.33% → 100.00%`) with `0` true buyers killed and `0` cross-pack impact**, **`8 / 8 (100%)` live LLM prompt-injection blocks**, and **`0` fabricated quotes passed**.
- **Phase 1.1.1 / 1.1.2 真实数据双盲加固与客户偏好分层 ACCEPTED** — [中文终验报告](docs/verification/1.1.2.md) 与永久任务规范 [CLIENT_PREFERENCE_TASK.md](docs/CLIENT_PREFERENCE_TASK.md)（提交 `44a7430` → `2a9ed5b` → `50261fb`）。经全隔离四方真题盲测（356 条真实帖子冷启动 + 180 条全新未测真帖防误放 + 214 条后期留出四向同题实证 + 4 包官方回归），实现 `INVALID_JSON` 掉单 `12 → 0`、OCR 乱码掉单 `1 → 0`、356 条冷启动召回 `79.56% → 85.33%`、跨包落差 `12.74pp → 8.39pp`、180 条全新未测老拒绝池垃圾漏放仅 `2.67%`（放行 39 条中 87.18% 为真买方）；落地「公共底座 vs 客户私有偏好层」物理抽离、5 项选填开包 SOP 底线卡、`≥ 2` 次重复建议确认制与 `EXPLICIT-ONLY` 防误杀护栏，彻底治愈旧版校准误杀 11 个设计真买家的回退（Auto 模式 0 误杀；开包 SOP 在 214 题严格/已判决及 200 题纯净对照均获精准率、F1、拦垃圾率第一，`design` 精准达 `91.49%` / F1 `92.47%`）。二轮红队审计与总控干净副本独立复验：**`496 / 496`** 守护测试全绿（`guard=True`, `blocked=[]`, `inputs unchanged=True`）、**`45 / 45`** 隐私与零硬编码全绿、Exam 3 **5/5** 硬门禁全绿（`dental` `100%`、一致率 `100%`、注入拦截 `8/8`、全部放行引文 `100%` 逐字溯源 0 编造）。现已具备合并 `main` 并进入 Phase 2（[phase2_design.md](phase2_design.md)、[PHASE2_TASKS.md](PHASE2_TASKS.md)）的全部前置条件。
- **Governance & Dispatch** — Due to Codex weekly quota exhaustion on 2026-12-14, the Product Owner designated Antigravity as Coordinator and a separate, context-isolated Antigravity session in `*-review` worktrees as Independent Read-Only Reviewer while DSH remains Primary Builder. The test runner uses a dedicated virtual environment, temporary profile directories, and an environment allowlist.
- **Acceptance** — DSH reports its changes and first run directly to the coordinator in Orca. A separate read-only reviewer checks the exact candidate, scope, evidence and order. The coordinator verifies independently in a clean copy and records a verdict before issuing further work. A worker report alone never releases a package.
- **1A review history** — Returned `5af8db0` despite 53 passing tests. DSH revised and reported 66 passing tests. At `a03ddf8` the reviewer identified additional encoding, authorization, feedback and optional job reply cases. Codex reproduced and addressed these in `309a1cb`. Independent review cleared the candidate. Codex verified 68 passing tests, 25 leak probes, 12 invalid sample edits, an optional reply removed and one directory escape using a mock target.
- [x] Reviewed the main call paths and selected regression assertions. Recorded [initial decisions for 105 tracked Python files](PHASE1_TASKS.md#inventory) in the reference core. This number describes the source inventory only.

## Completed
- [x] Initialized clean local Git repository (`main`)
- [x] Added `README.md`, `LICENSE` (MIT), `.gitignore`, `AGENTS.md`, `EXECUTION_PLAN.md`, `PROJECT_STATE.md`
- [x] Created public GitHub repository and pushed initial commit

## Handoff
1. The private installation runs scheduled jobs. Keep all OSS environments isolated for development, testing and daily use. On the shared machine, exclude port 8520 and all existing DSH profiles, browser sessions, credentials, data, jobs, callbacks and delivery targets. Use simulated services for isolation checks.
2. Start future work from the accepted project branch including this handoff. Keep [synthetic inputs](tests/fixtures/inbox.json) independent of [expected results](tests/expected/expectations.json). A clean Git export includes the privacy test. Update the [migration matrix](tests/MIGRATION_MATRIX.md) with real implementation, test and evidence paths only after each package passes.
3. Extract in order. 1B covers workspace ownership, generic signals, storage, deduplication and local identifiers. Require [coexistence evidence](EXECUTION_PLAN.md#coexistence) before integration. 1C consolidates screening, judgments, caching, retries and limits. 1D covers human decisions, export and simulated delivery. Record which implementation and executed test replace each retained behavior.
4. In 1E, DSH connects the real sidebar and read-only command to that engine. In 1F, Codex repeats the [host test](EXECUTION_PLAN.md#dsh-proof) from a clean copy with new input, verifies the [seven engineering checks](EXECUTION_PLAN.md#phase1-done) and tries to break all five invariants.
5. Record accepted packages, outstanding blockers and receipts here. Provide the migration comparison, an independently runnable candidate with isolation results, and a recorded host run with a verdict. The Product Owner reviews the phase outcome. Live sourcing begins in Phase 2. Full preset and distribution checks follow in Phase 3.
