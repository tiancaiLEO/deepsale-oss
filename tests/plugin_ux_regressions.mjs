/**
 * Offline Node regression checks for sidebar UX defects D2/D3/D4/D5/D6/D7/D8/D9.
 *
 * Loads the committed browser bundle through a minimal host module loader and
 * a pure React stub (no DOM, network, or external packages).
 */

import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

const root = dirname(dirname(fileURLToPath(import.meta.url)))
const clientPath = join(root, 'plugin', 'lib', 'client.js')
const sourcePath = join(root, 'plugin', 'src', 'client', 'index.js')
const code = readFileSync(clientPath, 'utf8')
const source = readFileSync(sourcePath, 'utf8')
let checks = 0

function check(name, condition, detail) {
  assert.ok(condition, name + (detail === undefined ? '' : ': ' + String(detail)))
  checks += 1
  console.log('ok - ' + name)
}

const fetchCalls = []

function loadClient(reactImpl, options) {
  const extra = options || {}
  const registrations = []
  const sandbox = {
    window: { __ModuleLoader__: { load: (entry) => registrations.push(entry) } },
    console,
    fetch: extra.fetch || ((path, init) => {
      fetchCalls.push({ path, init, body: init && typeof init.body === 'string' ? JSON.parse(init.body) : null })
      return Promise.resolve({
        ok: true,
        status: 200,
        json: () => Promise.resolve({
          ok: true,
          run_id: 'run-ui-check',
          run: { task_id: 'task-ui-check', status: 'queued' },
        }),
      })
    }),
    setInterval: extra.setInterval || ((fn, ms) => setInterval(fn, ms)),
    clearInterval: extra.clearInterval || ((id) => clearInterval(id)),
  }
  sandbox.globalThis = sandbox
  vm.createContext(sandbox)
  vm.runInContext(code, sandbox)
  assert.equal(registrations.length, 1)
  return registrations[0].factory((name) => {
    if (name !== 'react') throw new Error('unexpected require ' + name)
    return reactImpl || reactStub()
  })
}

let hookIndex = 0
function reactStub() {
  return {
    createElement: (type, props, ...children) => ({
      type,
      props: props || {},
      children: children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false),
    }),
    useState: (initial) => {
      hookIndex += 1
      return [typeof initial === 'function' ? initial() : initial, () => {}]
    },
    useEffect: () => {
      hookIndex += 1
    },
    useCallback: (fn) => fn,
    useRef: (initial) => ({ current: initial }),
  }
}

function render(component, props) {
  hookIndex = 0
  return component(props)
}

function statefulReact() {
  const hooks = []
  let cursor = 0
  return {
    begin: () => {
      cursor = 0
    },
    react: {
      createElement: (type, props, ...children) => ({
        type,
        props: props || {},
        children: children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false),
      }),
      useState: (initial) => {
        const index = cursor++
        if (!(index in hooks)) {
          hooks[index] = typeof initial === 'function' ? initial() : initial
        }
        return [
          hooks[index],
          (value) => {
            hooks[index] = typeof value === 'function' ? value(hooks[index]) : value
          },
        ]
      },
      useEffect: () => {
        cursor += 1
      },
      useCallback: (fn) => fn,
      useRef: (initial) => {
        const index = cursor++
        if (!(index in hooks)) hooks[index] = { current: initial }
        return hooks[index]
      },
    },
  }
}

function walk(node, visit) {
  if (node === null || node === undefined || typeof node !== 'object') return
  visit(node)
  for (const child of node.children || []) walk(child, visit)
}

function findByTestId(tree, testid) {
  const seen = []
  walk(tree, (node) => {
    if (node.props && node.props['data-testid'] === testid) seen.push(node)
  })
  return seen
}

function textOf(node) {
  if (node === null || node === undefined) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  return (node.children || []).map(textOf).join('')
}

const exports = loadClient()

// Sanity: build output and required exports.
check('bundle exports required components and helpers', typeof exports.TasksView === 'function' &&
  typeof exports.QueryPlanPanel === 'function' &&
  typeof exports.PreferencesPanel === 'function' &&
  typeof exports.InsightsView === 'function' &&
  typeof exports.LeadsView === 'function' &&
  typeof exports.DashboardView === 'function' &&
  typeof exports.ReviewView === 'function' &&
  typeof exports.LeadDrawer === 'function' &&
  typeof exports.PushCard === 'function' &&
  typeof exports.nextStopNotice === 'function' &&
  typeof exports.formatAge === 'function' &&
  typeof exports.runPackKey === 'function' &&
  typeof exports.resolveSmallTrialQuote === 'function' &&
  typeof exports.smallTrialPayloadOptions === 'function' &&
  typeof exports.smallTrialSummaryText === 'function')

// D2: rejected_human card has label and tuning-navigation button.
const lead = {
  lead_id: 7,
  lead_code: 'DS-UX-2',
  state: 'rejected_human',
  platform: 'xiaohongshu',
  object_type: 'post',
  text: 'synthetic rejected lead',
  extended: {},
  claims: { claims: [], unknowns: [] },
  batches: [],
  pack_name: 'design',
  pack_version: '1.0.0',
  decision: { reason_code: 'advertising', reason_text: '同行广告' },
  source_url: 'https://example.invalid/p/1',
}
let navigated = null
const rejectedTree = exports.LeadRow({
  lead,
  busy: false,
  onGotoTuning: (entry) => {
    navigated = entry
  },
})
const tuningButton = findByTestId(rejectedTree, 'goto-tuning-DS-UX-2')
check('D2 rejected_human shows qualified histogram label and tuning button', textOf(rejectedTree).includes('人工拒因已记录（仅本工作区同包按批统计）') &&
  !textOf(rejectedTree).includes('已计入本包拒因直方图') &&
  tuningButton.length === 1 &&
  textOf(tuningButton[0]).includes('查看调词与偏好'))
tuningButton[0].props.onClick()
check('D2 tuning button passes the exact lead', navigated === lead)
check('D2 query-plan histogram progress and min tuning threshold are rendered', source.includes('query-plan-reject-histogram') &&
  source.includes('当前拒因直方图：') &&
  source.includes('min_tuning_count') &&
  source.includes('同类拒因满 ') &&
  source.includes('本工作区同包、按批隔离统计') &&
  source.includes('仍需人工确认生效') &&
  source.includes('不会自动重判或自动应用') &&
  source.includes('仅人工点击后重判超时/解析失败等技术失败项') &&
  source.includes('不会覆盖，也不会自动重判'))

// D3: awaiting_authorize push card has local withdraw button.
const pushItem = {
  lead_code: 'DS-UX-3',
  status: 'awaiting_authorize',
  content_revision: 'rev-1',
  task_id: 'task-synthetic',
  batch_id: 'batch-synthetic',
  text: 'synthetic push text',
  quote: 'synthetic push quote',
  source_url: 'https://example.invalid/p/3',
  can_cancel: true,
  can_execute: false,
  can_authorize: true,
  target: '',
  simulated: true,
  real_outbound: false,
}
const pushTree = render(exports.PushCard, {
  item: pushItem,
  targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
  busy: false,
  act: () => Promise.resolve(),
})
check('D3 awaiting_authorize exposes push-withdraw control and local notice', findByTestId(pushTree, 'push-withdraw-DS-UX-3').length === 1 &&
  textOf(pushTree).includes('取消/撤出待推送') &&
  textOf(pushTree).includes('不会发生任何外发'))
check('D3 withdraw calls lead-code cancel with human sidebar_withdraw reason', source.includes("'/deliveries/' + encodeURIComponent(item.lead_code) + '/cancel'") &&
  source.includes("reason: 'sidebar_withdraw'"))

// D4: live compact library filters (include-pending / include-rejected checkboxes), no legacy state/task selects or batch controls.
const leadsTree = render(exports.LeadsView, {
  data: { packs: [], runs: [], leads: [] },
  busy: false,
  act: () => Promise.resolve(),
  loading: false,
  nonce: 0,
  setNotice: () => {},
})
const pendingCheck = findByTestId(leadsTree, 'leads-include-pending')[0]
const rejectedCheck = findByTestId(leadsTree, 'leads-include-rejected')[0]
check('D4 leads library uses include-pending/include-rejected checkboxes and drops legacy batch/state/task controls',
  Boolean(pendingCheck) && pendingCheck.props.type === 'checkbox' && pendingCheck.props.checked === true &&
    Boolean(rejectedCheck) && rejectedCheck.props.type === 'checkbox' && rejectedCheck.props.checked === true &&
    textOf(leadsTree).includes('含待审核') &&
    textOf(leadsTree).includes('含审核拒绝') &&
    findByTestId(leadsTree, 'leads-pack-filters').length === 1 &&
    findByTestId(leadsTree, 'leads-state-filter').length === 0 &&
    findByTestId(leadsTree, 'leads-task-filter').length === 0 &&
    findByTestId(leadsTree, 'leads-select-all').length === 0 &&
    findByTestId(leadsTree, 'leads-batchbar').length === 0)

