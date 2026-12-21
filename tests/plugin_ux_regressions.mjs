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

function loadClient(reactImpl) {
  const registrations = []
  const sandbox = {
    window: { __ModuleLoader__: { load: (entry) => registrations.push(entry) } },
    console,
    fetch: (path, init) => {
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
    },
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

// D4: state filter includes unresolved.
const leadsTree = render(exports.LeadsView, {
  data: { packs: [], runs: [], leads: [] },
  busy: false,
  act: () => Promise.resolve(),
  loading: false,
  nonce: 0,
  setNotice: () => {},
})
const stateFilter = findByTestId(leadsTree, 'leads-state-filter')[0]
const stateOptions = (stateFilter.children || []).filter((child) => child && child.type === 'option')
check('D4 leads state filter offers unresolved', stateOptions.some((option) => option.props.value === 'unresolved' && textOf(option) === '未判定/中止'))

// D5: stop notice becomes terminal status and top refresh clears info.
const runningNotice = { kind: 'info', runId: 'run-abc123', text: '已请求停止 run-abc123（当前状态：running）' }
for (const status of ['stopped', 'completed', 'failed']) {
  const updated = exports.nextStopNotice(runningNotice, [{ run_id: 'run-abc123', status }])
  check('D5 stop notice updates to terminal status ' + status,
    updated.text.includes('已请求停止 run-abc123') && updated.text.includes('当前状态：' + status) && updated.runStatus === status)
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
  text: '已启动异步样例跑批：run-start-1（任务 demo，离线样例源，未访问任何真实平台）',
}
const settledStart = exports.nextStopNotice(startNotice, [{ run_id: 'run-start-1', status: 'stopped' }])
check('D5 started run terminal status replaces old start banner',
  settledStart.text === '跑批 run-start-1 已停止（当前状态：stopped）' &&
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
  source.includes('onGotoTuning: gotoInsights') &&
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

// D7: target split hint in both target inputs.
const splitHint = '提示：目标中的逗号、顿号或斜杠（/）会拆分为多个独立查询词。'
check('D7 TasksView target split hint visible', textOf(tasksTree).includes(splitHint))
check('D7 QueryPlanPanel target split hint visible', textOf(plansTree).includes(splitHint))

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

// D4 insights funnel unresolved card and reconciliation text.
const insightsFunnel = render(exports.InsightsView, {
  data: {
    workspace: { paths: [], exports: [] },
    readiness: { sources: [], risk: {} },
    status: { status: { funnel: { total_leads: 1, unresolved: 1, feedback: {} } } },
  },
  busy: false,
  act: () => Promise.resolve(),
  nonce: 0,
  setNotice: () => {},
})
check('D4 insights shows unresolved card and reconciliation legend',
  textOf(insightsFunnel).includes('未判定/中止') &&
    textOf(insightsFunnel).includes('口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝；待推送为「已通过」中尚未交付的子集。'))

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
check('R31 sidebar task records distinguish safe BSK/TikHub failures and keep legacy hint',
  diagText.includes('异常：environment_error: bsk_cli_exit [command=status exit=1]') &&
    diagText.includes('异常：tikhub_comments_failed: auth_failed:http_403') &&
    diagText.includes('异常：tikhub_detail_failed: auth_failed:business_auth') &&
    diagText.includes('异常：environment_error: bsk_cli_exit'))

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

console.log(JSON.stringify({ ok: true, tool: 'plugin_ux_regressions', checks }))
