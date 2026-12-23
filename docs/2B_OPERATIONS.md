# 2B 小红书只读双源与真判官操作说明（中文）

本说明对应 2B 离线候选：实现已完成并通过离线回归、插件 E2E、隔离宿主与独立浏览器验证；**真实 BSK 登录采集、真实 Magpie 判官与真实 TikHub 调用仍需总控另行在隔离环境安排并验收**。本仓库不包含任何真实账号、凭据、路径、帖子、评论、链接查询令牌或日志。

## 1. 隔离红线

- 只使用显式指定的独立运行根目录、独立 `BSK_HOME`、专属浏览器实例与专属 scope；脚本拒绝默认 `DSH_HOME` / `DSH_AGENTS_HOME` / `BSK_HOME`、默认 `~/.bsk` 目录、Git 根目录与驱动器根目录，也拒绝宿主 8520 端口。
- 子进程环境固定 `BSK_AUTO_START=0`、最小环境变量，不继承 DSH/BSK 默认目录；不会启动默认 daemon、借用现有浏览器、自动绑定第一个浏览器。
- 2B 不实现 IM 推卡、真实外发、定时任务或 2C 调度；不绕过平台验证、限流、风控、登录或接管异常。
- 真实业务请求**只**能由总控在隔离真机条件具备后，从本工具的显式命令发起；DSH 施工阶段实际外发请求为 0，TikHub 实际调用条数为 0、花费为 $0.00。

## 2. 工作区配置（仅本工作区 `secrets.env`）

所有配置只经 `WorkspaceContext.read_credential` 读取本工作区 `workspaces/<mode>/<client>/secrets.env`，不存在进程环境变量或系统凭据回退。接口、运行记录和报告均不回传密钥或私有地址。

| 键 | 适用 | 说明 |
|---|---|---|
| `DEEPSALE_LLM_BASE_URL` / `DEEPSALE_LLM_API_KEY` / `DEEPSALE_LLM_MODEL` | 真实判官 | 标准 OpenAI 兼容接口；Magpie `DeepSeek V4.1 Flash` 由总控在真机环境配置。可选 `DEEPSALE_LLM_FALLBACK_MODELS`、`DEEPSALE_LLM_TIMEOUT_S`、`DEEPSALE_LLM_MAX_ATTEMPTS`、`DEEPSALE_LLM_PROVIDER`（提供方提示，如 `magpie`/`deepseek` 走兼容请求参数）与 `DEEPSALE_LLM_DISABLE_THINKING`（显式关闭思考）等既有键；代码不硬编码具体个人模型名。 |
| `DEEPSALE_BSK_HOME` | BSK 免费线 | 绝对路径、已存在的独立 BSK 数据目录；不得为默认 `~/.bsk`、不得位于其他工作区目录；外部目录首次使用会原子绑定归属标记，已被其他工作区绑定时拒绝且不写租约。 |
| `DEEPSALE_BSK_BROWSER` | BSK 免费线 | 已确认专属的浏览器 `instance_id`（来自 `bsk status --json` 的 `browsers[].instance_id`），必须按该字段唯一匹配且 `version_skew=false`、`unresponsive=false`，不自动取第一个。 |
| `DEEPSALE_BSK_SCOPE` | BSK 免费线 | 本工作区专属 scope 名称。 |
| `DEEPSALE_BSK_DEDICATED` | BSK 免费线 | 必须为 `1`/`true`/`yes`/`on`，显式确认浏览器与 scope 专属。 |
| `DEEPSALE_BSK_MAX_TOTAL_LOADS` | BSK 免费线 | 工作区持久化加载总上限（搜索/详情/验活页面加载计数；默认 2；重启、切包不重置）。 |
| `DEEPSALE_BSK_MIN_BATCH_INTERVAL_S` | BSK 免费线 | 批间最小间隔，默认/最低 2400 秒（40 分钟），只能调大不能调小。 |
| `DEEPSALE_BSK_MAX_LINK_READS` | BSK 免费线 | 单次搜索最多读取的候选链接引用数（1–40，默认 12），避免读完全部 88 个链接。 |
| `DEEPSALE_BSK_MAX_SETTLE_STEPS` | BSK 免费线 | 可选；本页只读等待重取观察的硬上限（0–4，默认 2），不增加加载/点击/翻页/导航/重试。 |
| `DEEPSALE_BSK_SETTLE_DELAY_S` | BSK 免费线 | 可选；每次本页只读等待间隔秒（0–2，默认 0.2）。 |
| `DEEPSALE_BSK_COOLDOWN_S` | BSK 免费线 | 普通环境错误后的失败冷却秒数（默认 60）。 |
| `DEEPSALE_BSK_OCR` / `DEEPSALE_BSK_MIN_INTERVAL_S` / `DEEPSALE_BSK_TIMEOUT_S` / `DEEPSALE_BSK_BIN` | BSK 免费线 | 可选；OCR 失败自动降级不阻断；节流 0–60s；子进程超时 0–120s；`bsk` 可执行文件路径。 |
| `DEEPSALE_TIKHUB_API_KEY` | TikHub 付费线 | 仅本工作区凭据；缺失时即使开闸也不可用。 |
| `DEEPSALE_TIKHUB_CALL_COST_CENTS` | TikHub 付费线 | 可选保守单次成本（美分），不得低于文档口径 1 美分；预算扣减始终使用该上界。 |
| `DEEPSALE_TIKHUB_TIMEOUT_S` | TikHub 付费线 | 可选单次 HTTP 超时（默认 20s）。 |

