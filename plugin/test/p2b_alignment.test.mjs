/**
 * Offline Node regressions for the P2B-1 full-board alignment:
 * - TasksView: live task cards, detail metrics/keywords/reject reasons, 11-column
 *   folded batch history, readiness bar, honest 2C placeholders, batch→review entry.
 * - ReviewView batch focus: scoped read-only GETs, 6-step pipeline, compact rows
 *   without checkboxes/raw text, two-step batch pass restricted to 待审核, lazy
 *   archive loading, EscalationBar only with a real API alert, fail-closed scope.
 * - DeepSalePanel: 任务→本批线索→返回任务/显示全部 navigation without writes.
 * - Dashboard extras: overview/conversion/details/packs/daily/reject/keyword/compare.
 * - LeadsView: human-readable 入库日期 plus preserved workspace export entry.
 * - PreferencesPanel: 2-column CSS, fallback Chinese labels, two-step clear,
 *   selected suggestion count, default-folded advanced folds.
 *
 * Loads the built bundle with the deterministic hook harness; no DOM/network.
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

const root = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
const builtCode = readFileSync(join(root, 'plugin', 'lib', 'client.js'), 'utf8')
const sourceCode = readFileSync(join(root, 'plugin', 'src', 'client', 'index.js'), 'utf8')
const IDENTITY = { workspace: 'agency/client_alpha', client: 'client_alpha' }
const SCOPE_KEY = 'agency/client_alpha::client_alpha'
const PRIVATE_DRIVE = ['C:', 'Users'].join('/')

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
      const key =
        node.props && node.props.key !== undefined && node.props.key !== null
          ? ':' + String(node.props.key)
          : ''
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
                // deterministic stub ignores cleanup errors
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
              // deterministic stub ignores cleanup errors
            }
          }
          const value = slot.fn()
          slot.cleanup = typeof value === 'function' ? value : null
        }
        guard += 1
      } while (dirty && guard < 80)
      return this.tree
    },
    async settle(rounds = 10) {
      for (let index = 0; index < rounds; index += 1) {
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
        instance.hooks[index] = {
          kind: 'state',
          value: typeof initial === 'function' ? initial() : initial,
        }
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
      if (!(index in instance.hooks)) {
        instance.hooks[index] = { kind: 'ref', ref: { current: initial } }
      }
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

function simpleReact() {
  const createElement = (type, props, ...children) => ({
    type,
    props: props || {},
    children: children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false),
  })
  return {
    createElement,
    Fragment: 'Fragment',
    useState: (initial) => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffect: () => {},
    useCallback: (fn) => fn,
    useRef: (initial) => ({ current: initial }),
  }
}

function loadClient(fetchImpl, reactImpl, extras) {
  const registrations = []
  const sandbox = Object.assign(
    {
      window: { __ModuleLoader__: { load: (entry) => registrations.push(entry) } },
      console,
      fetch: fetchImpl || (() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) })),
      setInterval: () => 0,
      clearInterval: () => {},
    },
    extras || {},
  )
  sandbox.globalThis = sandbox
  vm.createContext(sandbox)
  vm.runInContext(builtCode, sandbox)
  assert.equal(registrations.length, 1)
  return registrations[0].factory((name) => {
    if (name !== 'react') throw new Error('unexpected require ' + name)
    return reactImpl || simpleReact()
  })
}

function responseOf(document, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(document),
  })
}

async function flush(harness) {
  harness.rerender()
  await harness.settle(6)
  await harness.settle(6)
}

function walk(node, visit) {
  if (node === null || node === undefined || typeof node !== 'object') return
  if (Array.isArray(node)) {
    node.forEach((child) => walk(child, visit))
    return
  }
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

function byTestId(tree, testid) {
  return findByTestId(tree, testid)[0]
}

function findByType(tree, type) {
  const seen = []
  walk(tree, (node) => {
    if (node.type === type) seen.push(node)
  })
  return seen
}

function findByClass(tree, cls) {
  const seen = []
  walk(tree, (node) => {
    const value = node.props && node.props.className
    if (typeof value === 'string' && value.split(/\s+/).includes(cls)) seen.push(node)
  })
  return seen
}

function textOf(node) {
  if (node === null || node === undefined) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  return (node.children || []).map(textOf).join('')
}

function cellTexts(row) {
  return findByType(row, 'td').map((cell) => textOf(cell).trim())
}

function parseRequest(path) {
  const raw = String(path)
  const [pathname, queryString = ''] = raw.split('?')
  const query = {}
  queryString.split('&').forEach((pair) => {
    if (!pair) return
    const index = pair.indexOf('=')
    const key = index >= 0 ? pair.slice(0, index) : pair
    const value = index >= 0 ? pair.slice(index + 1) : ''
    query[decodeURIComponent(key)] = decodeURIComponent(value)
  })
  const endpoint = pathname.startsWith('/deepsale/api/v1')
    ? pathname.slice('/deepsale/api/v1'.length)
    : pathname
  return { pathname, endpoint, query, raw }
}

// ── TasksView fixtures ───────────────────────────────────────────────────────

function taskRun(no, over) {
  const day = String(20 - (7 - no)).padStart(2, '0')
  return Object.assign(
    {
      run_id: 'run-' + no,
      task_id: 'task-1',
      batch_id: 'batch-' + no,
      goal: '找 AI 视频制作需求',
      status: 'completed',
      source: 'sample',
      pack: { name: 'design', version: '1.0.0' },
      created_at: '2026-12-' + day + 'T14:27:00+08:00',
      started_at: '2026-12-' + day + 'T14:27:00+08:00',
      finished_at: '2026-12-' + day + 'T14:36:00+08:00',
      counts: {
        loads_used: 8,
        load_limit: 20,
        discovered_total: 16,
        observations_total: 8,
        pending_review: 2,
        qualified: 2,
        leads_total: 2,
      },
      plan: { queries: ['AI 视频制作', 'AI 口播'] },
      reject_reasons: [{ label: '同行广告', count: 2 }],
      lead_count: 2,
    },
    over || {},
  )
}

function tasksFixture() {
  const runs = [
    taskRun(1),
    taskRun(2),
    taskRun(3),
    taskRun(4),
    taskRun(5, {
      counts: { loads_used: 3, load_limit: 20, discovered_total: 3, observations_total: 3, pending_review: 0, qualified: 0, leads_total: 0 },
      lead_count: 0,
      reject_reasons: [],
      stop_reason: 'stop_requested',
    }),
    taskRun(6, {
      counts: { loads_used: 6, load_limit: 20, discovered_total: 12, observations_total: 6, pending_review: 0, qualified: 2, leads_total: 4 },
      lead_count: 4,
    }),
    taskRun(7, {
      counts: { loads_used: 12, load_limit: 28, discovered_total: 40, observations_total: 20, pending_review: 5, qualified: 5, leads_total: 4 },
      lead_count: 4,
      reject_reasons: [{ label: '同行广告', count: 3 }, { label: '预算不明确', count: 1 }],
    }),
    Object.assign(taskRun(0, {
      task_id: 'task-2',
      batch_id: 'batch-t2',
      goal: '找旅游定制客户',
      created_at: '2026-12-10T09:00:00+08:00',
      started_at: '2026-12-10T09:00:00+08:00',
      finished_at: '2026-12-10T09:05:00+08:00',
      counts: { loads_used: 2, load_limit: 20, discovered_total: 2, observations_total: 2, pending_review: 0, qualified: 0, leads_total: 0 },
      lead_count: 0,
      reject_reasons: [],
      plan: {},
    }), { run_id: 'run-t2-1', batch_id: 'batch-t2' }),
  ]
  return {
    packs: [
      { name: 'design', version: '1.0.0', display_name: '设计' },
      { name: 'travel', version: '1.0.0', display_name: '旅游' },
    ],
    readiness: {
      sources: [
        { id: 'sample', label: '离线样例', available: true },
        { id: 'bsk', label: 'BSK 免费线', available: false, status: 'not_configured' },
      ],
      risk: {},
    },
    deliveries: {
      items: [
        { lead_code: 'DS-D1', task_id: 'task-1', batch_id: 'batch-7', status: 'delivered', content_revision: 'r-d1', feedback_code: 'A' },
        { lead_code: 'DS-D2', task_id: 'task-1', batch_id: 'batch-7', status: 'delivered', content_revision: 'r-d2' },
      ],
      targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    },
    runs,
  }
}

function tasksProps(data, overrides) {
  return Object.assign(
    {
      data: data || tasksFixture(),
      packs: [],
      busy: false,
      loading: false,
      switchingClient: false,
      scopeKey: SCOPE_KEY,
      setNotice: () => {},
      onOpenBatch: () => {},
      onOpenReview: () => {},
      onRefresh: () => {},
      onSelectTask: () => {},
      onSelectRun: () => {},
    },
    overrides || {},
  )
}

test('TasksView aligns with live board: task cards, 7 metrics, keywords/reject chips, 11-column folded history, readiness and 2C honesty', () => {
  let fetchCalls = 0
  const harness = createHookHarness()
  const client = loadClient((...args) => {
    fetchCalls += 1
    return responseOf({})
  }, harness.react)
  const opened = []
  const openedReview = []
  const notices = []
  let refreshes = 0
  let selectedTasks = []
  let selectedRuns = []
  const baseProps = tasksProps(tasksFixture(), {
    onOpenBatch: (...args) => opened.push(args),
    onOpenReview: (...args) => openedReview.push(args),
    onRefresh: () => {
      refreshes += 1
    },
    setNotice: (notice) => notices.push(notice),
    onSelectTask: (taskId) => selectedTasks.push(taskId),
    onSelectRun: (runId) => selectedRuns.push(runId),
  })
  harness.mount(client.TasksView, baseProps)
  const tree = harness.tree

  // Header, readiness bar (no BrowserSkill), honest schedule banner.
  assert.ok(findByType(tree, 'h1').some((node) => textOf(node) === '任务'))
  assert.ok(textOf(tree).includes('采集目标平台买家需求，按批次查看进度和审核线索。'))
  const readiness = byTestId(tree, 'task-readiness-bar')
  assert.ok(readiness)
  assert.ok(textOf(byTestId(tree, 'task-source-sample')).includes('离线样例：可用'))
  assert.ok(textOf(byTestId(tree, 'task-source-bsk')).includes('BSK 免费线'))
  const recheck = byTestId(tree, 'task-readiness-recheck')
  assert.ok(recheck)
  recheck.props.onClick()
  assert.equal(refreshes, 1)
  const schedule = textOf(byTestId(tree, 'schedule-banner'))
  assert.ok(schedule.includes('定时任务（工作区级 · 进程内调度）'))
  assert.ok(schedule.includes('定时严禁自动推卡'))
  assert.equal(textOf(tree).includes('BrowserSkill'), false)
  assert.equal(textOf(tree).includes('正常抓取'), false)

  // Task cards: newest task selected, MM-DD HH:MM, batch/pending counts, empty-lead wording.
  const card1 = byTestId(tree, 'task-card-task-1')
  assert.ok(card1)
  assert.equal(card1.props['aria-pressed'], 'true')
  assert.ok(textOf(card1).includes('12-20 14:27'))
  assert.ok(textOf(card1).includes('找 AI 视频制作需求'))
  assert.ok(textOf(byTestId(tree, 'task-counts-task-1')).includes('7 批 · 待审 5'))
  const card2 = byTestId(tree, 'task-card-task-2')
  assert.ok(card2)
  assert.equal(card2.props['aria-pressed'], 'false')
  assert.ok(textOf(byTestId(tree, 'task-counts-task-2')).includes('1 批 · 本批无合格线索'))

  // Detail header and actions: batch #, schedule disabled, primary review button, reruns.
  let detail = byTestId(tree, 'run-run-7')
  assert.ok(detail)
  assert.equal(textOf(byTestId(tree, 'batch-meta-time')), '12-20 14:27')
  assert.ok(textOf(detail).includes('第 7 批'))
  const scheduleBtn = byTestId(tree, 'schedule-task')
  assert.equal(scheduleBtn.props.disabled, false)
  assert.equal(typeof scheduleBtn.props.onClick, 'function')
  assert.ok(scheduleBtn.props.title.includes('定时任务'))
  const primary = byTestId(tree, 'open-review-task')
  assert.equal(textOf(primary), '审核第 7 批 · 5 条')
  assert.equal(textOf(byTestId(tree, 'rerun-same')), '开跑第 8 批')
  assert.equal(textOf(byTestId(tree, 'rerun-task')), '改需求再跑')
  assert.equal(textOf(byTestId(tree, 'requery-task')), '换词再跑')
  primary.props.onClick()
  assert.deepEqual(opened, [['task-1', 'batch-7', 'run-7']])
  assert.equal(openedReview.length, 0)
  assert.ok(String(byTestId(tree, 'requery-task').props.title || '').includes('不伪造新词'))

  // Keywords chips + 7 metrics + honest sync/stop/reject reasons.
  const keywords = textOf(byTestId(tree, 'batch-keywords'))
  assert.ok(keywords.includes('AI 视频制作'))
  assert.ok(keywords.includes('AI 口播'))
  assert.equal(textOf(byTestId(tree, 'batch-metric-loads')), '12 / 28')
  assert.equal(textOf(byTestId(tree, 'batch-metric-discovered')), '40')
  assert.equal(textOf(byTestId(tree, 'batch-metric-qualified')), '5')
  assert.equal(textOf(byTestId(tree, 'batch-metric-ingested')), '4')
  assert.equal(textOf(byTestId(tree, 'batch-metric-pending')), '5')
  assert.equal(textOf(byTestId(tree, 'batch-metric-delivered')), '2')
  assert.equal(textOf(byTestId(tree, 'batch-metric-feedback')), '1')
  const metricLabels = findByType(detail, 'dt').map((node) => textOf(node))
  assert.deepEqual(metricLabels, ['页面加载', '搜到的帖子', '机器判定合格', '新增或更新', '待审核', '已推送', '已回执'])
  assert.ok(textOf(byTestId(tree, 'task-sync-note')).includes('未同步（当前版本不写入腾讯表）'))
  assert.ok(textOf(byTestId(tree, 'batch-stop-reason')).includes('停止原因：'))
  const rejects = textOf(byTestId(tree, 'batch-reject-reasons'))
  assert.ok(rejects.includes('同行广告 ×3'))
  assert.ok(rejects.includes('预算不明确 ×1'))
  assert.equal(/human_reject|auto_reject|budget_exhausted/.test(textOf(detail)), false)

  // History: 11 columns, folded to latest 5 ascending, toggle expands/collapses.
  const history = byTestId(tree, 'batch-history')
  assert.ok(history)
  assert.deepEqual(
    findByType(history, 'th').map((node) => textOf(node)),
    ['批次', '开始', '时长', '页', '搜到', '建卡', '合格', '入库', '停止原因', '状态', '线索'],
  )
  const toggle = byTestId(tree, 'batch-history-toggle')
  assert.equal(textOf(toggle), '展开全部 7 批（还有 2 批）')
  assert.equal(toggle.props['aria-expanded'], 'false')
  assert.ok(textOf(byTestId(tree, 'batch-history-fold-note')).includes('已折叠最早 2 批，下表只显示最近 5 批。'))
  assert.ok(textOf(byTestId(tree, 'batch-history')).includes('逐批明细：点「第 N 批」切换上方详情'))
  assert.equal(findByTestId(tree, 'batch-row-run-1').length, 0)
  assert.equal(findByTestId(tree, 'batch-row-run-2').length, 0)
  for (const no of [3, 4, 5, 6, 7]) {
    assert.equal(findByTestId(tree, 'batch-row-run-' + no).length, 1)
  }
  // Ascending order: run-3 before run-7 inside tbody.
  const rowOrder = findByTestId(history, 'batch-row-run-3').length && findIndexInWalk(history, 'batch-row-run-3') < findIndexInWalk(history, 'batch-row-run-7')
  assert.ok(rowOrder)
  assert.equal(byTestId(tree, 'batch-pick-run-7').props['aria-pressed'], 'true')
  assert.equal(textOf(byTestId(tree, 'batch-pick-run-7')), '第 7 批')
  assert.equal(textOf(byTestId(tree, 'batch-leads-run-7')), '本批线索')
  assert.equal(byTestId(tree, 'batch-leads-run-7').props.disabled, false)
  assert.equal(byTestId(tree, 'batch-leads-run-7').props.title, '只看这一批的线索')
  const row5 = cellTexts(byTestId(tree, 'batch-row-run-5'))
  assert.equal(row5[0], '第 5 批')
  assert.ok(row5[8].includes('已按停止请求停止'))
  assert.equal(row5[10], '本批线索')

  toggle.props.onClick()
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'batch-history-toggle')), '收起，只看最近 5 批')
  assert.equal(byTestId(harness.tree, 'batch-history-toggle').props['aria-expanded'], 'true')
  assert.equal(findByTestId(harness.tree, 'batch-history-fold-note').length, 0)
  for (const no of [1, 2, 3, 4, 5, 6, 7]) {
    assert.equal(findByTestId(harness.tree, 'batch-row-run-' + no).length, 1)
  }

  // Batch row lead button calls onOpenBatch only when this batch has ingested leads.
  assert.equal(byTestId(harness.tree, 'batch-leads-run-5').props.disabled, true)
  assert.equal(byTestId(harness.tree, 'batch-leads-run-5').props.title, '这一批没有入库线索')
  assert.equal(byTestId(harness.tree, 'batch-leads-run-6').props.disabled, false)
  byTestId(harness.tree, 'batch-leads-run-6').props.onClick({ stopPropagation: () => {} })
  assert.deepEqual(opened[opened.length - 1], ['task-1', 'batch-6', 'run-6'])

  // Selecting an older batch switches detail with zero network calls.
  byTestId(harness.tree, 'batch-pick-run-6').props.onClick()
  harness.rerender()
  assert.equal(fetchCalls, 0)
  assert.equal(byTestId(harness.tree, 'batch-pick-run-6').props['aria-pressed'], 'true')
  assert.equal(findByTestId(harness.tree, 'run-run-7').length, 0)
  detail = byTestId(harness.tree, 'run-run-6')
  assert.ok(detail)
  assert.ok(textOf(detail).includes('第 6 批'))
  assert.equal(textOf(byTestId(harness.tree, 'open-batch')), '查看本批线索 · 4 条')
  byTestId(harness.tree, 'open-batch').props.onClick()
  assert.deepEqual(opened[opened.length - 1], ['task-1', 'batch-6', 'run-6'])
  assert.equal(textOf(byTestId(harness.tree, 'batch-metric-delivered')), '0')

  // A batch with no ingested leads has primary "run next" and empty reject hint.
  byTestId(harness.tree, 'batch-pick-run-5').props.onClick()
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'run-next')), '开跑第 8 批')
  assert.ok(textOf(byTestId(harness.tree, 'batch-reject-reasons')).includes('本批没有记录未通过原因。'))

  // foldNonce resets the expanded history state.
  assert.equal(textOf(byTestId(harness.tree, 'batch-history-toggle')), '收起，只看最近 5 批')
  harness.props = Object.assign({}, baseProps, { foldNonce: 1 })
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'batch-history-toggle')), '展开全部 7 批（还有 2 批）')
  assert.equal(findByTestId(harness.tree, 'batch-history-fold-note').length, 1)

  // Live pending count reconciliation: snapshot 5 vs live 0 shows the honest note
  // and the primary action falls back to viewing the batch's leads.
  const withLiveLeads = Object.assign({}, tasksFixture(), { leads: [] })
  harness.props = Object.assign({}, baseProps, { data: withLiveLeads, foldNonce: 1 })
  harness.rerender()
  // Select the latest batch again for this assertion.
  byTestId(harness.tree, 'batch-pick-run-7').props.onClick()
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'batch-metric-pending')), '0')
  const reconcile = byTestId(harness.tree, 'pending-reconcile-note')
  assert.ok(reconcile)
  assert.ok(textOf(reconcile).includes('跑批时快照待审核 5 条，当前实际待审核 0 条'))
  assert.equal(textOf(byTestId(harness.tree, 'open-batch')), '查看本批线索 · 4 条')

  // Second task selection flows through onSelectTask and switches detail to its run.
  harness.props = Object.assign({}, baseProps, { foldNonce: 0 })
  harness.rerender()
  byTestId(harness.tree, 'task-card-task-2').props.onClick()
  harness.rerender()
  assert.deepEqual(selectedTasks, ['task-2'])
  assert.ok(selectedRuns.includes(''))
  const t2detail = byTestId(harness.tree, 'run-run-t2-1')
  assert.ok(t2detail)
  assert.ok(textOf(t2detail).includes('第 1 批'))
  assert.equal(textOf(byTestId(harness.tree, 'run-next')), '开跑第 2 批')
  assert.ok(textOf(byTestId(harness.tree, 'batch-keywords')).includes('本批未记录关键词'))
  // 换词再跑 loads the original task into the composer and points to settings; it never invents new keywords.
  byTestId(harness.tree, 'requery-task').props.onClick()
  harness.rerender()
  assert.equal(notices.length, 1)
  assert.ok(notices[0].text.includes('不会伪造新检索词'))
  assert.ok(byTestId(harness.tree, 'goal-input'))
  assert.equal(byTestId(harness.tree, 'goal-input').props.value, '找旅游定制客户')
})

function findIndexInWalk(tree, testid) {
  let index = -1
  let cursor = 0
  walk(tree, (node) => {
    if (node.props && node.props['data-testid'] === testid && index < 0) index = cursor
    cursor += 1
  })
  return index
}

test('TasksView empty state keeps composer, readiness, schedule banner and review shortcut', () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  const openedReview = []
  harness.mount(
    client.TasksView,
    tasksProps(
      {
        packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
        readiness: { sources: [{ id: 'sample', label: '离线样例', available: true }], risk: {} },
        runs: [],
      },
      { onOpenReview: (taskId) => openedReview.push(taskId) },
    ),
  )
  const tree = harness.tree
  assert.ok(findByType(tree, 'h1').some((node) => textOf(node) === '任务'))
  assert.ok(byTestId(tree, 'task-readiness-bar'))
  assert.ok(textOf(byTestId(tree, 'schedule-banner')).includes('定时严禁自动推卡'))
  assert.ok(byTestId(tree, 'start-run'))
  assert.ok(byTestId(tree, 'goal-input'))
  assert.ok(textOf(byTestId(tree, 'source-hint')).includes('未访问任何真实平台'))
  const goReview = findByType(tree, 'button').find((node) => textOf(node) === '去线索处理')
  assert.ok(goReview)
  goReview.props.onClick()
  assert.deepEqual(openedReview, [''])
})

// ── ReviewView batch focus fixtures ─────────────────────────────────────────

const PENDING_LEAD = {
  lead_id: 101,
  lead_code: 'DS-R1',
  task_id: 'task-1',
  batch_id: 'batch-1',
  content_revision: 'rev-r1',
  state: 'pending_review',
  platform: 'xiaohongshu',
  pack_name: 'design',
  pack_version: '1.0.0',
  city: '杭州',
  title: '待审线索一',
  summary: '待审摘要一，绝不包含正文',
  text: 'RAWTEXT-PENDING-SECRET',
  published_at: '2026-12-20T10:00:00+08:00',
  claims: { claims: [], unknowns: [] },
  analysis: {},
}

const REJECTED_HUMAN_LEAD = {
  lead_id: 102,
  lead_code: 'DS-H1',
  task_id: 'task-1',
  batch_id: 'batch-1',
  content_revision: 'rev-h1',
  state: 'rejected_human',
  platform: 'xiaohongshu',
  pack_name: 'design',
  pack_version: '1.0.0',
  city: '杭州',
  title: '人工拒绝线索',
  summary: '拒绝摘要',
  text: 'RAWTEXT-H1-SECRET',
  decision: { reason_text: '同行广告' },
  reject_reason: { code: 'human_reject' },
  claims: { claims: [], unknowns: [] },
  analysis: {},
}

const BATCH_DELIVERIES = [
  {
    lead_code: 'DS-U1',
    lead_id: 201,
    task_id: 'task-1',
    batch_id: 'batch-1',
    status: 'awaiting_authorize',
    content_revision: 'rev-u1',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '待推送线索',
    summary: '待推送摘要',
    text: 'RAWTEXT-UNPUSHED-SECRET',
  },
  {
    lead_code: 'DS-S1',
    lead_id: 202,
    task_id: 'task-1',
    batch_id: 'batch-1',
    status: 'delivered',
    content_revision: 'rev-s1',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '已推送线索',
    summary: '等待回执摘要',
    text: 'RAWTEXT-SENT-SECRET',
  },
  {
    lead_code: 'DS-B1',
    lead_id: 203,
    task_id: 'task-1',
    batch_id: 'batch-1',
    status: 'delivered',
    content_revision: 'rev-b1',
    feedback_code: 'B',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '未联系线索',
    summary: '未联系摘要',
    text: 'RAWTEXT-B-SECRET',
  },
  {
    lead_code: 'DS-X1',
    lead_id: 204,
    task_id: 'task-1',
    batch_id: 'batch-2',
    status: 'awaiting_authorize',
    content_revision: 'rev-x1',
    title: '别批线索不应出现',
    summary: 'FOREIGN-BATCH-SUMMARY',
    text: 'RAWTEXT-X-SECRET',
  },
]

function batchFunnel(overrides) {
  return Object.assign(
    {
      total_leads: 6,
      pending_review: 1,
      pending_push: 1,
      rejected_human: 1,
      rejected_auto: 0,
      approved: 4,
      delivered_cards: 3,
      feedback: { A: 0, B: 1, C: 0, D: 0, pending_feedback: 1 },
    },
    overrides || {},
  )
}

function reviewBatchFetch(calls, options) {
  const opts = options || {}
  const identity = () =>
    opts.mismatch ? { workspace: 'agency/client_beta', client: 'client_beta' } : Object.assign({}, IDENTITY)
  return (path, init) => {
    const method = (init && init.method) || 'GET'
    const parsed = parseRequest(path)
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body, endpoint: parsed.endpoint, query: parsed.query })
    if (method === 'POST' && parsed.endpoint.startsWith('/leads/') && parsed.endpoint.endsWith('/review')) {
      return responseOf(Object.assign({ ok: true, lead: Object.assign({}, PENDING_LEAD, { state: 'approved' }) }, identity()))
    }
    if (parsed.endpoint === '/status') {
      const status = { funnel: batchFunnel(opts.funnel) }
      if (opts.alert) status.alert = opts.alert
      return responseOf(Object.assign({}, identity(), { status }))
    }
    if (parsed.endpoint === '/leads') {
      if (parsed.query.state === 'pending_review') {
        return responseOf(Object.assign({}, identity(), { leads: opts.leads !== undefined ? opts.leads : [PENDING_LEAD] }))
      }
      if (parsed.query.state === 'rejected_human') {
        return responseOf(Object.assign({}, identity(), {
          leads: opts.rejectedHuman !== undefined ? opts.rejectedHuman : [REJECTED_HUMAN_LEAD],
        }))
      }
      if (parsed.query.state === 'rejected_auto') {
        return responseOf(Object.assign({}, identity(), { leads: opts.rejectedAuto || [] }))
      }
      return responseOf(Object.assign({}, identity(), { leads: [] }))
    }
    if (parsed.endpoint === '/deliveries') {
      return responseOf(Object.assign({}, identity(), {
        items: opts.deliveries !== undefined ? opts.deliveries : BATCH_DELIVERIES,
        targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
      }))
    }
    return responseOf(Object.assign({ ok: false, error: 'unexpected_path' }, identity()))
  }
}

function reviewBatchProps(overrides) {
  return Object.assign(
    {
      data: {
        packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
        runs: [],
        queue: { queue: [], count: 0 },
        deliveries: { items: [], targets: [] },
        leadsPending: [],
        leads: [],
        status: { status: { funnel: {} } },
      },
      busy: false,
      switchingClient: false,
      scopeKey: SCOPE_KEY,
      act: (operation, message) =>
        Promise.resolve()
          .then(operation)
          .then((doc) => {
            if (typeof message === 'function') message(doc)
            return doc
          }),
      loading: false,
      nonce: 'batch-nonce-1',
      focusBatch: { taskId: 'task-1', batchId: 'batch-1', runId: 'run-1', nonce: 'batch-nonce-1' },
      onBackToTasks: () => {},
      onShowAllBatch: () => {},
      onClearTaskFilter: () => {},
      onOpenLead: () => {},
    },
    overrides || {},
  )
}

test('ReviewView 本批提示 focus: scoped read-only GETs, 6-step pipeline, no checkboxes/raw text, two-step batch pass only on 待审核', async () => {
  const calls = []
  const harness = createHookHarness()
  const client = loadClient(reviewBatchFetch(calls, {}), harness.react)
  let backs = 0
  let shows = 0
  harness.mount(
    client.ReviewView,
    reviewBatchProps({
      onBackToTasks: () => {
        backs += 1
      },
      onShowAllBatch: () => {
        shows += 1
      },
    }),
  )
  await flush(harness)
  let tree = harness.tree

  // Batch focus chrome; no normal tabs/filters/focusbar; no escalation bar without an API alert.
  assert.ok(byTestId(tree, 'batch-focus'))
  assert.equal(textOf(byTestId(tree, 'batch-back')), '‹ 返回任务')
  assert.equal(textOf(byTestId(tree, 'batch-focusbar-text')), '本批：待审 1 · 待推送 1 · 已推送 1 · 已归档 2')
  assert.equal(textOf(byTestId(tree, 'batch-focus-show-all')), '显示全部')
  assert.equal(findByTestId(tree, 'escalation-bar').length, 0)
  assert.equal(findByTestId(tree, 'focusbar').length, 0)
  assert.equal(findByTestId(tree, 'review-tab-review').length, 0)
  assert.equal(findByType(tree, 'h1').some((node) => textOf(node) === '本批线索'), true)
  assert.ok(textOf(tree).includes('待审核 → 跟进（推送/回执）→ 已归档'))
  assert.equal(findByType(tree, 'th').length, 0, 'batch focus has no table headers')

  // Exactly the three scoped read-only GETs; rejects/scope are checked before use.
  const batchStatusCall = calls.find((call) => call.endpoint === '/status')
  assert.ok(batchStatusCall)
  assert.equal(batchStatusCall.method, 'GET')
  assert.equal(batchStatusCall.query.task_id, 'task-1')
  assert.equal(batchStatusCall.query.batch_id, 'batch-1')
  const pendingCall = calls.find((call) => call.endpoint === '/leads' && call.query.state === 'pending_review')
  assert.ok(pendingCall)
  assert.equal(pendingCall.method, 'GET')
  assert.equal(pendingCall.query.task_id, 'task-1')
  assert.equal(pendingCall.query.batch_id, 'batch-1')
  assert.equal(pendingCall.query.limit, '300')
  assert.ok(calls.some((call) => call.endpoint === '/deliveries' && call.method === 'GET'))
  assert.equal(calls.filter((call) => call.method === 'POST').length, 0)

  // Pipeline counts: collect = batch total, five stages sum to 5 + honest delta note.
  assert.equal(textOf(byTestId(tree, 'batch-pipeline-collect')), '6采集入库')
  assert.equal(byTestId(tree, 'batch-pipeline-collect').props['aria-disabled'], 'true')
  assert.equal(textOf(byTestId(tree, 'batch-pipeline-audit')), '1待审核')
  assert.equal(textOf(byTestId(tree, 'batch-pipeline-unpushed')), '1待推送')
  assert.equal(textOf(byTestId(tree, 'batch-pipeline-sent')), '1已推送')
  assert.equal(textOf(byTestId(tree, 'batch-pipeline-contacted')), '0已联系')
  assert.equal(textOf(byTestId(tree, 'batch-pipeline-archive')), '2已归档')
  assert.equal(byTestId(tree, 'batch-pipeline-audit').props['aria-pressed'], 'true')
  assert.ok(
    textOf(byTestId(tree, 'batch-pipeline-note')).includes('另有 1 条待重判/未判定/已撤回，未计入六个环节（采集入库 6 条）'),
  )

  // Compact 待审核 row: no checkbox, no raw text; batch pass is two-step and review-only.
  const pendingRow = byTestId(tree, 'batch-flow-DS-R1')
  assert.ok(pendingRow)
  assert.equal(textOf(byTestId(tree, 'batch-flow-title-DS-R1')), '待审线索一')
  assert.equal(textOf(byTestId(tree, 'batch-flow-status-DS-R1')), '待审核')
  assert.equal(textOf(byTestId(tree, 'batch-flow-next-DS-R1')), '审核')
  assert.equal(findByType(pendingRow, 'input').length, 0)
  assert.equal(textOf(tree).includes('RAWTEXT-'), false)
  let passButton = byTestId(tree, 'batch-pass')
  assert.equal(textOf(passButton), '批量通过（不自动发卡）')
  assert.equal(passButton.props.disabled, false)
  passButton.props.onClick()
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'batch-pass')), '确认通过 1 条（不自动发卡）')
  assert.equal(calls.filter((call) => call.method === 'POST').length, 0)
  byTestId(harness.tree, 'batch-pass').props.onClick()
  await flush(harness)
  const reviews = calls.filter((call) => call.endpoint === '/leads/DS-R1/review')
  assert.equal(reviews.length, 1)
  assert.equal(reviews[0].method, 'POST')
  assert.deepEqual(reviews[0].body, {
    actor: 'human',
    scope: 'review_only',
    decision: 'pass',
    task_id: 'task-1',
    content_revision: 'rev-r1',
  })

  // Switch stages: unpushed/sent/contacted/empty via pipeline cards.
  byTestId(harness.tree, 'batch-pipeline-unpushed').props.onClick()
  harness.rerender()
  tree = harness.tree
  assert.equal(byTestId(tree, 'batch-pipeline-unpushed').props['aria-pressed'], 'true')
  passButton = byTestId(tree, 'batch-pass')
  assert.equal(passButton.props.disabled, true)
  assert.ok(passButton.props.title.includes('仅待审核环节可批量通过'))
  assert.ok(byTestId(tree, 'batch-flow-DS-U1'))
  assert.equal(textOf(byTestId(tree, 'batch-flow-status-DS-U1')), '待推送')
  assert.equal(textOf(byTestId(tree, 'batch-flow-next-DS-U1')), '去推送')
  assert.equal(findByTestId(tree, 'batch-flow-DS-X1').length, 0)
  assert.equal(findByTestId(tree, 'batch-flow-DS-R1').length, 0)
  assert.equal(textOf(tree).includes('RAWTEXT-'), false)
  assert.equal(textOf(tree).includes('FOREIGN-BATCH-SUMMARY'), false)

  byTestId(tree, 'batch-pipeline-sent').props.onClick()
  harness.rerender()
  tree = harness.tree
  assert.ok(byTestId(tree, 'batch-flow-DS-S1'))
  assert.equal(textOf(byTestId(tree, 'batch-flow-status-DS-S1')), '已推送')
  assert.equal(textOf(byTestId(tree, 'batch-flow-next-DS-S1')), '等待回执')

  byTestId(tree, 'batch-pipeline-contacted').props.onClick()
  harness.rerender()
  tree = harness.tree
  const empty = byTestId(tree, 'batch-empty')
  assert.ok(empty)
  assert.ok(textOf(empty).includes('这一环节还没有线索'))
  assert.ok(textOf(empty).includes('这一批还没有已联系的线索。记回执 A 后出现在这里。'))
  assert.equal(byTestId(tree, 'batch-pass').props.disabled, true)

  // Archive stage lazily loads rejected_human + rejected_auto, merges B/C/D feedback rows.
  const beforeArchive = calls.length
  byTestId(tree, 'batch-pipeline-archive').props.onClick()
  await flush(harness)
  tree = harness.tree
  const archiveCalls = calls.slice(beforeArchive)
  const rejectedHuman = archiveCalls.find((call) => call.endpoint === '/leads' && call.query.state === 'rejected_human')
  const rejectedAuto = archiveCalls.find((call) => call.endpoint === '/leads' && call.query.state === 'rejected_auto')
  assert.ok(rejectedHuman)
  assert.ok(rejectedAuto)
  assert.equal(rejectedHuman.method, 'GET')
  assert.equal(rejectedHuman.query.batch_id, 'batch-1')
  assert.equal(rejectedHuman.query.task_id, 'task-1')
  assert.equal(rejectedAuto.query.batch_id, 'batch-1')
  assert.equal(byTestId(tree, 'batch-flow-DS-H1') !== undefined, true)
  assert.equal(textOf(byTestId(tree, 'batch-flow-status-DS-H1')), '已拒绝')
  assert.equal(textOf(byTestId(tree, 'batch-flow-next-DS-H1')), '已归档')
  assert.equal(textOf(byTestId(tree, 'batch-flow-summary-DS-H1')), '同行广告')
  assert.ok(byTestId(tree, 'batch-flow-DS-B1'))
  assert.equal(textOf(byTestId(tree, 'batch-flow-status-DS-B1')), '未联系')
  assert.equal(textOf(byTestId(tree, 'batch-flow-next-DS-B1')), '已归档')
  const passOnArchive = byTestId(tree, 'batch-pass')
  assert.equal(passOnArchive.props.disabled, true)
  assert.equal(passOnArchive.props.title, '仅待审核环节可批量通过；已归档不可批量通过')
  assert.equal(textOf(tree).includes('RAWTEXT-'), false)
  // Archive lazy-load adds only GETs.
  assert.equal(calls.filter((call) => call.method === 'POST').length, 1)

  // Back / show-all navigation callbacks.
  byTestId(tree, 'batch-back').props.onClick()
  assert.equal(backs, 1)
  byTestId(tree, 'batch-focus-show-all').props.onClick()
  assert.equal(shows, 1)
})

test('ReviewView 本批 EscalationBar renders only with a real API alert and scope mismatch fails closed', async () => {
  const alertCalls = []
  const alertHarness = createHookHarness()
  const alertClient = loadClient(
    reviewBatchFetch(alertCalls, { alert: { text: '有 1 条线索需人工复核' } }),
    alertHarness.react,
  )
  alertHarness.mount(alertClient.ReviewView, reviewBatchProps({}))
  await flush(alertHarness)
  const bar = byTestId(alertHarness.tree, 'escalation-bar')
  assert.ok(bar)
  assert.equal(textOf(bar), '有 1 条线索需人工复核')

  const mismatchCalls = []
  const mismatchHarness = createHookHarness()
  const mismatchClient = loadClient(reviewBatchFetch(mismatchCalls, { mismatch: true }), mismatchHarness.react)
  mismatchHarness.mount(mismatchClient.ReviewView, reviewBatchProps({}))
  await flush(mismatchHarness)
  const error = byTestId(mismatchHarness.tree, 'batch-error')
  assert.ok(error)
  assert.ok(textOf(error).includes('本批线索读取失败：响应作用域不匹配，已丢弃'))
  assert.equal(byTestId(mismatchHarness.tree, 'batch-pipeline-collect'), undefined)
  assert.equal(byTestId(mismatchHarness.tree, 'batch-list'), undefined)
  assert.equal(textOf(mismatchHarness.tree).includes('RAWTEXT-'), false)
})

// ── DeepSalePanel navigation ─────────────────────────────────────────────────

function panelAlignmentRouter() {
  const state = { calls: [], workspace: 'agency/client_alpha', client: 'client_alpha' }
  const identity = () => ({ workspace: state.workspace, client: state.client })
  const runs = [
    taskRun(1),
    taskRun(2),
    taskRun(3),
    taskRun(4),
    taskRun(5),
    taskRun(6, {
      counts: { loads_used: 6, load_limit: 20, discovered_total: 12, observations_total: 6, pending_review: 0, qualified: 2, leads_total: 4 },
      lead_count: 4,
    }),
    taskRun(7, {
      counts: { loads_used: 12, load_limit: 28, discovered_total: 40, observations_total: 20, pending_review: 5, qualified: 5, leads_total: 4 },
      lead_count: 4,
    }),
  ]
  const pendingLead = Object.assign({}, PENDING_LEAD, { batch_id: 'batch-7' })
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const parsed = parseRequest(path)
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    state.calls.push({ path: String(path), method, body, endpoint: parsed.endpoint, query: parsed.query })
    if (parsed.endpoint === '/status') {
      return responseOf(Object.assign({}, identity(), {
        status: {
          funnel: {
            total_leads: 3,
            pending_review: 1,
            pending_push: 1,
            rejected_human: 1,
            rejected_auto: 0,
            approved: 1,
            delivered_cards: 0,
            feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 },
          },
        },
      }))
    }
    if (parsed.endpoint === '/packs') {
      return responseOf(Object.assign({}, identity(), {
        packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
      }))
    }
    if (parsed.endpoint === '/runs') return responseOf(Object.assign({}, identity(), { runs }))
    if (parsed.endpoint === '/rejudge/queue') return responseOf(Object.assign({}, identity(), { queue: [], count: 0 }))
    if (parsed.endpoint === '/deliveries') {
      return responseOf(Object.assign({}, identity(), {
        items: [],
        targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
      }))
    }
    if (parsed.endpoint === '/leads') {
      if (parsed.query.state === 'pending_review') {
        return responseOf(Object.assign({}, identity(), { leads: [pendingLead] }))
      }
      if (parsed.query.state === 'rejected_human' || parsed.query.state === 'rejected_auto') {
        return responseOf(Object.assign({}, identity(), { leads: [] }))
      }
      return responseOf(Object.assign({}, identity(), { leads: [pendingLead] }))
    }
    if (parsed.endpoint === '/workspace') {
      return responseOf(Object.assign({}, identity(), {
        storage: { mode: 'agency', workspace: state.workspace, client: state.client, db_size_bytes: 4096 },
        paths: [],
        exports: [],
      }))
    }
    if (parsed.endpoint === '/readiness') {
      return responseOf(Object.assign({}, identity(), {
        sources: [],
        risk: {},
        judge: { available: false, real_model_ready: false },
        sinks: [],
        real_integrations_ready: false,
      }))
    }
    return responseOf(Object.assign({ ok: false, error: 'unexpected_path' }, identity()))
  }
  return { state, fetchImpl }
}

test('DeepSalePanel: 任务→本批线索→返回任务 preserves task/batch selection, resets fold, and 显示全部 clears batch focus without writes', async () => {
  const router = panelAlignmentRouter()
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(16)
  let tree = harness.tree

  assert.ok(byTestId(tree, 'view-tasks'))
  const primary = byTestId(tree, 'open-review-task')
  assert.ok(primary)
  assert.equal(textOf(primary), '审核第 7 批 · 1 条')
  assert.equal(textOf(byTestId(tree, 'task-counts-task-1')), '7 批 · 待审 1')
  // Expand history before navigating away.
  assert.equal(textOf(byTestId(tree, 'batch-history-toggle')), '展开全部 7 批（还有 2 批）')
  byTestId(tree, 'batch-history-toggle').props.onClick()
  harness.rerender()
  tree = harness.tree
  assert.equal(textOf(byTestId(tree, 'batch-history-toggle')), '收起，只看最近 5 批')

  byTestId(tree, 'open-review-task').props.onClick()
  await harness.settle(20)
  await harness.settle(20)
  tree = harness.tree
  assert.ok(byTestId(tree, 'view-review'))
  assert.ok(byTestId(tree, 'batch-focus'))
  assert.ok(textOf(byTestId(tree, 'batch-focusbar-text')).includes('本批：待审 1 · 待推送 1 · 已推送 0 · 已归档 1'))
  assert.equal(findByTestId(tree, 'review-task-filter').length, 0)
  // Scoped batch GETs were issued; no write requests at all.
  const batchStatusCalls = router.state.calls.filter(
    (call) => call.endpoint === '/status' && call.query.batch_id === 'batch-7' && call.query.task_id === 'task-1',
  )
  assert.ok(batchStatusCalls.length >= 1)
  const batchLeadCalls = router.state.calls.filter(
    (call) => call.endpoint === '/leads' && call.query.state === 'pending_review' && call.query.batch_id === 'batch-7',
  )
  assert.ok(batchLeadCalls.length >= 1)
  assert.equal(batchLeadCalls[0].method, 'GET')
  assert.equal(batchLeadCalls[0].query.task_id, 'task-1')
  assert.ok(router.state.calls.some((call) => call.endpoint === '/deliveries' && call.method === 'GET'))

  // Back to tasks: selected task/batch kept, fold reset to latest 5.
  byTestId(tree, 'batch-back').props.onClick()
  await harness.settle(20)
  await harness.settle(20)
  tree = harness.tree
  assert.ok(byTestId(tree, 'view-tasks'))
  assert.equal(byTestId(tree, 'task-card-task-1').props['aria-pressed'], 'true')
  assert.equal(byTestId(tree, 'batch-pick-run-7').props['aria-pressed'], 'true')
  assert.ok(byTestId(tree, 'run-run-7'))
  assert.equal(textOf(byTestId(tree, 'batch-history-toggle')), '展开全部 7 批（还有 2 批）')
  assert.ok(byTestId(tree, 'batch-history-fold-note'))
  assert.equal(findByTestId(tree, 'batch-row-run-1').length, 0)

  // Re-enter batch focus, then 显示全部 returns to normal 线索处理 without stale task filter.
  byTestId(tree, 'open-review-task').props.onClick()
  await harness.settle(20)
  await harness.settle(20)
  tree = harness.tree
  assert.ok(byTestId(tree, 'batch-focus'))
  byTestId(tree, 'batch-focus-show-all').props.onClick()
  await harness.settle(20)
  await harness.settle(20)
  tree = harness.tree
  assert.ok(byTestId(tree, 'view-review'))
  assert.equal(findByTestId(tree, 'batch-focus').length, 0)
  assert.ok(byTestId(tree, 'focusbar'))
  assert.ok(byTestId(tree, 'review-tab-review'))
  assert.equal(findByTestId(tree, 'review-task-filter').length, 0)
  assert.equal(router.state.calls.filter((call) => call.method === 'POST').length, 0)
})

// ── Dashboard extras ─────────────────────────────────────────────────────────

const DASHBOARD_FIXTURE = {
  overview: {
    total_leads: 10,
    rejected_auto: 2,
    entered_manual: 8,
    approved: 5,
    delivered_cards: 4,
    feedback_total: 2,
    archived: 4,
    pending_review: 1,
    needs_rejudge: 0,
    unresolved: 0,
    rejected_human: 1,
    pending_push: 1,
  },
  conversion: {
    manual_pass: { num: 5, den: 8 },
    push: { num: 4, den: 5 },
    feedback: { num: 2, den: 4 },
    deal: { num: 1, den: 4 },
  },
  details: {
    pending_review: 1,
    needs_rejudge: 0,
    unresolved: 0,
    pending_push: 1,
    delivered_cards: 4,
    pending_feedback: 2,
    feedback_total: 2,
    feedback_breakdown: { A: 1, B: 1, C: 0, D: 1 },
    rejected_human: 1,
    rejected_auto: 2,
    approved: 5,
  },
  pack_distribution: [
    { pack: 'design', count: 6 },
    { pack: 'travel', count: 2 },
    { pack: 'aivideo', count: 1 },
  ],
  daily_runs: {
    rows: [
      { date: '2026-12-20', runs: 2, discovered: 30, cards: 20, qualified: 8, ingested: 6, pass_rate: 0.4, ingest_rate: 0.3 },
      { date: '2026-12-21', runs: 1, discovered: 5, cards: 4, qualified: 1, ingested: 1, pass_rate: null, ingest_rate: null },
    ],
    totals: { runs: 3, discovered: 35, cards: 24, qualified: 9, ingested: 7, pass_rate: 0.4, ingest_rate: 0.45 },
  },
  keyword_effects: [{ keyword: 'AI 生图', runs: 2, discovered: 20, kept: 6, rejected: 14 }],
  top_reject_reasons: [{ label: '同行广告', count: 3 }, { label: '预算不明确', count: 1 }],
  batch_compare: [
    {
      task_id: 'task-internal-1',
      goal: '找 AI 视频需求',
      batches: [
        { index: 1, label: '第 1 批', discovered: 10, cards: 8, qualified: 3, ingested: 3, delta: { discovered: 0, cards: 0, qualified: 0, ingested: 0 } },
        { index: 2, label: '第 2 批', discovered: 20, cards: 12, qualified: 5, ingested: 4, delta: { discovered: 10, cards: 4, qualified: 2, ingested: 1 } },
      ],
    },
  ],
}

function dashboardData(dashboard) {
  const statusDoc = { status: { funnel: { total_leads: 10, pending_review: 1, approved: 5, rejected_human: 1, rejected_auto: 2, pending_push: 1, delivered_cards: 4, feedback: { A: 1, B: 1, C: 0, D: 1, pending_feedback: 2 } } } }
  if (dashboard) statusDoc.status.dashboard = dashboard
  return {
    status: statusDoc,
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    runs: [],
  }
}

test('DashboardView extras render real funnel data with human labels, deltas and honest 2C/empty states', () => {
  const client = loadClient()
  const tree = client.DashboardView({ data: dashboardData(DASHBOARD_FIXTURE) })
  assert.ok(byTestId(tree, 'dashboard-extras'))
  for (const id of ['dash-overview', 'dash-conversion', 'dash-details', 'dash-packs', 'dash-daily', 'dash-reject-top', 'dash-keywords', 'dash-batch-compare']) {
    assert.ok(byTestId(tree, id), id + ' exists')
  }

  const overview = textOf(byTestId(tree, 'dash-overview'))
  for (const label of ['入库', '机审拦下', '进人工', '人工通过', '已推送', '已回执', '已归档']) {
    assert.ok(overview.includes(label), 'overview label ' + label)
  }
  assert.ok(overview.includes('总览（从入库到归档）'))
  assert.ok(overview.includes('核对：入库'))
  assert.ok(overview.includes('腾讯表同步尚未接入，当前不伪造同步数据'))

  const conversionCard = byTestId(tree, 'dash-conversion')
  assert.ok(textOf(conversionCard).includes('转化（评价产品行不行看这四个）'))
  assert.equal(
    findByType(conversionCard, 'div').filter((node) => String((node.props && node.props.className) || '') === 'ds-conv-card').length,
    4,
  )
  assert.ok(textOf(conversionCard).includes('A 已联系不计成交，仅 D 计成交'))
  assert.ok(textOf(byTestId(tree, 'dash-details')).includes('明细'))

  assert.equal(textOf(byTestId(tree, 'dash-conv-人工通过率')), '人工通过率：63%（5/8）')
  assert.equal(textOf(byTestId(tree, 'dash-conv-推送率')), '推送率：80%（4/5）')
  assert.equal(textOf(byTestId(tree, 'dash-conv-回执率')), '回执率：50%（2/4）')
  assert.equal(textOf(byTestId(tree, 'dash-conv-成单率')), '成单率：25%（1/4）')
  const details = textOf(byTestId(tree, 'dash-details'))
  assert.ok(details.includes('回执构成'))
  assert.ok(details.includes('回执 A 已联系：1'))
  assert.ok(details.includes('回执 B 未联系：1'))
  assert.ok(details.includes('回执 D 已成单：1'))
  // Live 7-number detail row + honest 2C numbering placeholders.
  for (const fragment of [
    '待审核：1',
    '待推送：1',
    '推送过（含历史）：4',
    '等回执（已推未反馈）：2',
    '全部有回执：2',
    '有编号：—',
    '缺编号（推不出去）：—',
  ]) {
    assert.ok(details.includes(fragment), 'detail fragment ' + fragment)
  }
  assert.ok(details.includes('依赖腾讯表同步，当前显示 —，不伪造'))

  const packs = textOf(byTestId(tree, 'dash-packs'))
  assert.ok(packs.includes('设计'))
  assert.ok(packs.includes('旅游'))
  assert.ok(packs.includes('AI 视频'))
  assert.ok(packs.includes('未分类'))
  assert.equal(packs.includes('design'), false)
  // Pack distribution always renders the 4 live rows (design/travel/aivideo/unclassified).
  assert.deepEqual(
    ['design', 'travel', 'aivideo', 'none'].map((key) => textOf(byTestId(tree, 'dash-pack-' + key))),
    ['设计6', '旅游2', 'AI 视频1', '未分类0'],
  )
  // Order: live 4-card groups come before the folded local supplement.
  const dashboardText = textOf(tree)
  assert.ok(dashboardText.indexOf('总览（从入库到归档）') < dashboardText.indexOf('本机补充：'))
  assert.ok(dashboardText.indexOf('明细') < dashboardText.indexOf('包分布'))
  assert.ok(dashboardText.indexOf('包分布') < dashboardText.indexOf('跑批时序（按天）'))

  const daily = byTestId(tree, 'dash-daily')
  const dailyTable = findByType(daily, 'table')[0]
  assert.deepEqual(findByType(dailyTable, 'th').map((node) => textOf(node)), ['日期', '批次', '抓到', '建卡', '合格', '入库', '合格率', '入库率'])
  const dailyRows = findByType(dailyTable, 'tbody')[0].children
  assert.deepEqual(cellTexts(dailyRows[0]), ['2026-12-20', '2', '30', '20', '8', '6', '40%', '30%'])
  assert.deepEqual(cellTexts(dailyRows[1]), ['2026-12-21', '1', '5', '4', '1', '1', '—', '—'])
  const totalRow = dailyRows.find((row) => row.props && String(row.props.className || '').includes('ds-total-row'))
  assert.ok(totalRow)
  assert.deepEqual(cellTexts(totalRow), ['合计', '3', '35', '24', '9', '7', '40%', '45%'])

  const topReject = textOf(byTestId(tree, 'dash-reject-top'))
  assert.ok(topReject.includes('同行广告 ×3'))
  assert.ok(topReject.includes('预算不明确 ×1'))

  const keywords = byTestId(tree, 'dash-keywords')
  const kwTable = findByType(keywords, 'table')[0]
  assert.deepEqual(findByType(kwTable, 'th').map((node) => textOf(node)), ['关键词', '用了几批', '抓到', '合格', '成单'])
  assert.deepEqual(cellTexts(findByType(kwTable, 'tbody')[0].children[0]), ['AI 生图', '2', '20', '6', '—'])
  assert.ok(textOf(keywords).includes('成单统计来自本机 A/B/C/D 回执（仅 D 计成交），不伪造'))

  const compare = byTestId(tree, 'dash-batch-compare')
  const compareDetails = findByType(compare, 'details')
  assert.equal(compareDetails.length, 1)
  assert.equal(compareDetails[0].props.open, true)
  assert.equal(textOf(findByType(compareDetails[0], 'summary')[0]), '找 AI 视频需求（2 批）')
  assert.deepEqual(
    findByType(compareDetails[0], 'th').map((node) => textOf(node)),
    ['批次', '搜到', '建卡', '合格', '入库', 'Δ搜到', 'Δ建卡', 'Δ合格', 'Δ入库'],
  )
  const compareRows = findByType(compareDetails[0], 'tbody')[0].children
  assert.deepEqual(cellTexts(compareRows[0]), ['第 1 批', '10', '8', '3', '3', '0', '0', '0', '0'])
  assert.deepEqual(cellTexts(compareRows[1]), ['第 2 批', '20', '12', '5', '4', '+10', '+4', '+2', '+1'])
  const deltaCells = findByType(compareRows[0], 'td').filter((cell) => String(cell.props.className || '').startsWith('ds-delta-'))
  assert.equal(deltaCells.length, 4)
  assert.ok(deltaCells.every((cell) => cell.props.className === 'ds-delta-zero'))
  const secondDelta = findByType(compareRows[1], 'td').filter((cell) => String(cell.props.className || '').startsWith('ds-delta-'))
  assert.ok(secondDelta.every((cell) => cell.props.className === 'ds-delta-pos'))
  const allText = textOf(tree)
  assert.equal(allText.includes('task-internal-1'), false)
  assert.equal(allText.includes('buyer_active'), false)
  assert.equal(allText.includes('rejected_human'), false)

  // Empty-but-present dashboard renders honest empty states; zero-denominator shows —.
  const emptyDash = {
    overview: DASHBOARD_FIXTURE.overview,
    conversion: { manual_pass: { num: 0, den: 0 }, push: { num: 0, den: 0 }, feedback: { num: 0, den: 0 }, deal: { num: 0, den: 0 } },
    details: { feedback_breakdown: {} },
    pack_distribution: [],
    daily_runs: { rows: [], totals: null },
    keyword_effects: [],
    top_reject_reasons: [],
    batch_compare: [],
  }
  const emptyTree = client.DashboardView({ data: dashboardData(emptyDash) })
  const emptyText = textOf(emptyTree)
  assert.deepEqual(
    ['design', 'travel', 'aivideo', 'none'].map((key) => textOf(byTestId(emptyTree, 'dash-pack-' + key))),
    ['设计0', '旅游0', 'AI 视频0', '未分类0'],
  )
  assert.ok(emptyText.includes('暂无跑批记录。'))
  assert.ok(emptyText.includes('暂无被拒原因统计。'))
  assert.ok(emptyText.includes('暂无关键词效果数据（仅真实只读跑批会记录逐词效果）。'))
  assert.ok(emptyText.includes('暂无逐批对比数据。'))
  assert.equal(textOf(byTestId(emptyTree, 'dash-conv-人工通过率')), '人工通过率：—（0/0）')

  // No dashboard payload (live old engine): the same live 4-card groups are derived
  // from the real funnel/runs locally, and the legacy board folds into a supplement.
  const plainTree = client.DashboardView({ data: dashboardData(null) })
  assert.ok(byTestId(plainTree, 'dashboard-extras'))
  assert.ok(byTestId(plainTree, 'dash-overview'))
  const plainText = textOf(plainTree)
  assert.ok(plainText.includes('总览（从入库到归档）'))
  assert.ok(plainText.includes('10入库'))
  assert.ok(plainText.includes('5人工通过'))
  assert.ok(plainText.includes('有编号：—'))
  assert.deepEqual(
    ['design', 'travel', 'aivideo', 'none'].map((key) => textOf(byTestId(plainTree, 'dash-pack-' + key))),
    ['设计0', '旅游0', 'AI 视频0', '未分类0'],
  )
  assert.ok(byTestId(plainTree, 'dash-supplement'))
  assert.ok(plainText.indexOf('总览（从入库到归档）') < plainText.indexOf('本机补充：'))
  assert.ok(findByType(plainTree, 'h3').length > 0)
})

// ── Live old-engine dashboard fallback: derive the same aggregates from /runs + /leads ──

test('DashboardView live fallback derives daily runs, batch compare, reject chips and pack distribution from /runs + /leads when dashboard is absent', async () => {
  const calls = []
  const funnel = { total_leads: 4, pending_review: 1, rejected_auto: 2, rejected_human: 0, approved: 1, pending_push: 1, delivered_cards: 0, feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 } }
  const runs = [
    {
      run_id: 'run-1',
      task_id: 'task-1',
      batch_id: 'batch-1',
      status: 'completed',
      source: 'bsk',
      created_at: '2026-12-20T09:00:00+08:00',
      started_at: '2026-12-20T09:00:00+08:00',
      conditions: { goal: '找设计客户' },
      pack: { name: 'design', version: '1.0.0' },
      counts: { observations_total: 10, discovered_total: 12, pending_review: 3, leads_total: 4 },
      plan: { reject_histogram: { task_mismatch: 2, 'semantic_classification:noise': 1 } },
    },
    {
      run_id: 'run-2',
      task_id: 'task-1',
      batch_id: 'batch-2',
      status: 'completed',
      source: 'bsk',
      created_at: '2026-12-20T18:00:00+08:00',
      started_at: '2026-12-20T18:00:00+08:00',
      conditions: { goal: '找设计客户' },
      pack: { name: 'design', version: '1.0.0' },
      counts: { observations_total: 6, discovered_total: 8, pending_review: 1, leads_total: 2 },
      plan: { reject_histogram: { task_mismatch: 1 } },
    },
    {
      run_id: 'run-3',
      task_id: 'task-2',
      batch_id: 'batch-3',
      status: 'completed',
      source: 'bsk',
      created_at: '2026-12-21T10:00:00+08:00',
      started_at: '2026-12-21T10:00:00+08:00',
      conditions: { goal: '找旅游客户' },
      pack: { name: 'travel', version: '1.0.0' },
      counts: { observations_total: 5, discovered_total: 5, pending_review: 0, leads_total: 1 },
      plan: { reject_histogram: {} },
    },
  ]
  const leads = [
    { lead_code: 'D-1', state: 'pending_review', pack_name: 'design' },
    { lead_code: 'D-2', state: 'approved', pack_name: 'design' },
    { lead_code: 'D-3', state: 'rejected_auto', pack_name: 'aivideo' },
    { lead_code: 'D-4', state: 'rejected_auto', pack_name: '' },
  ]
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ url, method: 'GET' })
    const base = { ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' }
    if (url.pathname === '/deepsale/api/v1/leads') {
      return responseOf(Object.assign({}, base, { leads }))
    }
    return responseOf(base)
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.DashboardView, {
    data: { status: { status: { funnel } }, runs, packs: [{ name: 'design', version: '1.0.0' }] },
    scopeKey: 'agency/client_alpha::client_alpha',
  })
  await flush(harness)
  const allLeadReads = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(allLeadReads.length, 1)
  assert.equal(allLeadReads[0].url.searchParams.get('limit'), '500')
  assert.ok(textOf(harness.tree).includes('所有数字同源：GET /api/v1/funnel'))
  assert.ok(byTestId(harness.tree, 'dashboard-extras'))
  // Pack distribution derived from /leads → design 2, travel 0, aivideo 1, unclassified 1.
  assert.deepEqual(
    ['design', 'travel', 'aivideo', 'none'].map((key) => textOf(byTestId(harness.tree, 'dash-pack-' + key))),
    ['设计2', '旅游0', 'AI 视频1', '未分类1'],
  )
  // Daily runs aggregated from real run counts by start date.
  const daily = byTestId(harness.tree, 'dash-daily')
  const dailyRows = findByType(daily, 'tbody')[0].children
  assert.deepEqual(cellTexts(dailyRows[0]), ['2026-12-20', '2', '20', '16', '4', '6', '25%', '38%'])
  assert.deepEqual(cellTexts(dailyRows[1]), ['2026-12-21', '1', '5', '5', '0', '1', '0%', '20%'])
  const totalRow = dailyRows.find((row) => row.props && String(row.props.className || '').includes('ds-total-row'))
  assert.deepEqual(cellTexts(totalRow), ['合计', '3', '25', '21', '4', '7', '19%', '33%'])
  // Batch compare groups runs per task with deltas relative to the first batch.
  const compare = textOf(byTestId(harness.tree, 'dash-batch-compare'))
  assert.ok(compare.includes('找设计客户（2 批）'))
  assert.ok(compare.includes('找旅游客户（1 批）'))
  // Reject reason chips are humanized (no raw English enum leaks).
  const rejectText = textOf(byTestId(harness.tree, 'dash-reject-top'))
  assert.ok(rejectText.includes('与任务需求不匹配 ×3'))
  assert.ok(rejectText.includes('×1'))
  assert.equal(rejectText.includes('task_mismatch'), false)
  assert.equal(rejectText.includes('semantic_classification'), false)
  // Overview/details stay on the real funnel; 2C numbering remains honest dash.
  const detailsText = textOf(byTestId(harness.tree, 'dash-details'))
  assert.ok(detailsText.includes('待审核：1'))
  assert.ok(detailsText.includes('有编号：—'))
  assert.ok(detailsText.includes('缺编号（推不出去）：—'))
  // Keyword effects are not exposed by the old engine; honest empty state, never fabricated.
  assert.ok(textOf(byTestId(harness.tree, 'dash-keywords')).includes('暂无关键词效果数据'))
  assert.ok(calls.every((call) => call.method === 'GET'))
})

// ── LeadsView 入库日期 + preserved export ────────────────────────────────────

function leadsAlignmentFetch(calls) {
  const leads = [
    {
      lead_id: 1,
      lead_code: 'DS-DATE-1',
      task_id: 'task-1',
      content_revision: 'rev-1',
      state: 'pending_review',
      platform: 'xiaohongshu',
      pack_name: 'design',
      pack_version: '1.0.0',
      city: '杭州',
      title: '需要 AI 视频制作',
      summary: '摘要内容',
      text: 'LONGRAW 正文不展开',
      created_at: '2026-12-20T08:00:00+08:00',
      published_at: '2026-12-01T00:00:00+08:00',
      source_url: 'https://www.xiaohongshu.com/explore/abc',
      claims: { claims: [], unknowns: [] },
      analysis: {},
    },
    {
      lead_id: 2,
      lead_code: 'DS-DATE-2',
      task_id: 'task-1',
      content_revision: 'rev-2',
      state: 'pending_review',
      platform: 'xiaohongshu',
      pack_name: 'design',
      pack_version: '1.0.0',
      city: '杭州',
      title: '只有发布时间',
      summary: '摘要内容二',
      text: '正文二',
      published_at: '2026-11-05T12:30:00+08:00',
      source_url: 'https://www.xiaohongshu.com/explore/def',
      claims: { claims: [], unknowns: [] },
      analysis: {},
    },
  ]
  return (path, init) => {
    const url = new URL(String(path), 'http://local.invalid')
    calls.push({ path: String(path), init, url })
    if (url.pathname === '/deepsale/api/v1/leads') {
      return responseOf(Object.assign({ ok: true, leads }, IDENTITY))
    }
    if (url.pathname === '/deepsale/api/v1/export') {
      const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : {}
      return responseOf(Object.assign({
        ok: true,
        exports: [
          {
            relative_path: 'exports/leads-' + body.format + '.csv',
            rows: 2,
            path: [PRIVATE_DRIVE, 'PrivateUser', 'exports', 'leads.csv'].join('/'),
          },
        ],
      }, IDENTITY))
    }
    return responseOf(Object.assign({ ok: true }, IDENTITY))
  }
}

test('LeadsView shows readable 入库日期 (not raw ISO) and keeps the workspace export entry unchanged', async () => {
  const calls = []
  const notices = []
  const harness = createHookHarness()
  const client = loadClient(leadsAlignmentFetch(calls), harness.react)
  harness.mount(client.LeadsView, {
    data: {
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      runs: [{ run_id: 'run-1', task_id: 'task-1', pack: { name: 'design', version: '1.0.0' }, status: 'completed', conditions: { goal: '找 AI 视频需求' } }],
      leads: [],
    },
    busy: false,
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => {
          notices.push(typeof message === 'function' ? message(doc) : message)
          return doc
        }),
    loading: false,
    nonce: 0,
    setNotice: (notice) => notices.push(notice),
    scopeKey: SCOPE_KEY,
    onOpenLead: () => {},
  })
  await flush(harness)
  const tree = harness.tree
  assert.ok(byTestId(tree, 'lead-row-DS-DATE-1'))
  const date1 = byTestId(tree, 'lead-date-DS-DATE-1')
  assert.ok(date1)
  assert.equal(textOf(date1), '2026-12-20')
  assert.equal(textOf(date1).includes('T08:00'), false)
  assert.equal(date1.props.title, '入库 2026-12-20 08:00')
  const date2 = byTestId(tree, 'lead-date-DS-DATE-2')
  assert.ok(date2)
  assert.equal(textOf(date2), '2026-11-05')
  assert.equal(date2.props.title, '入库 2026-11-05 12:30')
  assert.equal(textOf(tree).includes('2026-12-20T08:00:00'), false)
  // Six-column compact rows keep title/summary and never expand the raw body.
  assert.equal(textOf(byTestId(tree, 'lead-title-DS-DATE-1')), '需要 AI 视频制作')
  assert.equal(textOf(byTestId(tree, 'lead-summary-DS-DATE-1')), '摘要内容')
  assert.equal(textOf(tree).includes('LONGRAW'), false)
  // Rows are sorted newest-first (created_at beats published_at).
  assert.ok(textOf(tree).indexOf('DS-DATE-1') < textOf(tree).indexOf('DS-DATE-2'))

  // Export buttons and fixed workspace export scope preserved untouched.
  const exportScope = textOf(byTestId(tree, 'export-scope-label'))
  assert.ok(exportScope.includes('固定导出全工作区已通过项，不受上方状态/任务/包筛选影响'))
  assert.equal(textOf(byTestId(tree, 'export-csv')), '导出 CSV')
  assert.equal(textOf(byTestId(tree, 'export-html')), '导出 HTML')
  byTestId(tree, 'export-csv').props.onClick()
  await flush(harness)
  let exportCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/export')
  assert.equal(exportCalls.length, 1)
  assert.equal(exportCalls[0].init.method, 'POST')
  const csvBody = JSON.parse(exportCalls[0].init.body)
  assert.equal(csvBody.format, 'csv')
  assert.deepEqual(Object.keys(csvBody).sort(), ['basename', 'format'])
  assert.ok(textOf(harness.tree).includes('exports/leads-csv.csv'))
  assert.ok(String(notices.join(' ')).includes('当前工作区全部已通过项'))
  byTestId(harness.tree, 'export-html').props.onClick()
  await flush(harness)
  exportCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/export')
  assert.equal(exportCalls.length, 2)
  assert.equal(JSON.parse(exportCalls[1].init.body).format, 'html')
  assert.equal(textOf(harness.tree).includes(PRIVATE_DRIVE), false)
})

// ── PreferencesPanel usability ───────────────────────────────────────────────

test('PreferencesPanel: 2-column CSS, Chinese fallback labels, two-step clear, suggestion count and default-folded folds', async () => {
  // Layout/structure source guarantees (P-05..P-13, P-14).
  assert.ok(sourceCode.includes('#deepsale-oss-root .ds-pref-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr));'))
  assert.ok(builtCode.includes('grid-template-columns: repeat(2, minmax(0, 1fr))'))
  assert.ok(sourceCode.includes('#deepsale-oss-root .ds-pref-grid textarea { min-height: 76px; }'))
  assert.ok(sourceCode.includes('#deepsale-oss-root .ds-pref-grid .ds-field { flex: 0 0 auto; }'))
  assert.ok(sourceCode.includes('@container dsroot (max-width: 900px)'))
  assert.ok(sourceCode.includes('@media (max-width: 820px)'))
  assert.equal(sourceCode.includes('open: true'), false)
  assert.ok(
    /'details',\s*\{ className: 'ds-settings-fold' \},\s*h\('summary', null, '风险诊断详情'\)/.test(sourceCode),
  )
  assert.ok(
    /'details',\s*\{ className: 'ds-settings-fold' \},\s*h\('summary', null, '关键词调词与拒因对账（高级；仅人工确认生效）'\)/.test(sourceCode),
  )

  const calls = []
  const notices = []
  const pack = { name: 'design', version: '1.0.0', display_name: '远程高客单专业设计外包服务（设计）' }
  const prefDoc = {
    ok: true,
    workspace: IDENTITY.workspace,
    client: IDENTITY.client,
    pack: { name: 'design', version: '1.0.0' },
    preferences: { work_mode: 'any', contract_entity: 'any', excluded_subtypes: [], min_budget_note: '', extra_exclusions: [] },
    fields: [],
    suggestions: [
      { suggestion_id: 'sg-1', label: '预算不明确', count: 3, apply_mode: 'exclude', hint_text: '明确预算底线后排除' },
      { suggestion_id: 'sg-2', label: '同行广告', count: 2, apply_mode: 'exclude', hint_text: '明确排除同行' },
    ],
    overrides: { has_override: false, feedback_hints: [], feedback_exclude: [] },
  }
  let releasePrefs = null
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const parsed = parseRequest(path)
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body, endpoint: parsed.endpoint, query: parsed.query })
    if (method === 'GET' && parsed.endpoint === '/packs/design/preferences') {
      return new Promise((resolve) => {
        releasePrefs = () => resolve(responseOf(prefDoc))
      })
    }
    if (method === 'POST' && parsed.endpoint === '/packs/design/preferences') {
      return responseOf(Object.assign({ ok: true, applied: true, result: {} }, IDENTITY))
    }
    if (method === 'POST' && parsed.endpoint === '/packs/design/suggestions/confirm') {
      return responseOf(Object.assign({ ok: true, applied_suggestions: ['sg-1'], unapplied_suggestions: [] }, IDENTITY))
    }
    return responseOf(Object.assign({ ok: true }, IDENTITY))
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = {
    packs: [pack],
    selectedPackKey: 'design@1.0.0',
    scopeKey: SCOPE_KEY,
    expectedWorkspace: IDENTITY.workspace,
    expectedClient: IDENTITY.client,
    busy: false,
    switchingClient: false,
    nonce: 1,
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => {
          notices.push(typeof message === 'function' ? message(doc) : message)
          return doc
        }),
    setNotice: (notice) => notices.push(notice),
  }
  harness.mount(client.PreferencesPanel, props)
  harness.rerender()
  // P-07: before binding succeeds, save/clear are visible, disabled, and the reason is visible.
  assert.ok(textOf(byTestId(harness.tree, 'preferences-bound-state')).includes('读取并校验当前行业包成功前禁止写入'))
  const preSave = byTestId(harness.tree, 'preferences-save')
  const preClear = byTestId(harness.tree, 'preferences-clear')
  assert.ok(preSave)
  assert.ok(preClear)
  assert.equal(preSave.props.disabled, true)
  assert.equal(preClear.props.disabled, true)
  assert.ok(String(preSave.props.title || '').includes('等待当前行业包偏好读取并校验完成'))
  assert.ok(String(preClear.props.title || '').includes('等待当前行业包偏好读取并校验完成'))
  assert.ok(String(preSave.props.className || '').includes('btn primary'))
  assert.ok(String(preClear.props.className || '').includes('btn danger'))
  assert.ok(textOf(byTestId(harness.tree, 'preferences-clear-warning')).includes('操作前需再次点击确认'))
  assert.equal(typeof releasePrefs, 'function')
  releasePrefs()
  await flush(harness)
  let tree = harness.tree

  const packSelect = byTestId(tree, 'preferences-pack-select')
  assert.ok(String(packSelect.props.className || '').includes('ds-long-select'))
  assert.ok(String(packSelect.props.title || '').includes('远程高客单专业设计外包服务（设计）'))
  assert.equal(packSelect.props['aria-label'], '当前行业包')
  assert.ok(textOf(byTestId(tree, 'preferences-bound-state')).includes('已绑定'))

  // Five fields with visible Chinese labels + placeholders (fallback labels when fields omitted).
  const grid = findByClass(tree, 'ds-pref-grid')[0]
  assert.ok(grid)
  const labels = findByClass(grid, 'ds-field').map((field) => textOf(findByClass(field, 'ds-subtitle')[0]))
  assert.deepEqual(labels, ['工作方式', '签约主体', '排除的细分类型', '预算底线说明', '额外排除词'])
  const gridText = textOf(grid)
  for (const rawKey of ['work_mode', 'contract_entity', 'excluded_subtypes', 'min_budget_note', 'extra_exclusions']) {
    assert.equal(gridText.includes(rawKey), false)
  }
  assert.ok(String(byTestId(tree, 'pref-excluded_subtypes').props.placeholder || '').length > 0)
  assert.ok(String(byTestId(tree, 'pref-min_budget_note').props.placeholder || '').length > 0)
  assert.ok(String(byTestId(tree, 'pref-extra_exclusions').props.placeholder || '').length > 0)
  assert.equal(byTestId(tree, 'pref-work_mode').props['aria-label'], '工作方式')
  assert.equal(byTestId(tree, 'pref-contract_entity').props['aria-label'], '签约主体')
  assert.equal(byTestId(tree, 'pref-excluded_subtypes').props['aria-label'], '排除的细分类型')
  assert.equal(byTestId(tree, 'pref-min_budget_note').props['aria-label'], '预算底线说明')
  assert.equal(byTestId(tree, 'pref-extra_exclusions').props['aria-label'], '额外排除词')
  assert.ok(textOf(tree).includes('尚未写入任何私有偏好覆盖文件（零侵入）。'))

  // Save/clear classes, warning text and two-step destructive clear.
  const saveBtn = byTestId(tree, 'preferences-save')
  const clearBtn = byTestId(tree, 'preferences-clear')
  assert.ok(String(saveBtn.props.className || '').includes('btn primary'))
  assert.ok(String(clearBtn.props.className || '').includes('btn danger'))
  assert.ok(textOf(byTestId(tree, 'preferences-clear-warning')).includes('操作前需再次点击确认'))
  clearBtn.props.onClick()
  harness.rerender()
  tree = harness.tree
  assert.equal(calls.filter((call) => call.method === 'POST').length, 0)
  assert.equal(textOf(byTestId(tree, 'preferences-clear')), '再次点击确认清空（恢复公共默认）')
  assert.ok(textOf(byTestId(tree, 'preferences-clear-warning')).startsWith('确认清空：'))
  byTestId(tree, 'preferences-clear').props.onClick()
  await flush(harness)
  const clearPosts = calls.filter((call) => call.method === 'POST' && call.endpoint === '/packs/design/preferences')
  assert.equal(clearPosts.length, 1)
  assert.deepEqual(clearPosts[0].body, { actor: 'human', confirm: true, clear: true, version: '1.0.0' })
  tree = harness.tree
  assert.equal(textOf(byTestId(tree, 'preferences-clear')), '清空偏好（恢复公共默认）')
  assert.ok(String(notices.join(' ')).includes('已清空本包客户私有偏好'))
  assert.equal(calls.filter((call) => call.method === 'POST').length, 1, 'save was never auto-triggered')

  // Suggestions: unchecked by default, selected count ticks up, confirm posts only selected ids.
  assert.equal(textOf(byTestId(tree, 'suggestions-selected-count')), '已选 0 条')
  assert.equal(byTestId(tree, 'suggestions-confirm').props.disabled, true)
  const sg1 = byTestId(tree, 'suggestion-sg-1')
  const sg1Input = findByType(sg1, 'input')[0]
  assert.equal(sg1Input.props.checked, false)
  const sg2Input = findByType(byTestId(tree, 'suggestion-sg-2'), 'input')[0]
  assert.equal(sg2Input.props.checked, false)
  sg1Input.props.onChange({ target: { checked: true } })
  harness.rerender()
  tree = harness.tree
  assert.equal(textOf(byTestId(tree, 'suggestions-selected-count')), '已选 1 条')
  const confirmBtn = byTestId(tree, 'suggestions-confirm')
  assert.equal(confirmBtn.props.disabled, false)
  confirmBtn.props.onClick()
  await flush(harness)
  const confirmPosts = calls.filter((call) => call.endpoint === '/packs/design/suggestions/confirm')
  assert.equal(confirmPosts.length, 1)
  assert.deepEqual(confirmPosts[0].body, {
    actor: 'human',
    confirm: true,
    version: '1.0.0',
    selected_suggestions: ['sg-1'],
  })
  assert.ok(String(notices.join(' ')).includes('已应用勾选的 1 条建议'))
})