// D5: stop notice becomes terminal status and top refresh clears info.
const runStatusLabels = { stopped: '已停止', completed: '已完成', failed: '失败', interrupted: '已中断' }
const runningNotice = { kind: 'info', runId: 'run-abc123', text: '已请求停止跑批（当前状态：运行中）' }
for (const status of ['stopped', 'completed', 'failed']) {
  const updated = exports.nextStopNotice(runningNotice, [{ run_id: 'run-abc123', status }])
  check('D5 stop notice updates to terminal status ' + status,
    updated.text.includes('已请求停止跑批') &&
      updated.text.includes('当前状态：' + runStatusLabels[status]) &&
      !updated.text.includes('run-abc123') &&
      !updated.text.includes(status) &&
      updated.runStatus === status)
}
const stillRunning = exports.nextStopNotice(runningNotice, [{ run_id: 'run-abc123', status: 'running' }])
check('D5 still-running notice is left pending', stillRunning === runningNotice)
const errorNotice = { kind: 'error', runId: 'run-abc123', text: 'x' }
check('D5 error notice is not overwritten', exports.nextStopNotice(errorNotice, [{ run_id: 'run-abc123', status: 'stopped' }]) === errorNotice)
const startNotice = {
  kind: 'info',
  runId: 'run-start-1',
  noticeKind: 'started',
  runStatus: 'running',
  text: '已启动样例跑批（离线样例源，未访问任何真实平台）',
}
const settledStart = exports.nextStopNotice(startNotice, [{ run_id: 'run-start-1', status: 'stopped' }])
check('D5 started run terminal status replaces old start banner',
  settledStart.text === '跑批已结束（当前状态：已停止）' &&
    !settledStart.text.includes('run-start-1') &&
    !settledStart.text.includes('stopped') &&
    settledStart.runStatus === 'stopped' &&
    !settledStart.text.includes('已启动'))
check('D5 stop records runId and refresh button clears temporary info', source.includes('runId: run.run_id') &&
  source.includes("noticeKind: 'started'") &&
  source.includes('refreshAll') &&
  source.includes("current.kind === 'info' ? null : current") &&
  source.includes('onClick: refreshAll'))