## 3. BSK 免费只读线

### 3.1 真实 CLI 0.6.0 契约

- `status --json`：顶层 `ws_port` 必须为 1–65535 的整数（`browsers[i]` 没有 `ws_port`，严格忽略其中同名字段，拒绝 bool/字符串/浮点等非法类型）；`browsers[i]` 必须含字符串 `instance_id`、布尔 `version_skew` 与 `unresponsive`，按配置的 `instance_id` 唯一匹配，缺失、重复匹配、版本偏移、无响应或字段类型非法即拒绝，不发起 open；匹配浏览器显式 `logged_in=false` 或顶层未登录标题/登录态优先于端口与流程检查，立即停并挂人工墙。登录体检状态按最近观测持久化（`not_checked`/`connected`/`session_active`/`login_required`/`browser_unavailable`）。
- 已有 scope：先 `sync --scope <scope> --json`（**不带 `--browser`**）取最新 `context_id`、`observation_id`，再 `navigate <白名单公开 URL> --scope <scope> --context ... --observation ... --json`，校验 `reached === true` 与 `final_url`（同域白名单 + 路径/笔记 ID 匹配），再有界 `sync`。`sync` 的 `url` 可为空，不据此报错。空 scope 的 `sync` 返回顶层 `code=not_found`、`message=no active session in scope ...`（或等价无活动会话输出）时视为无会话，再执行首次 `open`。仅在**新批次首个搜索预检**中，`sync` 非 0 且结构化 `code=not_found`、`data.reason` 精确为白名单 `session_idle_timeout`、`data.session_id` 与 `message` 中的会话/当前配置 scope 均匹配已存本工作区所属会话记录（配置指纹/会话/标签完整且属于当前 scope）时，才视为专属会话自然空闲到期、按正常加载预算首次 `open` 专属公开搜索；判定前先排除显式未登录/风险信号，顶层与 `data` 中显式 `session_id`、`tab_id`、`scope` 须逐项与已存会话、标签及当前配置 scope 核对，冲突或无效值止于 `sync` 并挂人工墙。批间 40 分钟冷却、加载上限与环境/人工失败规则不变。非白名单原因（取消/接管/权限/会话异常/风险/登录/未知）、缺结构字段、错会话/错 scope、无已存归属记录或中途 `sync`/重载场景一律按原 CLI/环境失败停止，不重载、不重试、不清零限额、不绕墙。不会对同一 scope 反复 `open`。
- 首次无会话：`open <URL> --browser <专属> --scope <专属> --no-focus --json`；仅接受官方域名的公开搜索 URL 或规范详情 `/explore/<24位ID>`。
- **专属会话所有权与身份规范化**：报告/工作区持久化 `run/bsk_usage.json` 中 `session`（配置指纹 + `session_id` 字符串 + `tab_id` 正整数；仅当前工作区 open 成功后写入）。open/sync 必须带齐且匹配当前会话/标签身份；`read` 不带 `session_id` 但必须返回正整数 `tab_id`、`page_url`、`frame_url`=page_url、`frame_id`、`title`、`captured_at`、`items`、`truncated`、`scope=current_dom`；`click` 仅返回正整数 `tab_id`、`used_ref`、`x`、`y`；合法点击前后 session/tab 稳定、context 可变化。所有身份入口统一严格规范化，bool、字符串数字、0/负数、浮点、空值或非法类型一律拒绝。存在 scope 会话但本工作区无所有权记录、目录/配置指纹变化、身份缺失或变化、页面出现 `/login`/“未登录”标题、错误页、作者或评论页父帖身份不匹配时一律立即停止并挂人工墙，不复用未知/其他用户会话；同一专属浏览器的并发驱动通过 `BSK_HOME` 内非阻塞租约互斥，进程异常退出由操作系统释放。所有响应先核验风险（登录/未登录/验证码/限流/风控/接管/普通错误页）、页面类型、URL/搜索词、可解析帖号、存在的 `frame_url` 同帖绑定与会话身份，再处理普通 `error` 或可选字段；首个明确冲突（错帖、错搜索词、错页面类型、错 frame、错 click 引用、身份变化）立即停止并挂人工墙，之后不再发起任何 CLI 调用，不继续后续 `click`/`sync`/`read`。未渲染仅指仍停留在本次搜索词对应的搜索页或页面尚未渲染，允许有界只读等待；已识别出不同帖号（包括 `/search_result/<其他ID>`）属于明确错帖，不得以“旧页”名义重试。详情帖页允许 `/explore/<ID>` 或同站同帖 `/search_result/<ID>` 形状；`frame_url` 必须与当前页面类型及帖号一致。`navigate` 响应只变化整数 `tab_id` 且无新 context/observation 时立即按身份变化停止，不继续 `sync`/`read`；open/navigate 的搜索词或帖号与目标不符同样立即挂墙。
- 搜索：从 VOM/observation 文本解析形如 `@e315 link "标题"` 及无文字裸 `@e44 link` 的 link 引用（`button` 等非 link 行不解析、不点击）；优先正文结果组的裸 link 及相邻 link（无裸 link 时保留原顺序），多组裸 link 从尾端向前优先，避免固定序号、隐私/页脚文字或特殊词规则；同一个 ref 在一次搜索的多次 `sync` 间只尝试读取一次，总额度仍严格受 `DEEPSALE_BSK_MAX_LINK_READS` 本地读取硬限约束，不增加页面加载/点击/翻页/导航次数。逐个用 `read --ref @e315 --fields-json [{"key":"href","read":"attribute","attribute":"href"}] --scope <scope> --context <最新context> --json`（**read 不接受 `--observation`**）读取相对/同域 href；命令侧仍严格确认 `--scope` 等于本工作区配置的自定义 scope，响应侧按真实契约校验固定 DOM 范围 `scope=current_dom`（不是会话名）、`tab_id` 与所有权一致、`page_url` 为同域搜索结果页；仅接受 `/search_result/<24位ID>` 或 `/explore/<24位ID>` 且精确同域的链接；查询令牌（如 `xsec_token`）只在内存中校验，**绝不入库、不记录、不输出**。只有本轮同页刚经 `read --ref` 验证为合法公开笔记 href 的 ref 才登记候选；`click` 前再次核对候选的 `context_id`/`observation_id` 与当前新鲜上下文一致，否则拒绝，用户/作者链接不会被当作笔记打开；裸 link 命中并验证成功后该结果组立即停止继续探测。
- **本页只读等待（硬上限）**：搜索 `open` 初屏可能只有导航/通用页脚链接（跳过通用标签），详情 `click` 后可能尚未渲染；只允许在同一页用有上限的只读 `sync` 重取最新观察与目标核验（默认最多 2 步、0–4 可配），搜索/详情读空时重取最新观察与重读 body，绝不增加线上加载、点击、翻页、重新导航或重试；一旦出现登录/验证/限流/风控/接管标记、错误页、不同笔记 ID/会话身份变化立即停止，不使用通用页脚或普通正文中的“登录/验证码/风控/限流”等单词误报；错误页、空页、`page_url` 不匹配均不得误放为有效笔记。
- 详情：仅对刚核验的同一观察/文档中的引用执行 `click <ref> --context ... --observation ... --scope ... --json`（`navigate`/`click` 保留 context+observation，合法点击前后 `session_id`/`tab_id` 必须稳定、`context_id` 可变化），并校验 `used_ref` 精确等于请求的 `@eN` 或仅去掉单一前导 `@` 的 `eN`（严格大小写与数字原串，拒绝缺失、空白、重复前缀、错号/错页）、正整数 `tab_id`（真实返回还含 `x`/`y`）；随后 `sync` 取最新 context/observation，`read` 只带最新 `--context`（不带 `--observation`）并核对返回 `scope=current_dom`、`tab_id`、`page_url` 后再解析。只允许：
- `read --selector body --max-nodes 1 --scope <scope> --context <最新context> --json` 读取 `#detail-title`、`#detail-desc`、`.note-content .date` 的 text；`read.page_url` 必须验证为请求的笔记 ID，不匹配即失败；
  - 作者只读 `.author-container a` 的 href，且仅当唯一作者 ID 时采用，歧义则匿名；
  - 首屏评论只读 `--selector ".comments-container .comment-item" --max-nodes 4` 的 `id` 属性（`comment-` + 24 位 ID）、`.content`、`.date`、`.author a` 的 href；禁止点击展开。