// D6: selected pack is lifted and controlled across views.
const packs = [
  { name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' },
  { name: 'travel', version: '1.0.0', display_name: '旅行', source: 'builtin' },
]
const tasksTree = render(exports.TasksView, {
  data: { packs, runs: [], readiness: { sources: [], risk: {} } },
  busy: false,
  act: () => Promise.resolve(),
  loading: false,
  nonce: 0,
  setNotice: () => {},
  selectedPackKey: 'travel@1.0.0',
  onSelectPackKey: () => {},
})
const taskPack = findByTestId(tasksTree, 'pack-select')[0]
check('D6 TasksView read controlled selected pack', taskPack.props.value === 'travel@1.0.0')

const plansTree = render(exports.QueryPlanPanel, {
  packs,
  selectedPackKey: 'travel@1.0.0',
  onSelectPackKey: () => {},
  busy: false,
  onDone: () => {},
})
const planPack = findByTestId(plansTree, 'query-plan-pack')[0]
check('D6 QueryPlanPanel reads controlled selected pack', planPack.props.value === 'travel@1.0.0')

const prefTree = render(exports.PreferencesPanel, {
  packs,
  selectedPackKey: 'travel@1.0.0',
  onSelectPackKey: () => {},
  busy: false,
  nonce: 0,
  act: () => Promise.resolve(),
  setNotice: () => {},
})
const prefPack = findByTestId(prefTree, 'preferences-pack-select')[0]
check('D6 PreferencesPanel reads controlled selected pack', prefPack.props.value === 'travel@1.0.0')
check('D6 DeepSalePanel lifts selectedPackKey and resolves recent valid exact pack with fallback',
  source.includes("const [packSelection, setPackSelection] = React.useState({ key: '', source: '' })") &&
  source.includes('resolvePackSelection(current, nextPacks, nextRuns, nextScope)') &&
  source.includes('panelPackKey(packs, props.selectedPackKey, localPackKey)') &&
  source.includes('selected-pack-hint') &&
  source.includes('本工作区无有效历史任务包，已明确回退到首个可用行业包') &&
  source.includes('selectedPackKey,') &&
  source.includes('onSelectPackKey: setSelectedPackKey') &&
  source.includes('onGotoTuning: (lead) => {') &&
  source.includes('gotoInsights(lead)') &&
  source.includes('requestSeqRef') &&
  source.includes('visiblePlan') &&
  source.includes('packKeyOf(nextPlan.pack) !== requestKey') &&
  !source.includes('localStorage'))
check('D6 runPackKey accepts pack_name/version, pack string and pack object',
  exports.runPackKey({ pack_name: 'design', pack_version: '1.0.0' }) === 'design@1.0.0' &&
    exports.runPackKey({ pack: 'travel@1.0.0' }) === 'travel@1.0.0' &&
    exports.runPackKey({ pack: { name: 'aivideo', version: '1.0.0' } }) === 'aivideo@1.0.0' &&
    source.includes('firstRun.pack') &&
    source.includes("typeof packRef === 'string'"))
const d6Packs = [
  { name: 'design', version: '1.0.0', display_name: '设计' },
  { name: 'travel', version: '1.0.0', display_name: '旅行' },
  { name: 'travel', version: '2.0.0', display_name: '旅行新版' },
]
const d6Runs = [
  { run_id: 'r0', pack: 'deleted@9.9.9' },
  { run_id: 'r1', pack: { name: 'travel', version: '1.0.0' } },
  { run_id: 'r2', pack: { name: 'design', version: '1.0.0' } },
]
const d6Resolved = exports.resolvePackSelection({ key: '', source: '' }, d6Packs, d6Runs)
check('D6 resolver skips unavailable latest run and picks recent valid exact version',
  d6Resolved.key === 'travel@1.0.0' && d6Resolved.source === 'recent')
const d6Manual = exports.resolvePackSelection({ key: 'design@1.0.0', source: 'manual' }, d6Packs, d6Runs)
check('D6 manual selection wins while it remains valid',
  d6Manual.key === 'design@1.0.0' && d6Manual.source === 'manual')
const d6MissingVersion = exports.resolvePackSelection({ key: '', source: '' }, d6Packs, [
  { run_id: 'r-bad-version', pack: { name: 'travel', version: '3.0.0' } },
])
check('D6 exact version missing falls back explicitly to first available pack',
  d6MissingVersion.key === 'design@1.0.0' && d6MissingVersion.source === 'fallback')
const d6RemovedManual = exports.resolvePackSelection({ key: 'gone@1.0.0', source: 'manual' }, d6Packs, d6Runs)
check('D6 manual selection invalidated when pack disappears',
  d6RemovedManual.key === 'travel@1.0.0' && d6RemovedManual.source === 'recent')
const d6ScopeChanged = exports.resolvePackSelection(
  { key: 'design@1.0.0', source: 'manual', scope: 'self-hosted/default/client_a' },
  d6Packs,
  [{ run_id: 'r-new', pack: { name: 'travel', version: '2.0.0' } }],
  'self-hosted/default/client_b',
)
check('D6 client workspace switch invalidates manual selection and preview scope',
  d6ScopeChanged.key === 'travel@2.0.0' && d6ScopeChanged.source === 'recent' &&
    d6ScopeChanged.scope === 'self-hosted/default/client_b')
check('D6 panelPackKey rejects stale/foreign selection and keeps exact controlled pack',
  exports.panelPackKey(d6Packs, 'travel@2.0.0', 'design@1.0.0') === 'travel@2.0.0' &&
    exports.panelPackKey(d6Packs, 'foreign@9.9.9', 'design@1.0.0') === 'design@1.0.0' &&
    exports.packKeyOf({ name: 'travel', version: '2.0.0' }) === 'travel@2.0.0')

// D7: natural-language hint in both target inputs.
const splitHint = '提示：直接用自然语言描述目标客户与诉求；真实跑批前会自动结合当前行业包与目标城市消化生成买家检索词（可用「词」锁定精确词）。'
check('D7 TasksView target split hint visible', textOf(tasksTree).includes(splitHint))
check('D7 QueryPlanPanel target split hint visible', textOf(plansTree).includes(splitHint))
const plannedRunsTree = render(exports.TasksView, {
  data: {
    packs,
    runs: [
      {
        run_id: 'run-plan-ai',
        task_id: 'task-plan-ai',
        pack: { name: 'design', version: '1.0.0' },
        source: 'bsk',
        status: 'completed',
        stage: 'completed',
        created_at: '2026-01-01T00:00:00+08:00',
        counts: {},
        plan: {
          planner_mode: 'llm_digested',
          intent_summary: '想找本地靠谱团队',
          queries: ['求推荐 本地团队', '避坑 报价对比'],
        },
      },
      {
        run_id: 'run-plan-rule',
        task_id: 'task-plan-rule',
        pack: { name: 'design', version: '1.0.0' },
        source: 'bsk',
        status: 'completed',
        stage: 'completed',
        created_at: '2026-01-01T00:00:00+08:00',
        counts: {},
        plan: { planner_mode: 'rule_only', queries: ['规则词一', '规则词二'] },
      },
    ],
    readiness: { sources: [], risk: {} },
  },
  busy: false,
  act: () => Promise.resolve(),
  loading: false,
  nonce: 0,
  setNotice: () => {},
  selectedPackKey: 'design@1.0.0',
  onSelectPackKey: () => {},
})
const aiQueriesText = textOf(findByTestId(plannedRunsTree, 'run-queries-run-plan-ai')[0])
const ruleQueriesText = textOf(findByTestId(plannedRunsTree, 'run-queries-run-plan-rule')[0])
check(
  'planned run card shows AI digested queries and intent summary',
  aiQueriesText === 'AI 消化检索词：求推荐 本地团队 · 避坑 报价对比（诉求：想找本地靠谱团队）',
  aiQueriesText,
)
check(
  'planned run card shows rule queries without AI label',
  ruleQueriesText === '规则检索词：规则词一 · 规则词二',
  ruleQueriesText,
)

// D8: UI formatting keeps explicit timezone offsets.
check('D8 formatAge preserves timezone offset', exports.formatAge('2026-01-01T00:00:00+08:00') === '2026-01-01 00:00:00+08:00')

// D9: budget input is blank at zero budget and open is disabled with hint.
const insightsEmpty = render(exports.InsightsView, {
  data: {
    workspace: { paths: [], exports: [] },
    readiness: { sources: [{ id: 'tikhub', budget: { budget_cents: 0, budget_usd: '0.00' }, enabled: false }], risk: {} },
    status: { status: { funnel: {} } },
  },
  busy: false,
  act: () => Promise.resolve(),
  nonce: 0,
  setNotice: () => {},
})
const emptyInput = findByTestId(insightsEmpty, 'tikhub-budget-input')[0]
const emptyOpen = findByTestId(insightsEmpty, 'tikhub-open')[0]
check('D9 zero budget leaves input blank, disables open and shows hint',
  emptyInput.props.value === '' &&
    emptyInput.props.placeholder === '例如 0.42' &&
    emptyOpen.props.disabled === true &&
    textOf(insightsEmpty).includes('请先输入大于 0 的美元上限后再手动开闸'))

const insightsSet = render(exports.InsightsView, {
  data: {
    workspace: { paths: [], exports: [] },
    readiness: { sources: [{ id: 'tikhub', budget: { budget_cents: 42, budget_usd: '0.42' }, enabled: false }], risk: {} },
    status: { status: { funnel: {} } },
  },
  busy: false,
  act: () => Promise.resolve(),
  nonce: 0,
  setNotice: () => {},
})
const setInput = findByTestId(insightsSet, 'tikhub-budget-input')[0]
const setOpen = findByTestId(insightsSet, 'tikhub-open')[0]
check('D9 existing positive budget prefills budget_usd and enables open',
  setInput.props.value === '0.42' && setOpen.props.disabled === false)

// D4 dashboard funnel unresolved card and reconciliation text.
const dashboardFunnel = render(exports.DashboardView, {
  data: {
    runs: [],
    status: { status: { funnel: { total_leads: 1, unresolved: 1, feedback: {} } } },
  },
})
check('D4 dashboard shows unresolved card and reconciliation legend',
  textOf(dashboardFunnel).includes('未判定/中止') &&
    textOf(dashboardFunnel).includes('口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝；待推送为「已通过」中尚未交付的子集。'))

// R31: task records surface only fixed safe failure diagnostics, with legacy fallback.
const diagTree = render(exports.TasksView, {
  data: {
    packs,
    runs: [
      {
        run_id: 'run-diag-bsk',
        task_id: 'task-bsk',
        pack: { name: 'design', version: '1.0.0' },
        source: 'bsk',
        status: 'failed',
        stage: 'failed',
        error: 'environment_error: bsk_cli_exit [command=status exit=1]',
        counts: {},
      },
      {
        run_id: 'run-diag-tikhub',
        task_id: 'task-tikhub',
        pack: { name: 'design', version: '1.0.0' },
        source: 'tikhub',
        status: 'failed',
        stage: 'failed',
        error: 'tikhub_comments_failed: auth_failed:http_403',
        counts: {},
      },
      {
        run_id: 'run-diag-tikhub-business',
        task_id: 'task-tikhub-biz',
        pack: { name: 'design', version: '1.0.0' },
        source: 'tikhub',
        status: 'failed',
        stage: 'failed',
        error: 'tikhub_detail_failed: auth_failed:business_auth',
        counts: {},
      },
      {
        run_id: 'run-diag-legacy',
        task_id: 'task-legacy',
        pack: { name: 'design', version: '1.0.0' },
        source: 'bsk',
        status: 'failed',
        stage: 'failed',
        error: 'environment_error: bsk_cli_exit',
        counts: {},
      },
    ],
    readiness: { sources: [], risk: {} },
  },
  busy: false,
  act: () => Promise.resolve(),
  loading: false,
  nonce: 0,
  setNotice: () => {},
  selectedPackKey: 'design@1.0.0',
  onSelectPackKey: () => {},
})
const diagText = textOf(diagTree)
check('R31 sidebar task records humanize safe BSK/TikHub failures and keep technical codes',
  diagText.includes('异常：本机 BSK 命令执行失败（环境未就绪）') &&
    diagText.includes('异常：TikHub 鉴权失败；请检查 TikHub Token 与来源状态') &&
    diagText.includes('技术代码') &&
    diagText.includes('environment_error: bsk_cli_exit [command=status exit=1]') &&
    diagText.includes('tikhub_comments_failed: auth_failed:http_403') &&
    diagText.includes('tikhub_detail_failed: auth_failed:business_auth') &&
    diagText.includes('environment_error: bsk_cli_exit'))

// Small-trial single-note option: default unchanged, explicit single profile
// takes the stricter of UI intent and server-verified limits/quote.
const smallInfo = {
  max_queries: 1,
  max_notes: 2,
  max_pages: 1,
  include_comments: true,
  max_comments: 20,
  max_requests: 5,
  max_retries: 0,
  stop_on_first_error: true,
  estimated_max_cost_cents: 5,
}
const defaultQuote = exports.resolveSmallTrialQuote(smallInfo, 1, false)
const defaultOptions = exports.smallTrialPayloadOptions(defaultQuote)
check('small-trial default stays two notes/five requests',
  defaultQuote.consistent === true &&
    defaultOptions.small_trial === true &&
    defaultOptions.max_queries === 1 &&
    defaultOptions.max_notes === 2 &&
    defaultOptions.max_pages === 1 &&
    defaultOptions.include_comments === true &&
    defaultOptions.max_comments === 20 &&
    defaultOptions.max_requests === 5 &&
    defaultOptions.max_retries === 0 &&
    defaultOptions.max_cost_cents === 5 &&
    exports.smallTrialSummaryText(defaultQuote, false).includes('本批上限：1 次查询（1 页）、2 篇详情'))
const singleQuote = exports.resolveSmallTrialQuote(smallInfo, 1, true)
const singleOptions = exports.smallTrialPayloadOptions(singleQuote)
check('small-trial single-note payload is exact one search/detail, max 4 comments and 3 requests',
  singleQuote.consistent === true &&
    singleOptions.small_trial === true &&
    singleOptions.max_queries === 1 &&
    singleOptions.max_notes === 1 &&
    singleOptions.max_pages === 1 &&
    singleOptions.include_comments === true &&
    singleOptions.max_comments === 4 &&
    singleOptions.max_requests === 3 &&
    singleOptions.max_retries === 0 &&
    singleOptions.max_cost_cents === 3)
const singleSummary = exports.smallTrialSummaryText(singleQuote, true)
check('small-trial single confirmation summary matches submitted caps and quote',
  singleSummary.includes('精简单篇本批上限：1 次查询（1 页）、1 篇详情') &&
    singleSummary.includes('最多 4 条/帖') &&
    singleSummary.includes('合计最多 3 次请求、0 重试') &&
    singleSummary.includes('预计最高费用 $0.03（3 美分）') &&
    singleSummary.includes('首个技术错误即停止新增外发'))
const costTwoSingle = exports.resolveSmallTrialQuote(
  { ...smallInfo, estimated_max_cost_cents: 10 },
  2,
  true,
)
check('small-trial quote always equals effective request cap times backend unit cost',
  costTwoSingle.consistent === true &&
    costTwoSingle.caps.max_notes === 1 &&
    costTwoSingle.caps.max_comments === 4 &&
    costTwoSingle.caps.max_requests === 3 &&
    costTwoSingle.maxCostCents === 6 &&
    exports.smallTrialPayloadOptions(costTwoSingle).max_cost_cents === 6)
const tighterBackend = exports.resolveSmallTrialQuote(
  {
    ...smallInfo,
    max_notes: 1,
    max_comments: 2,
    max_requests: 2,
    estimated_max_cost_cents: 2,
  },
  1,
  true,
)
check('small-trial single option takes stricter backend-verified caps and quote',
  tighterBackend.consistent === true &&
    tighterBackend.caps.max_notes === 1 &&
    tighterBackend.caps.max_comments === 2 &&
    tighterBackend.caps.max_requests === 2 &&
    tighterBackend.maxCostCents === 2 &&
    exports.smallTrialPayloadOptions(tighterBackend).max_requests === 2 &&
    exports.smallTrialPayloadOptions(tighterBackend).max_comments === 2)
const staleQuote = exports.resolveSmallTrialQuote(
  { ...smallInfo, estimated_max_cost_cents: 4 },
  1,
  true,
)
check('small-trial stale quote never downgrades or submits',
  staleQuote.consistent === false &&
    staleQuote.caps === null &&
    staleQuote.maxCostCents === null &&
    exports.smallTrialPayloadOptions(staleQuote) === null &&
    exports.smallTrialSummaryText(staleQuote, true).includes('当前已阻止开跑'))
check('small-trial UI exposes explicit single option while preserving default choices',
  source.includes("const [smallTrial, setSmallTrial] = React.useState(true)") &&
    source.includes("const [smallTrialSingle, setSmallTrialSingle] = React.useState(false)") &&
    source.includes("'data-testid': 'small-trial-single-toggle'") &&
    source.includes('精简单篇（1 篇详情 / 最多 3 次请求 / 首屏评论最多 4 条）') &&
    source.includes('smallTrialPayloadOptions(smallTrialQuote)') &&
    source.includes('smallTrialSummaryText(smallTrialQuote, smallTrialSingle)') &&
    source.includes('(smallTrialActive && !smallTrialConsistent)'))

const stateful = statefulReact()
const statefulExports = loadClient(stateful.react)
const smallTrialTreeProps = {
  data: {
    packs,
    runs: [],
    readiness: {
      risk: {},
      sources: [
        {
          id: 'tikhub',
          available: true,
          status: 'ready',
          cost_cents: 1,
          limits: {
            batch_max_requests: 200,
            small_trial: smallInfo,
          },
          trial: { active: false },
        },
      ],
    },
  },
  busy: false,
  act: (operation, message) => {
    let promise
    try {
      promise = Promise.resolve(operation())
    } catch (error) {
      promise = Promise.reject(error)
    }
    return promise.then((doc) => {
      if (typeof message === 'function') message(doc)
      return doc
    })
  },
  loading: false,
  nonce: 0,
  setNotice: () => {},
  selectedPackKey: 'design@1.0.0',
  onSelectPackKey: () => {},
}
stateful.begin()
let smallTrialTree = statefulExports.TasksView(smallTrialTreeProps)
findByTestId(smallTrialTree, 'source-select')[0].props.onChange({ target: { value: 'tikhub' } })
stateful.begin()
smallTrialTree = statefulExports.TasksView(smallTrialTreeProps)
const defaultSummary = textOf(findByTestId(smallTrialTree, 'small-trial-summary')[0])
fetchCalls.length = 0
findByTestId(smallTrialTree, 'start-run')[0].props.onClick()
const defaultBody = fetchCalls.find((call) => call.path.endsWith('/runs')).body
check('small-trial UI default submit keeps two-note five-request payload',
  defaultSummary.includes('本批上限：1 次查询（1 页）、2 篇详情') &&
    defaultBody.options.small_trial === true &&
    defaultBody.options.max_notes === 2 &&
    defaultBody.options.max_requests === 5 &&
    defaultBody.options.max_comments === 20 &&
    defaultBody.options.max_cost_cents === 5)

findByTestId(smallTrialTree, 'small-trial-single-toggle')[0].props.onChange({ target: { checked: true } })
stateful.begin()
smallTrialTree = statefulExports.TasksView(smallTrialTreeProps)
const singleSummaryTree = textOf(findByTestId(smallTrialTree, 'small-trial-summary')[0])
fetchCalls.length = 0
findByTestId(smallTrialTree, 'start-run')[0].props.onClick()
const singleBody = fetchCalls.find((call) => call.path.endsWith('/runs')).body
check('small-trial UI explicit single submit matches confirmation summary exactly',
  singleSummaryTree.includes('精简单篇本批上限：1 次查询（1 页）、1 篇详情') &&
    singleSummaryTree.includes('最多 4 条/帖') &&
    singleSummaryTree.includes('合计最多 3 次请求、0 重试') &&
    singleSummaryTree.includes('预计最高费用 $0.03（3 美分）') &&
    singleBody.options.small_trial === true &&
    singleBody.options.max_queries === 1 &&
    singleBody.options.max_notes === 1 &&
    singleBody.options.max_pages === 1 &&
    singleBody.options.include_comments === true &&
    singleBody.options.max_comments === 4 &&
    singleBody.options.max_requests === 3 &&
    singleBody.options.max_retries === 0 &&
    singleBody.options.max_cost_cents === 3)

const unavailableProps = {
  ...smallTrialTreeProps,
  data: {
    ...smallTrialTreeProps.data,
    readiness: {
      risk: {},
      sources: [
        {
          ...smallTrialTreeProps.data.readiness.sources[0],
          available: false,
          status: 'disabled',
          reason: 'egress_closed',
        },
      ],
    },
  },
}
stateful.begin()
let blockedTree = statefulExports.TasksView(unavailableProps)
fetchCalls.length = 0
const blockedStart = findByTestId(blockedTree, 'start-run')[0]
blockedStart.props.onClick()
check('small-trial UI unavailable source keeps single option from downgrading or opening gate',
  blockedStart.props.disabled === true &&
    fetchCalls.length === 0)

const staleProps = {
  ...smallTrialTreeProps,
  data: {
    ...smallTrialTreeProps.data,
    readiness: {
      risk: {},
      sources: [
        {
          ...smallTrialTreeProps.data.readiness.sources[0],
          limits: {
            ...smallTrialTreeProps.data.readiness.sources[0].limits,
            small_trial: { ...smallInfo, estimated_max_cost_cents: 4 },
          },
        },
      ],
    },
  },
}
stateful.begin()
blockedTree = statefulExports.TasksView(staleProps)
fetchCalls.length = 0
const staleStart = findByTestId(blockedTree, 'start-run')[0]
staleStart.props.onClick()
check('small-trial UI stale quote blocks start without fallback downgrade',
  staleStart.props.disabled === true &&
    fetchCalls.length === 0 &&
    textOf(findByTestId(blockedTree, 'small-trial-summary')[0]).includes('当前已阻止开跑'))

// Cross-client isolation: late responses and form state from the previous
// workspace/client must never write into or submit for the active client.
function endpointOf(path) {
  const clean = String(path || '').split('?')[0]
  const prefix = '/deepsale/api/v1'
  return clean.startsWith(prefix) ? clean.slice(prefix.length) : clean
}

function makeIdentity(scope) {
  const client = scope === 'beta' ? 'client_beta' : 'client_alpha'
  const workspace = 'agency/' + client
  return { ok: true, instance_id: 'inst-' + client, workspace, client, mode: 'agency' }
}

function buildScopeEndpoints(scope, runs) {
  const identity = makeIdentity(scope)
  const storage = { mode: 'agency', workspace: identity.workspace, client: identity.client }
  return {
    '/status': Object.assign({}, identity, { status: { funnel: { feedback: {} } } }),
    '/packs': Object.assign({}, identity, {
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
    }),
    '/runs': Object.assign({}, identity, { runs: runs || [] }),
    '/rejudge/queue': Object.assign({}, identity, { queue: [], count: 0 }),
    '/deliveries': Object.assign({}, identity, {
      items: [],
      targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    }),
    '/leads': Object.assign({}, identity, { leads: [] }),
    '/workspace': Object.assign({}, identity, { storage, paths: [], exports: [] }),
    '/readiness': Object.assign({}, identity, {
      sources: [],
      risk: {},
      judge: { available: false, real_model_ready: false },
      sinks: [],
      real_integrations_ready: false,
    }),
  }
}

function responseOf(document) {
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve(document),
  })
}