- 只允许 `status`、`sync`、`open`、`navigate`、`read`、`click` 六类只读子命令/动作；模块内不存在 daemon、evaluate、fill、focus、坐标点击、点赞、评论、关注、私信或外部写调用。不自动 `close` scope，以复用会话避免反复 `open`。

### 3.2 强制限额、冷却与熔断

- 每轮（run）固定上限：1 次搜索、1 篇详情、最多 4 条首屏评论、不翻页、不重试；请求超出即拒绝，不静默放宽。
- **批间至少 40 分钟**：工作区持久化 `run/bsk_usage.json` 记录上一批时间，重启与切换行业包都不重置；冷却期内 `/runs` 返回 `source_not_available`（detail=`batch_cooldown`），不产生任何 CLI 调用。
- **加载总上限**：默认 2，可用 `DEEPSALE_BSK_MAX_TOTAL_LOADS` 配置；每次搜索/详情/验活加载前原子扣减并持久化，耗尽报 `load_limit_reached` 并停止；已读笔记持久化跳过（`skipped_reads`），不重复加载详情，也不重复消费模型。
- **已读跳过、零产出早停**：搜索零可用链接直接早停；重复/已读跳过触发早停，不翻页、不重试。
- **失败冷却**：普通环境错误（CLI 退出、超时、浏览器未连接等）进入冷却（默认 60s），连续 2 次触发工作区唯一 `RiskGuard` 熔断墙。搜索步骤成功不再提前清零连续失败计数；只有相应详情/整批成功（或人工恢复）才清零，因此连续两批详情失败会累计触发熔断，中间整批成功则清零。
- **首个异常信号立即停止**：登录/扫码/未登录、验证码/安全验证、限流/访问频繁、风控/受限页、接管异常、`user_aborted` 任一出现立即停止且**首次即挂墙**，不绕过、不重试、不降级到其他浏览器。
- **人工恢复**：设置页「人工解除熔断」或 `POST /api/v1/risk/resume`（`actor="human"`）只清除熔断墙并重置环境失败计数/冷却；不重置额度、日计数、累计命中、批间计时与已用加载次数。批间 40 分钟与加载上限仍需人工等待或调整配置。
- **验活（2C 可复用）**：`POST /api/v1/leads/{code}/verify` 只用 BSK 免费线重新只读打开规范详情并校验 `page_url` 笔记 ID、标题/正文、发布时间与任务时间窗口、可确定的作者身份与快照一致；删除/过期/超出任务时间窗口/作者变化/内容变化/解析失败/配置缺失/限额/熔断一律 `allowed=false`，绝不回退付费线；评论复合 ID 明确标注 `comment_verification_unsupported`（不误报可验活）。验活计入加载总上限与冷却/熔断。

## 4. TikHub 付费只读线（默认零请求）

- 仅三个只读 GET（App V2 搜索/评论 + Web V3 详情）：`/api/v1/xiaohongshu/app_v2/search_notes`（`keyword`、`page=1`、`sort_type=general`）、`/api/v1/xiaohongshu/web_v3/fetch_note_detail`（仅 `note_id`，只读正文，兼容 `normal`/`video`；不传 `xsec_token` 或浏览器数据，旧 `get_note_detail` 与 `app_v2/get_image_note_detail` 不在白名单且无自动回退）、`/api/v1/xiaohongshu/app_v2/get_note_comments`（`note_id`、`cursor=""`、`index=0`）。无分页、默认不重试、无请求体、无重定向/代理，固定 `https://api.tikhub.io` 主机与路径白名单；仅解析响应 `data` 节点，搜索响应缺少有效 `data` 容器（例如只有顶层 `items`）时直接 `search_unparseable` 停批，不把顶层字段当成功、不继续详情/评论/模型，搜索也不把嵌套用户对象当笔记；3xx、响应内业务码 401/403/429/3xx、HTTP 429 与业务 429 均在首个响应停批不重试、最终响应主机变化、详情身份冲突或缺失、详情选中正文真实 ID 与请求不符、评论结构缺失不可解析、评论父帖/评论自身 ID 冲突或鉴权限流异常均立即停批并使用安全错误码（不回显响应原文）；已到达传输的尝试保守结算一次，不重试不多扣，3xx 计费一次且不重试。Web V3 详情仅接受外层 `data` 内的嵌套信封（`ok`/`status`/`code`/`success`/`msg`/`data`）且 `items` 为列表；嵌套成功 `code=0`/`200`（以及 `ok=true`/`success=true`/成功 `status`）不得误判为失败，内层显式业务失败标记（如 `ok=false`、`success=false`、非成功整数 `code`/`status`）在成功计数前拦截为 `detail_business_failed`，不记成功、不重试、不缓存、不继续评论/下篇/判官，成本仍按已发送尝试保守结算，运行错误明确提示“详情服务未返回可用笔记，已停止，未重试”，且不误称无权限或已扣费；其余缺 `data`/`items`/`note_card` 或结构不可解析仍为 `detail_unparseable`，错帖仍为 `note_identity_mismatch`；正文路径各层（`data`、`data.data`、`model_type="note"` 项的 `id`、`note_card.note_id`）显式身份逐项校验并须与请求精确一致，`item.id` 与 `note_card.note_id` 均须存在并分别匹配请求，任一缺失、冲突或夹带其他帖号均拒绝（显式身份冲突/缺失 `note_identity_mismatch`，结构不可解析 `detail_unparseable`），不把 `user`/评论/`params` 回显当身份，不得误吞别的笔记，旧 App V2 详情载荷不兼容且不得绕过；`note_card` 须为 `normal`/`video` 且正文只取 `desc`（禁止 `content`/`body`/评论等替代），时间取 `time`（毫秒字符串）或 `last_update_time`，作者取 `user.user_id`/`nickname`，互动仅白名单保留 `liked_count`/`collected_count`/`comment_count`/`share_count`，忽略 `xsec_token`、`image_list`、`cursor_score`、`msg` 等敏感或无关键；评论只解析 `data` 下一个明确的受支持评论列表容器（`comments`/`comment_list`/`commentList`/`comment_data`/`commentData` 或列表本身），存在明确 `comments`（即使为空）时不把并列 `items` 当评论；评论项身份冲突、非对象或无内容不可解析均拒绝，不静默跳过。
- **四重门同时满足才可请求**：本工作区人工显式开闸 + 运行请求显式选择 `source="tikhub"` + 本工作区存在凭据 + 正数预算上限。默认 `EgressGate` 关闭、预算 0、凭据缺失即拒绝，健康检查/连通检测不旁路开闸，也不发起任何 TikHub 请求。所有工作区受信状态文件（授权 `egress.json`、预算 `budget.json`、风险 `risk.json`/`env_guard.json`/`run_guard.json`、BSK `bsk_usage.json`、试跑 `tikhub_trial.json`、付费缓存及查询调词状态等）在读取、初始化、加锁和原子更新时均校验本户物理归属：拒绝硬链接、symlink/目录联接替换与跨工作区复用；任一状态损坏或归属异常即保持原文件并按对应 `*_state_abnormal` 锁闭，开闸判断与请求均为零放行，不以清账方式恢复。
- 配置接口 `POST /api/v1/settings/sources` 要求 `actor="human"`、`confirm=true`、`source="tikhub"`、`enabled` 布尔值；开闸时预算必须为正数（`budget`/`budget_cents` 或精确到美分的 `budget_usd`）。开闸/关闸只写本工作区状态文件，不发起网络请求。
- **预算与成本**：文档口径 0.01 美元/请求；调用前在 `run/budget.json` 原子预留单次上界，随后无论成功、失败、超时、5xx、坏 JSON 或重试都按实际发出尝试结算扣减（重试逐次计费，宁保守不超支）。预算账本严格校验必需字段齐全（缺失即异常锁闭，不按首次零值放行）、类型、非负与 `reservations` 明细/总额一致；`egress.json` 同样要求 `enabled` 与 `outbound` 齐全合法；`bsk_usage.json` 已有文件缺少 `loads`/`last_batch_at`/`read_notes`/`session`/`login_status` 任一字段即 `usage_state_abnormal`。字符串 `"false"` 不开闸；账本异常（含重启未决明细缺失、字段残缺）时保留现场、`available=0, abnormal=true`、`state_abnormal` 且不发起请求；不以清账方式恢复。并发预留经文件锁原子化，不超支；正常重启时未决预留保守转为已花，不回到可用额度。
- **正常产品预算与逐批限额**：正常产品没有全局终身 42 请求上限；每次请求仍逐笔从本工作区 `run/budget.json` 预留并结算扣减，按用户显式设置的预算累计消耗（跨驱动实例、跨批、重启、切换任务或行业包都不清空历史 `spent` / `outbound`，也绝不自动提高预算）；`options.max_requests` 是单批逐实例上限（TikHub 允许 1–200，默认 21），不翻页、默认不重试；闸门默认关闭且预算为 0 时不发起任何请求。任何账本/状态异常（含 `egress.json` 无法解析或 `outbound` 非法）严格锁闭为 `state_abnormal` / `*_state_abnormal`，保留现场且零请求；预算不足/耗尽立即停止并标记 `budget_exhausted`。
- **侧栏 TikHub 小批试跑（默认选中）**：任务页选择 TikHub 付费线时提供可取消的“小批试跑”勾选框，显示本批上限（1 次查询/1 页、2 篇详情、每篇 1 次首屏评论最多 20 条/帖、合计最多 5 次请求、0 重试、预计最高费用按当前单价显示）并提示首个技术错误即停止新增外发。前端经既有 `options` 发送 `small_trial=true`、与界面展示同源的后端小批上限及当前显示的最高费用报价 `max_cost_cents`；若后端小批限额缺失或与单价/费用不一致，则禁止开跑并提示刷新。后端 `parse_options` 强制校验并在未给出上限时套用预设，任何冲突（如放宽查询/详情/请求/重试、关闭评论、评论条数为 0）在发起请求前以 `invalid_options` 拒绝且不改账本。服务端按当前工作区单价严格校验报价，缺失/布尔/非法/旧报价均 `invalid_options` 拒绝并提示刷新，不创建运行、不提高账本；worker 执行前再次严格校验持久化配置（`small_trial` 必须为真布尔，缺失/假值却带报价或整数 1 等不得退回普通批）及持久化计划（`plan.queries` 不得超过 `max_queries`，超限不执行后续词），并在构建实际 driver 后、任何出网前再按持久化报价与 driver 实际单价核对。小批判官仅本批强制 `max_attempts=1`、禁止 fallback，首次 500/超时等进入 `needs_rejudge` 后立即停批不再调后续并保留已采数据；普通批判官重试/fallback 及批选项不变。小批试跑仍走既有开闸/预算/人工确认/试跑上限、付费缓存、同帖去重和模型判官，不写死或修改私有授权与历史账；首个来源/详情/评论/判官技术错误立即停批；首篇评论 403 或结构异常时仅产品缓存保留已付详情供后续补回，当批不写入该帖记录，其余已收记录保留。状态页同时标明“全局 API 单批上限”与本批小批上限。
- **显式工作区试跑上限（仅真机首测授权）**：本次授权试跑的 42 请求 / 0.42 美元上限不写死在产品驱动里，而落在真机首测工具与本工作区显式试跑设置 `<root>/workspaces/default/run/tikhub_trial.json`（`version=1`、`max_requests<=42`、`budget_cents<=42`、`created_at`）中。该设置由 `tools/first_trial.py --source tikhub --enable-paid --confirm-paid --budget-usd 0.42` 与 `.tmp/2b_paid_acceptance.py run` 在缺失时原子创建，已存在更低上限时原样保留、严禁自动提高；已有更高/畸形/未知字段/非正整数等异常一律 `trial_state_abnormal` 锁闭并保留文件。设置存在时跨驱动实例、跨运行、跨任务/包在预算预留事务内原子校验 `spent+reserved+amount<=budget_cents` 并在外发闸门计数更新事务内原子校验 `outbound<max_requests`（跨进程不会同时越过），耗尽返回 `request_limit_reached` / `budget_exhausted`；关闭、重启或提高普通钱包预算仍保留历史 `spent`/`outbound`，普通工作区没有该文件即仅按显式预算与逐批 `options.max_requests` 放行，不存在普通用户终身 42 次上限；旧版完整字段 `budget.json`/`egress.json` 落账文件保持兼容。
- **复用、补抓与主动刷新**：同一工作区同一 `task_id` 的已付搜索/详情/评论结果保存在本工作区 `cache/tikhub_paid/`（校验异常时锁闭）；重跑默认复用已付结果（`reused_searches/reused_details/reused_comments`），详情已付但评论因预算中断时先落盘详情、下次仅补抓评论（`comment_backfills`）；显式 `options.refresh=true` 才重新付费抓取；`include_comments=false` 或 `max_comments=0` 时跳过评论请求。不同任务仍按新批查询正常付费，不牺牲有效新批。缓存文件绑定本工作区所有权与 `task_id`，缓存的读、建目录、加锁、替换前均调用本户 `require_owned` 核验链接/联接/硬链接；首次付费请求前还会预检缓存目标、确定性锁文件及同目录独占临时文件/原子替换可用性，已有目标只读或不可写时在发起任何搜索/详情/评论传输前按 `cache_state_abnormal` 拒绝（不新增传输、不扣费、不改原文件），任一目标路径（含临时名）超过 Windows 259 字符边界或目录不可写时同样安全拒绝；状态临时名按剩余路径预算自适应缩短，预检/写入只清理本次 `O_EXCL` 独占创建成功的临时文件，碰撞到已有同名文件时保留原文件与残留。条目按白名单只保存帖/评论必要字段（不落原始嵌套评论或令牌标记），读回时逐条校验外层与内部 `note_id` 一致，错帖/坏结构/跨户复制/刷新前坏缓存一律在发起付费请求前 `cache_state_abnormal` 锁闭并保留现场。
- 停止/取消/熔断在每次尝试前、等待后、预算预留后和真正发送前复检；关闸与放行互斥，账本锁等待结束后再复检停止/关闸/风控，未发送则撤回外发计数与预算预留且零传输零扣费；已发出尝试按保守口径计费。样例源与 BSK 免费线不触发 TikHub 扣费。