function deferredResponse() {
  let resolve
  const promise = new Promise((done) => {
    resolve = done
  })
  return {
    promise,
    resolve: (document) => resolve({
      ok: true,
      status: 200,
      json: () => Promise.resolve(document),
    }),
  }
}

function createFakeTimers() {
  const entries = new Map()
  let nextId = 1
  return {
    entries,
    setInterval: (fn, ms) => {
      const id = nextId
      nextId += 1
      entries.set(id, { fn, ms })
      return id
    },
    clearInterval: (id) => {
      entries.delete(id)
    },
    tickAll: () => {
      for (const entry of Array.from(entries.values())) entry.fn()
    },
  }
}

function createHookHarness() {
  const instances = new Map()
  let activeInstance = null
  let dirty = false
  let scheduledEffects = []
  function depsChanged(previous, next) {
    if (!previous || !next) return true
    if (previous.length !== next.length) return true
    for (let index = 0; index < previous.length; index += 1) {
      if (!Object.is(previous[index], next[index])) return true
    }
    return false
  }
  function instanceFor(path) {
    if (!instances.has(path)) instances.set(path, { path, hooks: [], cursor: 0 })
    return instances.get(path)
  }
  function renderNode(node, parentPath, usedPaths, mountedPaths) {
    if (node === null || node === undefined || typeof node !== 'object') return node
    if (Array.isArray(node)) {
      return node.map((child) => renderNode(child, parentPath, usedPaths, mountedPaths))
    }
    if (typeof node.type === 'function') {
      const name = node.type.name || 'Component'
      const key = node.props && node.props.key !== undefined && node.props.key !== null ? ':' + String(node.props.key) : ''
      const base = (parentPath ? parentPath + '/' : '') + name + key
      let path = base
      let suffix = 1
      while (usedPaths.has(path)) {
        path = base + '#' + suffix
        suffix += 1
      }
      usedPaths.add(path)
      mountedPaths.add(path)
      const instance = instanceFor(path)
      const previousInstance = activeInstance
      activeInstance = instance
      instance.cursor = 0
      const output = node.type(node.props || {})
      activeInstance = previousInstance
      return renderNode(output, path, usedPaths, mountedPaths)
    }
    if (Array.isArray(node.children)) {
      node.children = node.children
        .map((child) => renderNode(child, parentPath, usedPaths, mountedPaths))
        .filter((child) => child !== null && child !== undefined && child !== false)
    }
    return node
  }
  const harness = {
    component: null,
    props: null,
    tree: null,
    mount(component, props) {
      this.component = component
      this.props = props
      return this.rerender()
    },
    rerender() {
      let guard = 0
      do {
        dirty = false
        scheduledEffects = []
        const usedPaths = new Set()
        const mountedPaths = new Set()
        this.tree = renderNode(
          { type: this.component, props: this.props || {}, children: [] },
          '',
          usedPaths,
          mountedPaths,
        )
        for (const [path, instance] of Array.from(instances.entries())) {
          if (mountedPaths.has(path)) continue
          for (const slot of instance.hooks) {
            if (slot && typeof slot.cleanup === 'function') {
              try {
                slot.cleanup()
              } catch (error) {
                // ignore cleanup errors in the deterministic stub
              }
            }
          }
          instances.delete(path)
        }
        const effects = scheduledEffects
        scheduledEffects = []
        for (const entry of effects) {
          const slot = entry.slot
          if (typeof slot.cleanup === 'function') {
            try {
              slot.cleanup()
            } catch (error) {
              // ignore cleanup errors in the deterministic stub
            }
          }
          const value = slot.fn()
          slot.cleanup = typeof value === 'function' ? value : null
        }
        guard += 1
      } while (dirty && guard < 80)
      return this.tree
    },
    async settle(rounds) {
      const count = rounds || 6
      for (let index = 0; index < count; index += 1) {
        await new Promise((resolve) => setImmediate(resolve))
      }
      return this.rerender()
    },
  }
  harness.react = {
    createElement: (type, props, ...children) => ({
      type,
      props: props || {},
      children: children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false),
    }),
    useState: (initial) => {
      const instance = activeInstance
      const index = instance.cursor
      instance.cursor += 1
      if (!(index in instance.hooks)) {
        instance.hooks[index] = { kind: 'state', value: typeof initial === 'function' ? initial() : initial }
      }
      const slot = instance.hooks[index]
      return [
        slot.value,
        (next) => {
          const value = typeof next === 'function' ? next(slot.value) : next
          if (!Object.is(slot.value, value)) {
            slot.value = value
            dirty = true
          }
        },
      ]
    },
    useRef: (initial) => {
      const instance = activeInstance
      const index = instance.cursor
      instance.cursor += 1
      if (!(index in instance.hooks)) instance.hooks[index] = { kind: 'ref', ref: { current: initial } }
      return instance.hooks[index].ref
    },
    useEffect: (fn, deps) => {
      const instance = activeInstance
      const index = instance.cursor
      instance.cursor += 1
      const nextDeps = Array.isArray(deps) ? deps.slice() : null
      const existing = instance.hooks[index]
      if (!existing) {
        const slot = { kind: 'effect', fn, deps: nextDeps, cleanup: null }
        instance.hooks[index] = slot
        scheduledEffects.push({ slot })
        return
      }
      if (depsChanged(existing.deps, nextDeps)) {
        existing.fn = fn
        existing.deps = nextDeps
        scheduledEffects.push({ slot: existing })
      }
    },
    useCallback: (fn, deps) => {
      const instance = activeInstance
      const index = instance.cursor
      instance.cursor += 1
      const nextDeps = Array.isArray(deps) ? deps.slice() : null
      const existing = instance.hooks[index]
      if (!existing) {
        instance.hooks[index] = { kind: 'callback', fn, deps: nextDeps }
        return fn
      }
      if (depsChanged(existing.deps, nextDeps)) {
        existing.fn = fn
        existing.deps = nextDeps
      }
      return existing.fn
    },
  }
  return harness
}