## 5. 真判官、重判、缓存与 2C 预留

- 真实来源运行强制使用 `llm_judge.OpenAICompatibleJudgeClient`，复用 `prompt_builder`、`feedback_profile` 生效后的行业包、`judge`、`claims` 逐字证据核验、`admission` 缓存与 `rejudge.apply`；未配置真实模型时直接拒绝真实来源运行（`judge_not_configured`），**绝不回退样例判官**。
- `POST /api/v1/settings/test-llm` 仅检测本工作区配置的模型端点，返回 `ok/configured/reachable/error_code/latency_ms`，不回传密钥、地址、模型名、提示或响应原文。
- 连通探测使用短确定性提示 `Reply only OK`、`max_tokens=32`、`temperature=0`、`stream=false`；按配置 `DEEPSALE_LLM_DISABLE_THINKING=1` 或既有提供方识别（`DEEPSALE_LLM_PROVIDER` 以 `magpie`/`deepseek` 开头，或模型名含 `magpie`/`deepseek` 家族标识）与判官共用同一逻辑发送 `thinking: {"type": "disabled"}`，其余通用 OpenAI 兼容端点不附加未知思考字段，避免真实思考模型只返回推理内容/空正文。探测严格要求正常响应为 `choices[0].message.content` 非空普通文本（忽略推理字段），空对象、空/空白正文、`{}`/`[]`/`null` 内容与错误信封均不算连通；判官判定同样只解析普通 `content` 并按同一提供方规则禁用思考，确保真实模型返回可解析的普通 JSON 内容。
- 判官探测与判定默认禁用重定向（不把 Bearer 转发到其他端口），`3xx` 记 `redirect_forbidden` 不重试；探测与判定均校验响应契约，不向接口或日志回显响应正文、提示、密钥、地址或模型配置。
- 超时/传输错误/不可核验材料（含空材料 `{}` 缺契约、伪造引用）进入 `needs_rejudge`，记录 `error_code`、`failure_reason`、`failure_count`、`last_failure_at`、`next_retry_at`（有界指数退避 30s 起、上限 900s，仅预留 2C 使用，2B 不自动调度重试）；同条多次失败累计计数并在每次失败发生时取真实时点计算 `last_failure_at`/`next_retry_at`（保留原任务判定基准时间用于时间窗与规则）；错误只保留固定分类与内部序号，不回显模型响应或模型自填 `claim_id`。
- `POST /api/v1/rejudge/run` 只重判技术失败项，按原任务快照/规则指纹/判官版本回写；人工重判与同任务来源重跑在调用模型前对同一判定身份共享同一原子领取，写回时复核领取身份/规则/判官版本/人工与交付保护，任一先进入时另一入口跳过且不重复计模型调用或失败次数；真模型项拒绝调用者传入 `replies`（400 `replies_not_allowed_for_real_judge`）；已人审或已交付项受保护，不覆盖；真模型配置缺失时跳过而非改走样例。单次同步重判请求有约 45 秒处理预算，剩余项留在队列由下一次显式请求继续，避免长时间队列超过侧栏代理超时；停止/关闸在各等待后与实际外发前生效，末态服从已确认停止。
- 重跑同一对象且同工作区/规则/判官版本命中 `admission_cache`，`model_calls=0`、`cache_hits>0`；跨 BSK/TikHub 同一帖经同一个 `XiaohongshuAdapter` 规范化，同一任务下去重为同一 source/content/lead，评论与父帖分开且评论 ID 归一化。