function makeRouter(alphaEndpoints, betaEndpoints) {
  let scope = 'alpha'
  let override = null
  const calls = []
  return {
    calls,
    setScope(value) {
      scope = value
    },
    setOverride(fn) {
      override = fn
    },
    fetch: (path, init) => {
      const body =
        init && typeof init.body === 'string'
          ? (() => {
              try {
                return JSON.parse(init.body)
              } catch (error) {
                return init.body
              }
            })()
          : null
      calls.push({ path, init, method: (init && init.method) || 'GET', body })
      if (override) {
        const result = override(path, init)
        if (result) return result
      }
      const endpoint = endpointOf(path)
      if (endpoint === '/runs' && init && init.method === 'POST') {
        return responseOf(Object.assign({}, makeIdentity(scope), {
          run_id: 'run-new',
          run: { task_id: 'task-new', status: 'queued' },
        }))
      }
      const table = scope === 'beta' ? betaEndpoints : alphaEndpoints
      if (table[endpoint]) return responseOf(table[endpoint])
      return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
    },
  }
}

// (1) Late client-A run poll and out-of-order full refresh must not overwrite
// client-B header, task list or stop button.
const alphaRun = {
  run_id: 'run-alpha',
  task_id: 'task-alpha',
  pack: { name: 'design', version: '1.0.0' },
  source: 'sample',
  status: 'running',
  stage: 'fetching',
  marker: 'marker-alpha',
  created_at: '2026-01-01T00:00:00+08:00',
  counts: {},
}
const betaRun = {
  run_id: 'run-beta',
  task_id: 'task-beta',
  pack: { name: 'design', version: '1.0.0' },
  source: 'sample',
  status: 'running',
  stage: 'fetching',
  marker: 'marker-beta',
  created_at: '2026-01-01T00:00:00+08:00',
  counts: {},
}
const alphaOne = buildScopeEndpoints('alpha', [alphaRun])
const betaOne = buildScopeEndpoints('beta', [betaRun])
const routerOne = makeRouter(alphaOne, betaOne)
const timersOne = createFakeTimers()
const harnessOne = createHookHarness()
const exportsOne = loadClient(harnessOne.react, {
  fetch: routerOne.fetch,
  setInterval: timersOne.setInterval,
  clearInterval: timersOne.clearInterval,
})
harnessOne.mount(exportsOne.DeepSalePanel, {})
await harnessOne.settle()
check('cross-client setup shows client-A header, run and stop button',
  textOf(harnessOne.tree).includes('agency/client_alpha') &&
    findByTestId(harnessOne.tree, 'run-run-alpha').length === 1 &&
    findByTestId(harnessOne.tree, 'stop-run').length === 1)

let stalePollA = null
routerOne.setOverride((path) => {
  if (endpointOf(path) === '/runs') {
    stalePollA = deferredResponse()
    return stalePollA.promise
  }
  return null
})
timersOne.tickAll()
routerOne.setOverride(null)
check('cross-client setup started a client-A poll request', stalePollA !== null)

const staleRefreshA = []
routerOne.setOverride(() => {
  const pending = deferredResponse()
  staleRefreshA.push(pending)
  return pending.promise
})
findByTestId(harnessOne.tree, 'refresh-all')[0].props.onClick()
routerOne.setOverride(null)
harnessOne.rerender()
check('cross-client setup started an in-flight client-A full refresh', staleRefreshA.length === 9)

routerOne.setScope('beta')
findByTestId(harnessOne.tree, 'tab-tasks')[0].props.onClick()
await harnessOne.settle()
check('client-B switch renders client-B header, run list and stop button',
  textOf(harnessOne.tree).includes('agency/client_beta') &&
    !textOf(harnessOne.tree).includes('client_alpha') &&
    findByTestId(harnessOne.tree, 'run-run-beta').length === 1 &&
    findByTestId(harnessOne.tree, 'run-run-alpha').length === 0)

stalePollA.resolve(alphaOne['/runs'])
await harnessOne.settle()
check('late client-A run poll is discarded and keeps client-B task list and stop control',
  textOf(harnessOne.tree).includes('agency/client_beta') &&
    !textOf(harnessOne.tree).includes('client_alpha') &&
    findByTestId(harnessOne.tree, 'run-run-beta').length === 1 &&
    findByTestId(harnessOne.tree, 'run-run-alpha').length === 0 &&
    findByTestId(harnessOne.tree, 'stop-run').length === 1 &&
    textOf(findByTestId(harnessOne.tree, 'stop-run')[0]).includes('立即停止'))

const refreshOrder = ['/status', '/packs', '/runs', '/rejudge/queue', '/deliveries', '/leads', '/leads', '/workspace', '/readiness']
staleRefreshA.forEach((pending, index) => pending.resolve(alphaOne[refreshOrder[index]]))
await harnessOne.settle()
check('out-of-order late client-A full refresh cannot overwrite client-B page',
  textOf(harnessOne.tree).includes('agency/client_beta') &&
    !textOf(harnessOne.tree).includes('client_alpha') &&
    findByTestId(harnessOne.tree, 'run-run-beta').length === 1 &&
    findByTestId(harnessOne.tree, 'run-run-alpha').length === 0 &&
    findByTestId(harnessOne.tree, 'stop-run').length === 1)

// (2) A client-A query preview for the same pack/version returning after the
// switch to client B must be rejected and not rendered on the client-B page.
const alphaTwo = buildScopeEndpoints('alpha', [])
const betaTwo = buildScopeEndpoints('beta', [])
const routerTwo = makeRouter(alphaTwo, betaTwo)
const timersTwo = createFakeTimers()
const harnessTwo = createHookHarness()
const exportsTwo = loadClient(harnessTwo.react, {
  fetch: routerTwo.fetch,
  setInterval: timersTwo.setInterval,
  clearInterval: timersTwo.clearInterval,
})
harnessTwo.mount(exportsTwo.DeepSalePanel, {})
await harnessTwo.settle()
findByTestId(harnessTwo.tree, 'tab-insights')[0].props.onClick()
await harnessTwo.settle()
findByTestId(harnessTwo.tree, 'query-plan-goal')[0].props.onChange({ target: { value: 'alpha-preview-goal' } })
findByTestId(harnessTwo.tree, 'query-plan-city')[0].props.onChange({ target: { value: 'alpha-preview-city' } })
harnessTwo.rerender()

let stalePreviewA = null
routerTwo.setOverride((path) => {
  if (endpointOf(path) === '/query-plan') {
    stalePreviewA = deferredResponse()
    return stalePreviewA.promise
  }
  return null
})
findByTestId(harnessTwo.tree, 'query-plan-preview')[0].props.onClick()
routerTwo.setOverride(null)
harnessTwo.rerender()
check('same-pack client-A preview request is in flight before client switch',
  stalePreviewA !== null &&
    routerTwo.calls.some((call) => endpointOf(call.path) === '/query-plan' && call.path.includes('alpha-preview-goal')))

routerTwo.setScope('beta')
findByTestId(harnessTwo.tree, 'refresh-all')[0].props.onClick()
await harnessTwo.settle()
check('client switch clears client-A query preview form and result',
  textOf(harnessTwo.tree).includes('agency/client_beta') &&
    findByTestId(harnessTwo.tree, 'query-plan-goal')[0].props.value === '' &&
    findByTestId(harnessTwo.tree, 'query-plan-city')[0].props.value === '' &&
    findByTestId(harnessTwo.tree, 'query-plan-result').length === 0)

stalePreviewA.resolve(Object.assign({}, makeIdentity('alpha'), {
  plan: {
    pack: { name: 'design', version: '1.0.0' },
    goal: 'alpha-preview-goal',
    city: 'alpha-preview-city',
    base_queries: ['ALPHA-PREVIEW-ONLY'],
    queries: ['ALPHA-PREVIEW-ONLY'],
    tuning: [],
    reject_histogram: {},
    min_tuning_count: 2,
    early_stop: {},
    word_audit: {},
  },
}))
await harnessTwo.settle()
check('late same-pack client-A query preview is rejected from client-B page',
  textOf(harnessTwo.tree).includes('agency/client_beta') &&
    !textOf(harnessTwo.tree).includes('ALPHA-PREVIEW-ONLY') &&
    findByTestId(harnessTwo.tree, 'query-plan-result').length === 0 &&
    findByTestId(harnessTwo.tree, 'notice').length === 0)

// (3) Client-A form values are cleared on the switch to client B, never sent
// in client-B POST/GET requests, and submit is locked while switching.
const alphaThree = buildScopeEndpoints('alpha', [])
const betaThree = buildScopeEndpoints('beta', [])
const routerThree = makeRouter(alphaThree, betaThree)
const timersThree = createFakeTimers()
const harnessThree = createHookHarness()
const exportsThree = loadClient(harnessThree.react, {
  fetch: routerThree.fetch,
  setInterval: timersThree.setInterval,
  clearInterval: timersThree.clearInterval,
})
harnessThree.mount(exportsThree.DeepSalePanel, {})
await harnessThree.settle()
findByTestId(harnessThree.tree, 'goal-input')[0].props.onChange({ target: { value: 'alpha-task-goal' } })
findByTestId(harnessThree.tree, 'city-input')[0].props.onChange({ target: { value: 'alpha-task-city' } })
findByTestId(harnessThree.tree, 'task-id-input')[0].props.onChange({ target: { value: 'task-alpha-input' } })
findByTestId(harnessThree.tree, 'marker-input')[0].props.onChange({ target: { value: 'marker-alpha-input' } })
harnessThree.rerender()
check('client-A task form inputs are populated before the switch',
  findByTestId(harnessThree.tree, 'goal-input')[0].props.value === 'alpha-task-goal' &&
    findByTestId(harnessThree.tree, 'city-input')[0].props.value === 'alpha-task-city' &&
    findByTestId(harnessThree.tree, 'task-id-input')[0].props.value === 'task-alpha-input' &&
    findByTestId(harnessThree.tree, 'marker-input')[0].props.value === 'marker-alpha-input')

const deferredSwitchThree = []
routerThree.setOverride(() => {
  const pending = deferredResponse()
  deferredSwitchThree.push(pending)
  return pending.promise
})
findByTestId(harnessThree.tree, 'refresh-all')[0].props.onClick()
routerThree.setOverride(null)
harnessThree.rerender()
const callsBeforeBlockedSubmit = routerThree.calls.length
const pendingStartButton = findByTestId(harnessThree.tree, 'start-run')[0]
check('switch-in-progress disables run submit',
  pendingStartButton.props.disabled === true)
pendingStartButton.props.onClick()
check('switch-in-progress blocks run submit from firing any request',
  routerThree.calls.length === callsBeforeBlockedSubmit &&
    !routerThree.calls.some((call) => endpointOf(call.path) === '/runs' && call.method === 'POST'))

routerThree.setScope('beta')
deferredSwitchThree.forEach((pending, index) => pending.resolve(betaThree[refreshOrder[index]]))
await harnessThree.settle()
check('client switch clears task form fields for client B',
  textOf(harnessThree.tree).includes('agency/client_beta') &&
    findByTestId(harnessThree.tree, 'goal-input')[0].props.value === '' &&
    findByTestId(harnessThree.tree, 'city-input')[0].props.value === '' &&
    findByTestId(harnessThree.tree, 'task-id-input')[0].props.value === '' &&
    findByTestId(harnessThree.tree, 'marker-input')[0].props.value === '')

findByTestId(harnessThree.tree, 'start-run')[0].props.onClick()
await harnessThree.settle()
const betaStart = routerThree.calls.filter(
  (call) => endpointOf(call.path) === '/runs' && call.method === 'POST',
).pop()
check('client-B run POST contains none of client-A goal/city/taskId/marker',
  Boolean(betaStart) &&
    betaStart.body.goal === undefined &&
    betaStart.body.city === undefined &&
    betaStart.body.task_id === undefined &&
    betaStart.body.marker === undefined &&
    !JSON.stringify(betaStart.body).includes('alpha-task-goal') &&
    !JSON.stringify(betaStart.body).includes('alpha-task-city') &&
    !JSON.stringify(betaStart.body).includes('task-alpha-input') &&
    !JSON.stringify(betaStart.body).includes('marker-alpha-input'))