## 6. 拒因调词

- `GET /api/v1/query-plan?pack=<name>&version=<version>[&task_id=...|&goal=...&city=...]` 或侧栏「拒因调词与词表对账」预览。
- `query_planner.py` 单一模块合并：拆词、仅基于当前任务/行业包及版本与本工作区拒因直方图（人工拒因 + 自动 reject_code）的调词、词表对账（同任务/包/版本连续 2 次实际执行的零产出查询建议移除/记录）与早停阈值。状态文件名按完整任务、包、版本摘要生成（中文/非 ASCII 任务号不会碰撞），文件内写入并校验任务/包/版本身份；不读取全局行业、不跨工作区/跨包/跨版本共享状态；未实际执行的计划词不计入零产出，历史有产出不影响后续连续两次零产出的判断；`task_id` 冻结的行业包与预览请求 `pack/version` 不一致时返回 `task_pack_mismatch`。
- 调词只在当前任务条件与包字段内追加/前置候选词（如城市、买家求购线索词、预算词），不发明业务词、不改写历史任务；拒因不足阈值时动作 `no_change`。

## 7. 侧栏与接口速查

- 就绪体检 `GET /api/v1/readiness`：逐源展示 BSK 登录/隔离指引、缺失配置键名、限额/加载计数/批间剩余；TikHub 开关、单次成本、预算/已用/预留/可用、计划请求上限；真实判官配置状态；风控熔断与人工恢复。
P2B-1 起侧栏固定为五段导航：**任务 / 线索处理 / 线索库 / 数据看板 / 设置**；后端接口、数据库、限额与安全口径不变，仅重组展示层并隐藏机器字段（必要诊断放默认折叠详情/设置）。

- 「任务」视图：左侧任务列表与右侧任务详情；新建/改需求（行业包中文显示名、城市、自然语言目标）；「数据源与高级选项」折叠区保留抓取源选择（离线样例 / BSK 免费只读线 / TikHub 付费只读线，未就绪不可启动且不回退样例）、「沿用任务编号」、本轮标记与小批试跑选项；实时阶段与人话计数（加载/搜到帖子/合格/待审核/已读跳过等）与立即停止；主界面不显示 run/task/batch 内部 ID、AI plan、缓存/计费/技术失败等调试字段。
- 「线索处理」视图：子标签 待审核 / 待推送 / 已推送（2C 占位，不伪造记录）；待审核列表与审核抽屉显示人话标题/摘要、行业包、城市/来源和真实证据，`打开原帖` 仅接受 `http(s)` 并保留查询令牌；人工操作为 `通过 / 拒绝` + 选填自然语言拒绝原因（空原因可拒绝），通过只进入待推送、不自动外发；待重判队列非空时显示异常提示与一键重判。待推送卡片接入既有授权二次确认、本地模拟执行、取消/撤回/重试与 A/B/C/D 回执，清晰标注“本地模拟/无真实外发”。已拒绝项以 `rejected_human` / `rejected_auto` 如实展示。
- 「线索库」视图：搜索框对已加载线索（`GET /leads?limit=500`）做前端即时筛选并如实标注范围；状态/任务/行业包筛选、原帖链接、CSV/HTML 导出；导出固定为全工作区已通过项并在界面说明，导出历史在设置中仅展示相对路径。
- 「数据看板」视图：只消费既有 `/status` 的 `funnel` 与 `/runs[].counts`，展示总线索/待审核/待重判/已通过/待推送/本地模拟交付、漏斗分布、A/B/C/D 回执（A 已联系不计成交，仅 D 计成交）与近期运行；缺失值显示 `—`，不造转化率/归档数/真实推送数。
- 「设置」视图：按组承载既有全部能力——连接与工作区、抓取来源与安全状态（BSK 登录/隔离指引与限额、TikHub 默认关闭与预算开关、人工解除熔断）、模型与付费源（真实模型连通检测、TikHub 成本核对）、本机数据与导出历史、行业包与客户偏好（五项偏好与建议确认）、折叠的关键词调词与拒因对账；不展示密钥、cookie 或本机私有绝对路径。