// (3b) Query-plan form in the insights view: clear on switch, lock preview
// while switching, and never leak client-A preview inputs into client-B GET.
const alphaFour = buildScopeEndpoints('alpha', [])
const betaFour = buildScopeEndpoints('beta', [])
const routerFour = makeRouter(alphaFour, betaFour)
const timersFour = createFakeTimers()
const harnessFour = createHookHarness()
const exportsFour = loadClient(harnessFour.react, {
  fetch: routerFour.fetch,
  setInterval: timersFour.setInterval,
  clearInterval: timersFour.clearInterval,
})
harnessFour.mount(exportsFour.DeepSalePanel, {})
await harnessFour.settle()
findByTestId(harnessFour.tree, 'tab-insights')[0].props.onClick()
await harnessFour.settle()
findByTestId(harnessFour.tree, 'query-plan-goal')[0].props.onChange({ target: { value: 'alpha-plan-goal' } })
findByTestId(harnessFour.tree, 'query-plan-city')[0].props.onChange({ target: { value: 'alpha-plan-city' } })
harnessFour.rerender()

const deferredSwitchFour = []
routerFour.setOverride(() => {
  const pending = deferredResponse()
  deferredSwitchFour.push(pending)
  return pending.promise
})
findByTestId(harnessFour.tree, 'refresh-all')[0].props.onClick()
routerFour.setOverride(null)
harnessFour.rerender()
const callsBeforeBlockedPreview = routerFour.calls.length
const pendingPreviewButton = findByTestId(harnessFour.tree, 'query-plan-preview')[0]
check('switch-in-progress disables query preview submit',
  pendingPreviewButton.props.disabled === true)
pendingPreviewButton.props.onClick()
check('switch-in-progress blocks query preview from firing any request',
  routerFour.calls.length === callsBeforeBlockedPreview &&
    !routerFour.calls.some((call) => endpointOf(call.path) === '/query-plan'))

routerFour.setScope('beta')
deferredSwitchFour.forEach((pending, index) => pending.resolve(betaFour[refreshOrder[index]]))
await harnessFour.settle()
check('client switch clears query-plan goal/city form inputs',
  textOf(harnessFour.tree).includes('agency/client_beta') &&
    findByTestId(harnessFour.tree, 'query-plan-goal')[0].props.value === '' &&
    findByTestId(harnessFour.tree, 'query-plan-city')[0].props.value === '')

let betaPlanDoc = null
routerFour.setOverride((path) => {
  if (endpointOf(path) === '/query-plan') {
    betaPlanDoc = Object.assign({}, makeIdentity('beta'), {
      plan: {
        pack: { name: 'design', version: '1.0.0' },
        goal: null,
        city: null,
        base_queries: ['BETA-PREVIEW-ONLY'],
        queries: ['BETA-PREVIEW-ONLY'],
        tuning: [],
        reject_histogram: {},
        min_tuning_count: 2,
        early_stop: {},
        word_audit: {},
      },
    })
    return responseOf(betaPlanDoc)
  }
  return null
})
findByTestId(harnessFour.tree, 'query-plan-preview')[0].props.onClick()
await harnessFour.settle()
routerFour.setOverride(null)
const betaPreviewCall = routerFour.calls.filter((call) => endpointOf(call.path) === '/query-plan').pop()
check('client-B preview GET contains none of client-A preview goal/city',
  Boolean(betaPreviewCall) &&
    !betaPreviewCall.path.includes('alpha-plan-goal') &&
    !betaPreviewCall.path.includes('alpha-plan-city') &&
    textOf(harnessFour.tree).includes('BETA-PREVIEW-ONLY'))

// (4) Editing goal or city while a preview is in flight invalidates the late
// response so it cannot be paired with the new input.
const harnessFive = createHookHarness()
const timersFive = createFakeTimers()
const planCallsFive = []
let deferredPlanFive = null
let planModeFive = 'defer'
const exportsFive = loadClient(harnessFive.react, {
  fetch: (path, init) => {
    planCallsFive.push({ path, init })
    if (endpointOf(path) === '/query-plan') {
      if (planModeFive === 'defer') {
        deferredPlanFive = deferredResponse()
        return deferredPlanFive.promise
      }
      const match = String(path).match(/[?&]goal=([^&]*)/)
      const cityMatch = String(path).match(/[?&]city=([^&]*)/)
      const goalText = match ? decodeURIComponent(match[1]) : ''
      const cityText = cityMatch ? decodeURIComponent(cityMatch[1]) : ''
      return responseOf(Object.assign({}, makeIdentity('alpha'), {
        plan: {
          pack: { name: 'design', version: '1.0.0' },
          goal: goalText,
          city: cityText,
          base_queries: ['NEW-INPUT-PLAN'],
          queries: ['NEW-INPUT-PLAN'],
          tuning: [],
          reject_histogram: {},
          min_tuning_count: 2,
          early_stop: {},
          word_audit: {},
        },
      }))
    }
    return responseOf({ ok: false, error: 'unexpected_path' })
  },
  setInterval: timersFive.setInterval,
  clearInterval: timersFive.clearInterval,
})
const doneMessagesFive = []
const planPropsFive = {
  packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
  selectedPackKey: 'design@1.0.0',
  onSelectPackKey: () => {},
  scopeKey: 'agency/client_alpha::client_alpha',
  busy: false,
  switchingClient: false,
  onDone: (text) => doneMessagesFive.push(text),
}
harnessFive.mount(exportsFive.QueryPlanPanel, planPropsFive)
findByTestId(harnessFive.tree, 'query-plan-goal')[0].props.onChange({ target: { value: 'old-goal' } })
findByTestId(harnessFive.tree, 'query-plan-city')[0].props.onChange({ target: { value: 'old-city' } })
harnessFive.rerender()
findByTestId(harnessFive.tree, 'query-plan-preview')[0].props.onClick()
check('preview with old goal/city is in flight', deferredPlanFive !== null)

findByTestId(harnessFive.tree, 'query-plan-goal')[0].props.onChange({ target: { value: 'new-goal' } })
harnessFive.rerender()
deferredPlanFive.resolve(Object.assign({}, makeIdentity('alpha'), {
  plan: {
    pack: { name: 'design', version: '1.0.0' },
    goal: 'old-goal',
    city: 'old-city',
    base_queries: ['STALE-GOAL-PLAN'],
    queries: ['STALE-GOAL-PLAN'],
    tuning: [],
    reject_histogram: {},
    min_tuning_count: 2,
    early_stop: {},
    word_audit: {},
  },
}))
await harnessFive.settle()
check('late preview after goal edit is discarded',
  findByTestId(harnessFive.tree, 'query-plan-goal')[0].props.value === 'new-goal' &&
    findByTestId(harnessFive.tree, 'query-plan-result').length === 0 &&
    !textOf(harnessFive.tree).includes('STALE-GOAL-PLAN') &&
    doneMessagesFive.length === 0)

deferredPlanFive = null
planModeFive = 'defer'
findByTestId(harnessFive.tree, 'query-plan-preview')[0].props.onClick()
check('preview with old city is in flight', deferredPlanFive !== null)
findByTestId(harnessFive.tree, 'query-plan-city')[0].props.onChange({ target: { value: 'new-city' } })
harnessFive.rerender()
deferredPlanFive.resolve(Object.assign({}, makeIdentity('alpha'), {
  plan: {
    pack: { name: 'design', version: '1.0.0' },
    goal: 'new-goal',
    city: 'old-city',
    base_queries: ['STALE-CITY-PLAN'],
    queries: ['STALE-CITY-PLAN'],
    tuning: [],
    reject_histogram: {},
    min_tuning_count: 2,
    early_stop: {},
    word_audit: {},
  },
}))
await harnessFive.settle()
check('late preview after city edit is discarded',
  findByTestId(harnessFive.tree, 'query-plan-city')[0].props.value === 'new-city' &&
    findByTestId(harnessFive.tree, 'query-plan-result').length === 0 &&
    !textOf(harnessFive.tree).includes('STALE-CITY-PLAN') &&
    doneMessagesFive.length === 0)

planModeFive = 'immediate'
findByTestId(harnessFive.tree, 'query-plan-preview')[0].props.onClick()
await harnessFive.settle()
check('preview with edited goal/city succeeds after stale responses are dropped',
  textOf(harnessFive.tree).includes('NEW-INPUT-PLAN') &&
    doneMessagesFive.length === 1 &&
    planCallsFive[planCallsFive.length - 1].path.includes('goal=new-goal') &&
    planCallsFive[planCallsFive.length - 1].path.includes('city=new-city'))

// Round 4 D2-01/O-02/O-03: keeps task detail actions wrapping inside the card,
// copy-path in the design-system button style, and query-plan long pack select full-row.
check('R4 D2-01 task detail actions wrap and card/columns can shrink',
  source.includes('#deepsale-oss-root .jd-acts { flex: 0 1 auto; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; min-width: 0; max-width: 100%; margin-left: auto; }') &&
    !source.includes('.jd-acts { flex: 0 0 auto') &&
    source.includes('#deepsale-oss-root .jd-h { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; min-width: 0; }') &&
    source.includes('#deepsale-oss-root .ds-task-detail { gap: 12px; min-width: 0; }') &&
    source.includes('#deepsale-oss-root .ds-task-split > * { min-width: 0; }') &&
    source.includes('@container dsroot (max-width: 1000px)') &&
    source.includes('@media (max-width: 1000px)') &&
    source.includes('#deepsale-oss-root .jd-acts { flex: 1 1 100%; }'))