## 8. 隔离真机首测入口（总控使用）

前置：由总控在隔离环境准备独立 `BSK_HOME`、专属浏览器/scope，并人工完成登录；准备本工作区 `secrets.env`；绝不使用默认宿主目录或 8520。两包各跑一轮 BSK（每轮 1 搜索 + 1 详情）至少需要 4 次加载，请在隔离工作区将该工作区的 `DEEPSALE_BSK_MAX_TOTAL_LOADS` 明确设为不小于 4（默认 2 只够单轮）。

```powershell
# 1) 创建隔离实例目录骨架并只打印必需键名（不回显值）
.\.venv\Scripts\python.exe -B tools\first_trial.py --prepare --root <隔离绝对根目录>

# 2) 在打印出的 workspaces\default\secrets.env 填写 LLM / BSK 配置后，仅做就绪与数据路径检查
.\.venv\Scripts\python.exe -B tools\first_trial.py --root <隔离绝对根目录> --status-only

# 3) 通过真实引擎 /runs 发起 design（BSK 免费线；严格默认限额写入请求）
.\.venv\Scripts\python.exe -B tools\first_trial.py --root <隔离绝对根目录> --packs design

# 4) 至少 40 分钟后（或加 --wait-between 自动等待持久化批间冷却）再发起 travel
.\.venv\Scripts\python.exe -B tools\first_trial.py --root <隔离绝对根目录> --packs travel --wait-between

# 可选：发送前原帖验活（只用 BSK，不回退付费）
.\.venv\Scripts\python.exe -B tools\first_trial.py --root <隔离绝对根目录> --status-only --verify-lead <线索编号>

# 可选：本次授权试跑显式开启付费源（预算必须恰为 0.42；工具会创建/校验工作区试跑设置，绝不自动提高上限）
.\.venv\Scripts\python.exe -B tools\first_trial.py --root <隔离绝对根目录> --source tikhub --enable-paid --confirm-paid --budget-usd 0.42 --packs design
```

- 工具启动真实引擎仅绑定本机回环动态端口（显式拒绝 8520），结束后停止服务并保留隔离工作区与数据；输出脱敏摘要写至 `<隔离根目录>/trial-summary.json`（可用 `--summary` 指定绝对路径）。
- 参数预检先于任何服务启动、开闸、试跑设置写入与付费：包名只允许 `design`/`travel`（重复去重），多包组合同时指定单一 `--task-id` 直接拒绝；非法包名或组合返回退出码 2 且不创建 `tikhub_trial.json`、不开闸、零传输。
- 摘要包含：就绪状态（无密钥/地址/私有路径）、确认过的付费开关与预算数字、每包运行状态与计数、被限流/冷却/预算/熔断阻断原因、相对数据检查路径（`workspaces/default/deepsale.db`、`exports/`）；`root` 脱敏为 `redacted`，摘要不含绝对目录路径、任何真实帖子、评论、作者、查询令牌、凭据或原始模型响应。
- 运行超时会先对未终态批次发出停止请求并等待线程收尾，结束停服后从实际工作区账本与数据库刷新每包终态/计数、readiness 与付费源开销，确保摘要与实际终账一致；仍未终态时对应计数明确标为未知（`counts_complete=false`，计数为 `null`）而不是报 0。任何批次被阻断/失败/停止后不再追加 `--verify-lead` 验活等来源动作（独立 `--status-only --verify-lead` 仍可用）。
- 退出码：`0` 全部请求完成且请求的验活全部通过；`2` 前置/隔离/配置/显式付费确认不满足（未启动任何真实请求）；`3` 被批间冷却或来源不可用安全拒绝（可稍后重跑）；`4` 运行未完成/熔断/预算/环境失败（立即停止，不重试）；`5` 命令执行完成但验活未通过（摘要 `ok=false/verify_ok=false`）；`130` 人工中断；`1` 其他运行异常。
- 数据检查路径（在隔离根内）：`workspaces/default/deepsale.db`（SQLite 主表）、`workspaces/default/exports/`（导出）、`workspaces/default/run/`（预算、风控、BSK 限额状态）、`workspaces/default/secrets.env`（仅人工维护，禁止入库）。

## 9. 本地离线验证命令

```powershell
.\.venv\Scripts\python.exe -B .tmp\verify.py
.\.venv\Scripts\python.exe -B .tmp\verify.py tests\test_no_secrets.py tests\test_no_pack_hardcoding.py
node plugin\scripts\build.mjs
node plugin\scripts\build-client.mjs
node plugin\scripts\e2e-host.mjs --root .tmp\2b-e2e-host --json .tmp\2b-e2e-host\e2e.json
node plugin\scripts\dsh-host-proof.mjs --root .tmp\2b-real-host --dsh <dsh 启动器>
```

真实联调需另由总控安排，并填写 [真实试跑报告模板](verification/2B_TRIAL_REPORT_TEMPLATE.md)；不得把本地替身、合成回放或假模型结果冒充真实 BSK/Magpie/TikHub 结果。