check('R4 O-02 copy-path uses design-system button class',
  source.includes("className: props.className || 'btn mini',") &&
    source.includes("'data-testid': props.testId || 'copy-path',"))
check('R4 O-03 query-plan-pack takes a full row with enough width',
  source.includes('#deepsale-oss-root .ds-card[data-testid="query-plan-panel"] .ds-row > select.ds-long-select {') &&
    source.includes('min-width: min(320px, 100%);'))

// Round 5 D5-01/D5-02: view switches reset .ds-main scrollTop (same-view updates untouched);
// archive auto-reject note counts only pack-filtered rows.
check('R5 D5-01 view switches reset ds-main scrollTop without resetting same-view updates',
  source.includes('const mainRef = React.useRef ? React.useRef(null) : { current: null }') &&
    source.includes("{ ref: mainRef, className: 'ds-main', 'data-testid': 'ds-main' },") &&
    source.includes('const resetMainScroll = () => {') &&
    source.includes('if (node) node.scrollTop = 0') &&
    source.includes('const goView = (next) => {') &&
    source.includes('resetMainScroll()\n    setView(next)') &&
    code.includes("{ ref: mainRef, className: 'ds-main', 'data-testid': 'ds-main' },") &&
    code.includes('if (node) node.scrollTop = 0') &&
    code.includes('resetMainScroll()\n    setView(next)'))
check('R5 D5-02 archive machine note counts pack-filtered auto rejects',
  source.includes("packFilter !== 'all'\n      ? archivePackFiltered.filter((lead) => lead && lead.state === 'rejected_auto').length") &&
    !source.includes("packFilter !== 'all'\n      ? archiveBaseRows.filter((lead) => lead && lead.state === 'rejected_auto').length") &&
    code.includes("packFilter !== 'all'\n      ? archivePackFiltered.filter((lead) => lead && lead.state === 'rejected_auto').length"))

// Phase 2C-3: dynamic platform display, real push intelligence card, delivered
// multi-stage sync, Feishu 3-step wizard, WeCom gate, schedules and feedback weights.
check('2C-3 platform display is data-driven and never hardcodes the original-link label',
  typeof exports.platformDisplayLabel === 'function' &&
    exports.platformDisplayLabel('boss') === 'BOSS直聘' &&
    exports.platformDisplayLabel('boss_zhipin') === 'BOSS直聘' &&
    exports.platformDisplayLabel('custom_forum') === 'custom_forum' &&
    exports.platformDisplayLabel('') === '未知平台' &&
    exports.platformDisplayLabel('x', '显式平台') === '显式平台' &&
    !source.includes('打开小红书原文') &&
    !code.includes('打开小红书原文') &&
    source.includes("'data-testid': 'lead-drawer-platform-'") &&
    source.includes("'data-testid': 'lead-platform-'") &&
    source.includes("'data-testid': 'push-card-platform-'") &&
    source.includes("'data-testid': 'delivered-platform-'"))
check('2C-3 push intelligence preview, regenerate, target/verify confirm and delivered multi-stage sync are present',
  source.includes("'data-testid': 'push-copy-preview-'") &&
    source.includes("'data-testid': 'push-regenerate-'") &&
    source.includes("'data-testid': 'push-verify-unverified-'") &&
    source.includes('push-verify-confirm-') &&
    source.includes("'data-testid': 'delivered-records-panel'") &&
    source.includes("'data-testid': 'delivered-feedback-'") &&
    source.includes('本地状态已更新；飞书卡片超过主动更新时效已自动降级留痕') &&
    source.includes('仍确认推送（跳过本次验活）') &&
    source.includes('原帖已失效或不可访问，已阻断发送（不会发卡）'))
check('2C-3 settings exposes Feishu 3-step zero-domain wizard, permissions and WeCom dual-tier gates',
  source.includes("'data-testid': 'feishu-wizard'") &&
    source.includes("'data-testid': 'feishu-save-credentials'") &&
    source.includes("'data-testid': 'feishu-ws-start'") &&
    source.includes("'data-testid': 'feishu-refresh-bind'") &&
    source.includes("'data-testid': 'feishu-load-chats'") &&
    source.includes("'data-testid': 'feishu-allowed-operators'") &&
    source.includes("'data-testid': 'feishu-test-card'") &&
    source.includes('im:message:p2p_msg:readonly') &&
    source.includes('im.message.receive_v1') &&
    source.includes('需在企微后台配置企业可信 IP（否则易触发 60020）') &&
    source.includes('按钮自动回传需公网 HTTPS 回调域名（归后续版本，当前可在侧栏登记回执）') &&
    source.includes('在飞书中给机器人发一句「你好」即可自动绑定单聊，无需手抄 ID'))
check('2C-3 schedule panel and feedback-weighting display are wired with honest copy',
  source.includes("'data-testid': 'schedule-panel'") &&
    source.includes("'data-testid': 'schedule-load'") &&
    source.includes("'data-testid': 'schedule-create'") &&
    source.includes("'data-testid': 'schedule-risk-paused-'") &&
    source.includes('仅工作区进程内调度，不写 Windows 计划任务；定时严禁自动推卡') &&
    source.includes("'data-testid': 'query-plan-feedback-weighting'") &&
    source.includes('仅影响本工作区搜索词排序，绝不改写行业包源文件') &&
    source.includes("'data-testid': 'query-plan-preferred'") &&
    source.includes("'data-testid': 'query-plan-suppressed'") &&
    code.includes("'data-testid': 'query-plan-feedback-weighting'"))
check('2C-3 LeadsView scope switch resets allStatus and filterError (2C-0 review closeout)',
  source.includes('setAllStatus(null)') &&
    source.includes('setFilterError(null)') &&
    code.includes('setAllStatus(null)') &&
    code.includes('setFilterError(null)'))

check('2C-3 review fix: task header schedule button is real and prefills the schedule panel',
  source.includes('const openScheduleFromTask = () => {') &&
    source.includes('onClick: openScheduleFromTask') &&
    source.includes('preset: schedulePreset') &&
    !source.includes("title: '定时调度已接入工作区级「定时任务」面板（2C）") &&
    !source.includes("'data-testid': 'schedule-task',\n                  disabled: true"))
check('2C-3 review fix: WeCom 60020/business codes map to Chinese hints with error notices',
  source.includes('wecom_ip_not_trusted') &&
    source.includes('企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试') &&
    source.includes('wecom_errcode_') &&
    source.includes('wecom_send_') &&
    source.includes('wecom_token_') &&
    source.includes('feishu_ws_') &&
    source.includes('client_missing') &&
    source.includes("kind: 'error',"))
check('2C-3 review fix: 已推送 sub-view uses DeliveredRecordsPanel as the single list with unified counts',
  source.includes("sub === 'sent'\n      ? h(DeliveredRecordsPanel") &&
    source.includes('hasAnyDelivered: allDeliveredCount > 0') &&
    source.includes('const allDeliveredCount = deliveredEntriesOf(') &&
    source.includes('if (entries.length === 0) {') &&
    source.includes("'data-testid': 'push-empty-sent'"))
check('2C-3 review fix: schedule delete two-step confirm and independent allowed_operators save',
  source.includes("'data-testid': 'schedule-delete-confirm-box-'") &&
    source.includes("'data-testid': 'schedule-delete-confirm-'") &&
    source.includes("'data-testid': 'schedule-delete-cancel-'") &&
    source.includes('const askDeleteRule = (rule) => {') &&
    source.includes("'data-testid': 'feishu-operators-box'") &&
    source.includes("'data-testid': 'feishu-save-operators'") &&
    source.includes('const saveAllowedOperators = () => {'))
check('2C-3 review fix: channel wording dedupe and narrow-screen platform badge retained',
  source.includes('function pushSentSuccessMessage(channelLabel, suffix) {') &&
    !source.includes('已通过飞书执行反馈卡发送执行反馈卡') &&
    source.includes("return '飞书通道'") &&
    source.includes('@media (max-width: 760px)') &&
    source.includes('.row.flow.ds-push-row > .cell.ds-flow-platform') &&
    code.includes('@media (max-width: 760px)'))
check('2C-3 review fix: settings/dashboard stale internal stage wording cleaned',
  !source.includes('2B 阶段') &&
    !source.includes('2C 阶段') &&
    !source.includes('2B 仅') &&
    !source.includes('未接入（2B') &&
    !code.includes('2B 阶段') &&
    !code.includes('2C 阶段') &&
    source.includes('暂未接入 · 当前仅在本机工作区运行') &&
    source.includes('不预置固定模板') &&
    source.includes('当前版本未接入'))

console.log(JSON.stringify({ ok: true, tool: 'plugin_ux_regressions', checks }))
