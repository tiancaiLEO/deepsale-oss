/**
 * Offline Node regressions for the P2B-1 UI overhaul:
 * review drawer actions, human review submission, leads local search and
 * scope honesty, dashboard funnel/counts rendering, grouped settings without
 * private paths, push-card local simulation confirmation and the 2C placeholder.
 *
 * Loads the committed bundle with a deterministic hook harness; no DOM,
 * network or external package is used.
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
const PRIVATE_ROOT = ['C:', 'Users', 'PrivateUser'].join('/')
const PRIVATE_DB = PRIVATE_ROOT + '/AppData/hidden.db'
const PRIVATE_EXPORT = PRIVATE_ROOT + '/AppData/exports/leads-a.csv'
const PRIVATE_CSV = PRIVATE_ROOT + '/secret/leads-test.csv'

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
  await harness.settle(4)
  await harness.settle(4)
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

function textOf(node) {
  if (node === null || node === undefined) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOf).join('')
  return (node.children || []).map(textOf).join('')
}

function textOutsideDetails(node) {
  if (node === null || node === undefined) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (Array.isArray(node)) return node.map(textOutsideDetails).join('')
  if (!node || typeof node !== 'object') return ''
  if (node.type === 'details') return ''
  return (node.children || []).map(textOutsideDetails).join('')
}

function optionsOf(select) {
  return (select.children || []).filter((child) => child && child.type === 'option')
}

test('LeadDrawer review actions: pass, reject with optional free-text reason, no preset buttons, token in link only', () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  const packs = [{ name: 'design', version: '1.0.0', display_name: '设计' }]
  const lead = {
    lead_id: 7,
    lead_code: 'DS-P1',
    task_id: 'task-1',
    content_revision: 'rev-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    city: '杭州',
    text: '想找靠谱牙科',
    published_at: '2026-01-01T00:00:00+08:00',
    source_url: 'https://www.xiaohongshu.com/explore/abc123?xsec_token=TOK1&xsec_source=pc_search',
    extended: { raw_state: 'machine-hidden-value' },
    claims: { claims: [{ kind: 'need', value: '牙科', quote: '想找靠谱牙科' }], unknowns: [] },
  }
  const calls = []
  const drawerProps = {
    lead,
    packs,
    busy: false,
    onReview: (...args) => calls.push(args),
    onClose: () => {},
    onGotoTuning: () => {},
  }
  harness.mount(client.LeadDrawer, drawerProps)
  const tree = harness.tree
  assert.equal(findByTestId(tree, 'lead-drawer').length, 1)
  const textarea = byTestId(tree, 'review-reason-input')
  assert.ok(textarea)
  assert.match(textarea.props.placeholder, /拒绝原因/)
  assert.match(textarea.props.placeholder, /可留空/)
  const passButton = byTestId(tree, 'review-pass')
  const rejectButton = byTestId(tree, 'review-reject')
  const dryrunButton = byTestId(tree, 'review-dryrun')
  assert.equal(textOf(passButton), '通过，进入跟进')
  assert.equal(textOf(rejectButton), '拒绝并归档')
  assert.equal(textOf(dryrunButton), '预演一下')
  assert.equal(sourceCode.includes('QUICK_REJECT_REASONS'), false)
  // Only the three human review buttons exist; no preset quick-reject reason chips.
  const buttons = findByType(tree, 'button')
  assert.equal(buttons.some((node) => /快速拒绝|快捷拒因|一键拒绝/.test(textOf(node))), false)
  assert.equal(findByTestId(tree, 'quick-reject').length, 0)

  // Dry run is local-only: renders a preview and never calls onReview (no write).
  dryrunButton.props.onClick()
  harness.rerender()
  const preview = byTestId(harness.tree, 'dryrun-preview')
  assert.ok(preview)
  assert.match(textOf(preview), /预演结果（未写入任何数据）/)
  assert.match(textOf(preview), /不会自动创建外发授权或发送消息/)
  assert.equal(calls.length, 0)

  textarea.props.ref.current = { value: '  同行广告  ' }
  rejectButton.props.onClick()
  assert.equal(calls.length, 1)
  assert.equal(calls[0][0], lead)
  assert.deepEqual(calls[0].slice(1), ['reject', 'human_reject', '同行广告'])

  textarea.props.ref.current = { value: '   ' }
  rejectButton.props.onClick()
  assert.deepEqual(calls[1].slice(1), ['reject', 'human_reject', ''])

  passButton.props.onClick()
  assert.deepEqual(calls[2].slice(1), ['pass'])

  // Token stays in the href; visible text and default (non-details) UI never
  // expose the raw token or machine diagnostics.
  const anchors = findByType(tree, 'a')
  assert.equal(anchors.length, 1)
  assert.equal(anchors[0].props.target, '_blank')
  assert.equal(anchors[0].props.rel, 'noopener noreferrer')
  assert.equal(
    anchors[0].props.href,
    'https://www.xiaohongshu.com/explore/abc123?xsec_token=TOK1&xsec_source=pc_search',
  )
  assert.equal(textOf(anchors[0]), '打开小红书原文')
  const visible = textOutsideDetails(tree)
  assert.equal(visible.includes('TOK1'), false)
  assert.equal(visible.includes('machine-hidden-value'), false)
  const details = findByType(tree, 'details')
  assert.equal(details.length, 1)
  assert.ok(textOf(details[0]).includes('详情与诊断'))
  assert.ok(textOf(details[0]).includes('machine-hidden-value'))

  // Rejected lead exposes tuning navigation only (no review actions).
  const tuning = []
  harness.props = Object.assign({}, drawerProps, {
    lead: Object.assign({}, lead, { state: 'rejected_human', decision: { reason_text: '同行广告' } }),
    onGotoTuning: (entry) => tuning.push(entry),
  })
  const rejected = harness.rerender()
  assert.equal(findByTestId(rejected, 'review-pass').length, 0)
  assert.equal(findByTestId(rejected, 'review-reject').length, 0)
  const tuneButton = byTestId(rejected, 'drawer-goto-tuning-DS-P1')
  assert.ok(tuneButton)
  tuneButton.props.onClick()
  assert.equal(tuning.length, 1)
})

test('LeadDrawer live layout: 原帖摘要 first (no raw text), source has only 作者/入库时间/评分/原帖, live timeline labels, folded raw text', () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  const packs = [{ name: 'design', version: '1.0.0', display_name: '远程高客单专业设计外包' }]
  const lead = {
    lead_id: 1,
    lead_code: 'DS-000001',
    task_id: 'task-1',
    content_revision: 'rev-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    city: '杭州',
    title: '杭州招人｜组建 AI 视觉创意团队',
    text: 'LONGRAW 完整原文不应出现在抽屉顶部，我们想找服装出图 AI 模特 外包 团队，支持远程协作，详细要求如下……',
    created_at: '2026-12-24T21:23:53+08:00',
    published_at: '2026-12-18T21:23:44+08:00',
    timeval_status: 'urgent',
    source_url: 'https://www.xiaohongshu.com/explore/abc123?xsec_token=TOK1&xsec_source=pc_search',
    batches: ['batch-bsk-1'],
    extended: { raw_state: 'machine-hidden-value' },
    analysis: {
      classification: 'buyer_active',
      task_match: true,
      worth_following: true,
      confidence: 0.78,
      reason: '品牌公司本人主动招募 AI 视觉创意团队，属于 AI 生图相关终端买方需求。',
      evidence_quote: '招 AI 视觉创意团队',
      missing_fields: ['工作方式', '预算范围', '时间档期'],
      window: '7d',
    },
    claims: { claims: [], unknowns: [] },
  }
  harness.mount(client.LeadDrawer, { lead, packs, busy: false, onReview: () => {}, onClose: () => {} })
  const tree = harness.tree
  const drawer = byTestId(tree, 'lead-drawer')
  const drawerText = textOf(drawer)
  assert.ok(drawerText.includes('杭州招人｜组建 AI 视觉创意团队'))
  // Header second row: status badge + pack short name + mono code.
  assert.ok(drawerText.includes('待审核'))
  assert.ok(drawerText.includes('设计'))
  assert.ok(drawerText.includes('DS-000001'))

  // 原帖摘要 section holds only summary/evidence text, never raw text.
  const summary = textOf(byTestId(tree, 'lead-summary'))
  assert.ok(summary.includes('品牌公司本人主动招募 AI 视觉创意团队'))
  assert.equal(summary.includes('LONGRAW'), false)
  const headings = findByType(drawer, 'h4').map((node) => textOf(node))
  assert.deepEqual(headings, ['原帖摘要', '来源', '流转进度', '下一步'])
  // Old chips/keywords are removed from the live drawer.
  assert.equal(findByTestId(tree, 'lead-analysis-chips').length, 0)
  assert.equal(findByTestId(tree, 'lead-keywords').length, 0)

  // Source section: 作者 / 入库时间 / 评分 / 原帖 only (no 发布时间 / 来源 rows).
  const visible = textOutsideDetails(tree)
  assert.ok(visible.includes('作者'))
  assert.ok(visible.includes('入库时间'))
  assert.ok(visible.includes('评分'))
  assert.ok(visible.includes('原帖'))
  assert.ok(visible.includes('2026-12-24 21:23'))
  assert.equal(textOf(byTestId(tree, 'lead-drawer-created-DS-000001')), '2026-12-24 21:23')
  assert.ok(visible.includes('78 · 强需求'))
  assert.equal(visible.includes('发布时间'), false)
  assert.equal(visible.includes('时效较急'), false)
  assert.equal(visible.includes('✨'), false)
  assert.equal(visible.includes('LONGRAW'), false)
  assert.equal(visible.includes('machine-hidden-value'), false)
  // Exactly one original-post anchor; token stays in href, visible label is plain.
  const anchors = findByType(drawer, 'a')
  assert.equal(anchors.length, 1)
  assert.equal(textOf(anchors[0]), '打开小红书原文')
  assert.equal(anchors[0].props.target, '_blank')
  assert.equal(anchors[0].props.rel, 'noopener noreferrer')

  // 流转进度 uses live step labels.
  const timeline = textOf(byTestId(tree, 'lead-timeline'))
  assert.ok(timeline.includes('批次 batch-bsk-1'))
  assert.ok(timeline.includes('审核'))
  assert.ok(timeline.includes('待审核'))
  assert.ok(timeline.includes('编号'))
  assert.ok(timeline.includes('未推送'))
  assert.ok(timeline.includes('等待回执'))
  assert.ok(timeline.includes('未归档'))
  assert.equal(timeline.includes('2C 接入'), false)

  // 下一步 shows the review actions for pending_review.
  assert.equal(findByTestId(tree, 'review-pass').length, 1)
  assert.equal(findByTestId(tree, 'review-reject').length, 1)
  assert.equal(findByTestId(tree, 'review-dryrun').length, 1)

  // Full original text stays inside a closed details element.
  const details = findByType(tree, 'details')
  assert.equal(details.length, 1)
  assert.equal(details[0].props.open, undefined)
  assert.ok(textOf(details[0]).includes('LONGRAW'))
  assert.ok(textOf(details[0]).includes('machine-hidden-value'))
})

test('ReviewView live layout: packed pipeline, fixed 4 pack chips + 环节, compact rows without checkboxes/classification, two-step batch pass only', async () => {
  const fetches = []
  const notices = []
  const opened = []
  const harness = createHookHarness()
  const client = loadClient(
    (path, init) => {
      fetches.push({ path: String(path), method: (init && init.method) || 'GET', body: init && init.body })
      return responseOf({ ok: true, lead: { lead_code: 'DS-R1', state: 'approved' }, leads: [] })
    },
    harness.react,
  )
  const leadA = {
    lead_id: 1,
    lead_code: 'DS-R1',
    task_id: 'task-1',
    content_revision: 'rev-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '服装品牌招 AI 生图团队',
    text: '想找服装出图团队 RAW-TEXT-SHOULD-NOT-SHOW',
    analysis: { classification: 'buyer_active', task_match: true, worth_following: true, confidence: 0.8, reason: '品牌主动需求' },
  }
  const leadB = {
    lead_id: 2,
    lead_code: 'DS-R2',
    task_id: 'task-1',
    content_revision: 'rev-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '同行接单广告',
    text: '我们提供 AI 生图服务',
    analysis: { classification: 'seller_ad', task_match: false, worth_following: false, confidence: 0.9, reason: '商家自我推广' },
  }
  const props = {
    data: {
      packs: [
        { name: 'design', version: '1.0.0', display_name: '设计' },
        { name: 'travel', version: '1.0.0', display_name: '旅游' },
        { name: 'aivideo', version: '1.0.0', display_name: 'AI 视频' },
      ],
      queue: { queue: [], count: 0 },
      leadsPending: [leadA, leadB],
      deliveries: { items: [], targets: [] },
      status: {
        status: {
          funnel: {
            total_leads: 10,
            pending_review: 2,
            pending_push: 1,
            rejected_human: 1,
            rejected_auto: 2,
            delivered_cards: 3,
            feedback: { A: 1, B: 1, C: 0, D: 1, pending_feedback: 1 },
          },
        },
      },
    },
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => {
          notices.push(message(doc))
          return true
        }),
    loading: false,
    onOpenLead: (lead) => opened.push(lead),
  }
  harness.mount(client.ReviewView, props)
  const tree = harness.tree

  // Header: title, subtitle and the two-stage batch pass button.
  assert.ok(textOf(byTestId(tree, 'review-tab-review')).includes('待审核'))
  assert.ok(textOf(byTestId(tree, 'review-tab-push')).includes('1'))
  assert.ok(textOf(byTestId(tree, 'review-tab-sent')).includes('5'))
  const batchPass = byTestId(tree, 'batch-pass')
  assert.equal(textOf(batchPass), '批量通过（不自动发卡）')
  assert.equal(batchPass.props.disabled, false)
  assert.equal(findByTestId(tree, 'batch-reject').length, 0)
  assert.equal(findByTestId(tree, 'flow-select-all').length, 0)

  // Pipeline: collect is a non-clickable span; others are buttons with live counts.
  assert.equal(byTestId(tree, 'pipeline-collect').type, 'span')
  assert.equal(byTestId(tree, 'pipeline-collect').props['aria-disabled'], 'true')
  assert.equal(byTestId(tree, 'pipeline-collect').props.onClick, undefined)
  assert.ok(textOf(byTestId(tree, 'pipeline-collect')).includes('10'))
  assert.ok(textOf(byTestId(tree, 'pipeline-audit')).includes('2'))
  assert.ok(textOf(byTestId(tree, 'pipeline-unpushed')).includes('1'))
  assert.ok(textOf(byTestId(tree, 'pipeline-sent')).includes('0'))
  assert.ok(textOf(byTestId(tree, 'pipeline-contacted')).includes('1'))
  assert.ok(textOf(byTestId(tree, 'pipeline-archive')).includes('5'))
  assert.equal(byTestId(tree, 'pipeline-audit').props.className.includes('on'), true)

  // Filters: fixed 4 pack chips (no counts) + single 环节 chip; no classification/select-all.
  const reviewFilters = byTestId(tree, 'review-filters')
  assert.equal(findByTestId(tree, 'class-filter-seller_ad').length, 0)
  const packButtons = ['all', 'design', 'travel', 'aivideo'].map((key) => byTestId(tree, 'pack-filter-' + key))
  assert.ok(packButtons.every(Boolean))
  assert.deepEqual(packButtons.map((node) => textOf(node)), ['全部', '设计', '旅游', 'AI 视频'])
  assert.equal(packButtons[0].props['aria-pressed'], 'true')
  assert.equal(packButtons[0].props.className, 'on')
  assert.equal(packButtons[1].props['aria-pressed'], 'false')
  assert.equal(packButtons[1].props.className, '')
  assert.equal(textOf(byTestId(tree, 'review-filter-pending')), '待审核2')
  assert.ok(textOf(reviewFilters).includes('包'))
  assert.ok(textOf(reviewFilters).includes('环节'))
  assert.equal(textOf(reviewFilters).includes('分类'), false)

  // Rows: compact two-line rows — code, pack dot + short name, title, evidence-only summary, badge, next link.
  const rowA = byTestId(tree, 'flow-lead-DS-R1')
  assert.ok(rowA)
  assert.equal(rowA.props.className.includes('ds-flow-row-row'), true)
  assert.equal(findByType(rowA, 'input').length, 0)
  assert.equal(findByType(rowA, 'button').length, 1)
  const flowText = textOf(rowA)
  assert.ok(flowText.includes('DS-R1'))
  assert.ok(flowText.includes('设计'))
  assert.equal(textOf(byTestId(tree, 'flow-title-DS-R1')), '服装品牌招 AI 生图团队')
  assert.equal(textOf(byTestId(tree, 'flow-summary-DS-R1')), '品牌主动需求')
  assert.equal(textOf(byTestId(tree, 'flow-status-DS-R1')), '待审核')
  assert.equal(textOf(byTestId(tree, 'flow-next-DS-R1')), '审核')
  // Never fall back to raw text; never show classification enum labels.
  assert.equal(flowText.includes('RAW-TEXT-SHOULD-NOT-SHOW'), false)
  assert.equal(flowText.includes('想找服装出图团队'), false)
  assert.equal(flowText.includes('买家主动需求'), false)
  assert.ok(textOf(byTestId(tree, 'flow-lead-DS-R2')).includes('商家自我推广'))

  // Row click and next-step link both open the drawer; next-step stops propagation.
  rowA.props.onClick()
  assert.equal(opened.length, 1)
  assert.equal(opened[0].lead_code, 'DS-R1')
  let stopped = false
  byTestId(tree, 'flow-next-DS-R2').props.onClick({ stopPropagation: () => { stopped = true } })
  assert.equal(stopped, true)
  assert.equal(opened.length, 2)
  assert.equal(opened[1].lead_code, 'DS-R2')

  // Pack filter narrows rows but leaves pipeline/tab counts unchanged; empty state uses live copy.
  byTestId(tree, 'pack-filter-travel').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-R1').length, 0)
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-R2').length, 0)
  assert.equal(findByTestId(harness.tree, 'review-empty').length, 1)
  assert.ok(textOf(byTestId(harness.tree, 'review-empty')).includes('这一环节还没有线索'))
  assert.ok(textOf(byTestId(harness.tree, 'review-empty')).includes('这一批没有待审线索了。通过或拒绝后，线索会进入跟进或归档。'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-audit')).includes('2'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-push')).includes('1'))
  assert.equal(byTestId(harness.tree, 'batch-pass').props.disabled, true)
  byTestId(harness.tree, 'batch-pass').props.onClick()
  await flush(harness)
  assert.equal(fetches.filter((call) => call.method === 'POST').length, 0)
  await flush(harness)
  byTestId(harness.tree, 'pack-filter-all').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-R1').length, 1)

  // Batch pass: first click only arms (no POST); second click posts review pass for visible rows only.
  assert.equal(textOf(byTestId(harness.tree, 'batch-pass')), '批量通过（不自动发卡）')
  byTestId(harness.tree, 'batch-pass').props.onClick()
  await flush(harness)
  assert.equal(fetches.filter((call) => call.method === 'POST').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'batch-pass')).includes('确认通过 2 条'))
  byTestId(harness.tree, 'batch-pass').props.onClick()
  await flush(harness)
  await harness.settle(4)
  const posts = fetches.filter((call) => call.method === 'POST')
  assert.equal(posts.length, 2)
  assert.ok(posts.every((call) => call.path.startsWith('/deepsale/api/v1/leads/DS-R')))
  assert.ok(posts.every((call) => call.path.endsWith('/review')))
  const bodies = posts.map((call) => JSON.parse(call.body))
  assert.ok(bodies.every((body) => body.actor === 'human' && body.scope === 'review_only' && body.decision === 'pass'))
  assert.equal(JSON.stringify(bodies).includes('authorize'), false)
  assert.ok(notices.some((text) => text.includes('已批量通过 2 条')))
  assert.ok(notices.some((text) => text.includes('不会自动外发')))

  // Clicking 跟进中 tab resets to the first sub-filter (待推送).
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.equal(byTestId(harness.tree, 'review-tab-push').props['aria-selected'], 'true')
  assert.equal(byTestId(harness.tree, 'pipeline-unpushed').props.className.includes('on'), true)
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'unpushed')

  // Clicking 已结束 resets to the first sub-filter (已拒绝) and shows the machine-reject note.
  fetches.length = 0
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-panel').length, 1)
  assert.equal(byTestId(harness.tree, 'archive-filter-rejected').props.className, 'on')
  assert.equal(byTestId(harness.tree, 'archive-filter-rejected').props['aria-pressed'], 'true')
  assert.equal(findByTestId(harness.tree, 'archive-filter-all').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-rejected')).includes('3'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-B')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-C')).includes('0'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-D')).includes('1'))
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), '本页含 2 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。')
  assert.equal(textOf(byTestId(harness.tree, 'archive-empty')).includes('这一环节还没有线索'), true)
  assert.ok(textOf(byTestId(harness.tree, 'archive-empty')).includes('还没有归档的线索。拒绝，或回执 B/C/D 后会归档。'))
  assert.equal(fetches.some((call) => call.method !== 'GET'), false)
})

test('LeadsView live baseline rows stay compact: no batch checkboxes, honest title/summary fallbacks and row click', async () => {
  const calls = []
  const opened = []
  const harness = createHookHarness()
  const client = loadClient(leadsFetch(calls), harness.react)
  const props = leadsProps({ onOpenLead: (lead) => opened.push(lead) })
  harness.mount(client.LeadsView, props)
  await harness.settle(8)
  await flush(harness)

  // Legacy batch affordances are removed from the live layout.
  assert.equal(findByTestId(harness.tree, 'leads-select-all').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-batchbar').length, 0)
  assert.equal(findByTestId(harness.tree, 'lead-select-DS-A1').length, 0)

  // Live /leads rows without title/summary never promote the raw post body to title or summary.
  const row = byTestId(harness.tree, 'lead-row-DS-A1')
  assert.ok(row)
  assert.equal(textOf(byTestId(harness.tree, 'lead-title-DS-A1')), '（无标题）')
  assert.equal(textOf(byTestId(harness.tree, 'lead-summary-DS-A1')), '—')
  assert.equal(textOf(row).includes('想找杭州牙科种植'), false)
  assert.equal(textOf(harness.tree).includes('想找杭州牙科种植'), false)
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-DS-A1')), '待审核')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-DS-B2')), '已拒绝')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-DS-C3')), '未判定')
  assert.equal(textOf(byTestId(harness.tree, 'lead-date-DS-A1')), '2026-01-01')
  assert.equal(findByTestId(harness.tree, 'leads-pack-all').length, 1)
  assert.equal(findByTestId(harness.tree, 'leads-include-pending').length, 1)
  assert.equal(findByTestId(harness.tree, 'leads-include-rejected').length, 1)

  // Clicking the row opens the drawer for that lead; no POST/mutation is issued.
  byTestId(harness.tree, 'lead-row-DS-A1').props.onClick({ target: { closest: () => null } })
  assert.equal(opened.length, 1)
  assert.equal(opened[0].lead_code, 'DS-A1')
  assert.equal(calls.some((call) => call.init && call.init.method && call.init.method !== 'GET'), false)
})

function panelRouter(leads, options) {
  const state = { calls: [], leads: leads.slice(), workspace: 'agency/client_alpha', client: 'client_alpha' }
  const identity = () => ({ workspace: state.workspace, client: state.client })
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    state.calls.push({ path, method, body })
    const clean = String(path).split('?')[0]
    const endpoint = clean.startsWith('/deepsale/api/v1')
      ? clean.slice('/deepsale/api/v1'.length)
      : clean
    if (endpoint.startsWith('/leads/') && endpoint.endsWith('/review') && method === 'POST') {
      const code = decodeURIComponent(endpoint.slice('/leads/'.length, -'/review'.length))
      state.leads = state.leads.map((lead) =>
        lead.lead_code === code
          ? Object.assign({}, lead, {
              state: body.decision === 'pass' ? 'approved' : 'rejected_human',
              decision: body.decision === 'reject' ? { reason_text: body.reason_text || '' } : null,
            })
          : lead,
      )
      return responseOf(Object.assign({ ok: true, lead: state.leads.find((lead) => lead.lead_code === code) }, identity()))
    }
    if (endpoint === '/status') {
      return responseOf(
        Object.assign({}, identity(), {
          status: {
            funnel: Object.assign(
              {
                pending_review: state.leads.filter((lead) => lead.state === 'pending_review').length,
                pending_push: 0,
                rejected_human: state.leads.filter((lead) => lead.state === 'rejected_human').length,
                feedback: {},
              },
              (options && options.funnel) || {},
            ),
          },
        }),
      )
    }
    if (endpoint === '/packs') {
      return responseOf(
        Object.assign({}, identity(), {
          packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
        }),
      )
    }
    if (endpoint === '/runs') return responseOf(Object.assign({}, identity(), { runs: (options && options.runs) || [] }))
    if (endpoint === '/rejudge/queue') return responseOf(Object.assign({}, identity(), { queue: [], count: 0 }))
    if (endpoint === '/deliveries') {
      return responseOf(
        Object.assign({}, identity(), {
          items: (options && options.deliveries && options.deliveries.items) || [],
          targets: (options && options.deliveries && options.deliveries.targets) || [
            { id: 'simulated_local', label: '本地模拟出口' },
          ],
        }),
      )
    }
    if (endpoint === '/leads') {
      const query = {}
      const rawQuery = String(path).includes('?') ? String(path).split('?')[1] : ''
      rawQuery.split('&').forEach((pair) => {
        if (!pair) return
        const [key, value] = pair.split('=')
        query[decodeURIComponent(key || '')] = decodeURIComponent(value || '')
      })
      let leads = state.leads
      if (query.state) leads = leads.filter((lead) => lead.state === query.state)
      if (query.task_id) leads = leads.filter((lead) => String(lead.task_id || '') === query.task_id)
      return responseOf(
        Object.assign({}, identity(), {
          leads,
        }),
      )
    }
    if (endpoint === '/workspace') {
      return responseOf(
        Object.assign({}, identity(), {
          storage: { mode: 'agency', workspace: state.workspace, client: state.client, db_size_bytes: 4096 },
          paths: [],
          exports: [],
        }),
      )
    }
    if (endpoint === '/readiness') {
      return responseOf(
        Object.assign({}, identity(), {
          sources: [],
          risk: {},
          judge: { available: false, real_model_ready: false },
          sinks: [],
          real_integrations_ready: false,
        }),
      )
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }
  return { state, fetchImpl }
}

const REVIEW_LEAD = {
  lead_id: 11,
  lead_code: 'DS-PANEL-1',
  task_id: 'task-panel-1',
  content_revision: 'rev-panel-1',
  state: 'pending_review',
  platform: 'xiaohongshu',
  pack_name: 'design',
  pack_version: '1.0.0',
  city: '杭州',
  text: '想找靠谱牙科诊所',
  published_at: '2026-01-01T00:00:00+08:00',
  source_url: 'https://www.xiaohongshu.com/explore/abc?xsec_token=PANEL-TOKEN&xsec_source=pc_search',
  extended: {},
  claims: { claims: [], unknowns: [] },
}

async function openPanelDrawer(lead) {
  const router = panelRouter([lead])
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle()
  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle()
  byTestId(harness.tree, 'flow-lead-' + lead.lead_code).props.onClick()
  await harness.settle(3)
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 1)
  return { router, harness }
}

test('DeepSalePanel review reject posts human review_only payload with free-text reason and closes drawer', async () => {
  const { router, harness } = await openPanelDrawer(REVIEW_LEAD)
  const drawerText = textOf(byTestId(harness.tree, 'lead-drawer'))
  assert.equal(drawerText.includes('PANEL-TOKEN'), false)
  byTestId(harness.tree, 'review-reason-input').props.ref.current = { value: '  不想合作  ' }
  byTestId(harness.tree, 'review-reject').props.onClick()
  await harness.settle(16)
  const posts = router.state.calls.filter((call) => call.path.endsWith('/leads/DS-PANEL-1/review'))
  assert.equal(posts.length, 1)
  assert.equal(posts[0].method, 'POST')
  assert.deepEqual(posts[0].body, {
    actor: 'human',
    scope: 'review_only',
    decision: 'reject',
    task_id: 'task-panel-1',
    content_revision: 'rev-panel-1',
    reason_code: 'human_reject',
    reason_text: '不想合作',
  })
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 0)
  assert.match(textOf(byTestId(harness.tree, 'notice')), /已拒绝并记录人工拒因/)
})

test('DeepSalePanel review pass posts review_only without reject reason fields', async () => {
  const { router, harness } = await openPanelDrawer(REVIEW_LEAD)
  byTestId(harness.tree, 'review-pass').props.onClick()
  await harness.settle(16)
  const posts = router.state.calls.filter((call) => call.path.endsWith('/leads/DS-PANEL-1/review'))
  assert.equal(posts.length, 1)
  assert.deepEqual(posts[0].body, {
    actor: 'human',
    scope: 'review_only',
    decision: 'pass',
    task_id: 'task-panel-1',
    content_revision: 'rev-panel-1',
  })
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 0)
  assert.match(textOf(byTestId(harness.tree, 'notice')), /已通过/)
})

test('LeadDrawer approved lead exposes a real push-card entry that respects busy and hides once delivered or archived', () => {
  const approvedLead = {
    lead_id: 41,
    lead_code: 'DS-APP-PUSH',
    task_id: 'task-p',
    content_revision: 'rev-p',
    state: 'approved',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    text: '已通过但尚未推送的线索',
    delivery_count: 0,
    source_url: 'https://www.xiaohongshu.com/explore/p',
  }
  const calls = []
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  harness.mount(client.LeadDrawer, {
    lead: approvedLead,
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    busy: false,
    onClose: () => {},
    onGotoPush: (lead) => calls.push(lead),
  })
  const button = byTestId(harness.tree, 'drawer-goto-push-DS-APP-PUSH')
  assert.ok(button)
  assert.equal(button.props.type, 'button')
  assert.ok(textOf(button).includes('去推送执行卡'))
  assert.ok(button.props.className.includes('primary'))
  const drawerText = textOf(harness.tree)
  assert.ok(drawerText.includes('本地模拟不会真实外发'))
  assert.ok(drawerText.includes('绝不会自动推卡'))
  assert.equal(drawerText.includes('2C 阶段接入'), false)
  assert.equal(drawerText.includes('已推送 · 2C 阶段接入'), false)
  button.props.onClick()
  assert.equal(calls.length, 1)
  assert.equal(calls[0].lead_code, 'DS-APP-PUSH')

  // busy / switchingClient blocks the jump and the click is a no-op.
  const busyHarness = createHookHarness()
  const busyClient = loadClient(null, busyHarness.react)
  busyHarness.mount(busyClient.LeadDrawer, {
    lead: approvedLead,
    packs: [],
    busy: false,
    switchingClient: true,
    onClose: () => {},
    onGotoPush: () => calls.push('busy'),
  })
  const busyButton = byTestId(busyHarness.tree, 'drawer-goto-push-DS-APP-PUSH')
  assert.equal(busyButton.props.disabled, true)
  busyButton.props.onClick()
  assert.equal(calls.length, 1)

  // Already locally delivered -> no push entry; honest status + 2C note.
  const deliveredHarness = createHookHarness()
  const deliveredClient = loadClient(null, deliveredHarness.react)
  deliveredHarness.mount(deliveredClient.LeadDrawer, {
    lead: Object.assign({}, approvedLead, { delivery_count: 1 }),
    packs: [],
    busy: false,
    onClose: () => {},
    onGotoPush: () => calls.push('delivered'),
  })
  assert.equal(findByTestId(deliveredHarness.tree, 'drawer-goto-push-DS-APP-PUSH').length, 0)
  const deliveredText = textOf(deliveredHarness.tree)
  assert.ok(deliveredText.includes('已推送执行反馈卡，等待回执'))
  assert.ok(deliveredText.includes('本地模拟通道不会真实外发'))
  assert.equal(deliveredText.includes('2C 阶段接入'), false)

  // Feedback B -> archived badge, no push entry, honest note.
  const archivedHarness = createHookHarness()
  const archivedClient = loadClient(null, archivedHarness.react)
  archivedHarness.mount(archivedClient.LeadDrawer, {
    lead: Object.assign({}, approvedLead, { delivery_count: 1, feedback_code: 'B' }),
    packs: [],
    busy: false,
    onClose: () => {},
    onGotoPush: () => calls.push('archived'),
  })
  assert.equal(findByTestId(archivedHarness.tree, 'drawer-goto-push-DS-APP-PUSH').length, 0)
  const archivedText = textOf(archivedHarness.tree)
  assert.ok(archivedText.includes('已归档'))
  assert.ok(archivedText.includes('已记录回执：B 未联系'))
  assert.equal(archivedText.includes('2C 阶段接入'), false)
  assert.equal(archivedText.includes('去推送执行卡'), false)

  // Pending-review lead never shows the push entry.
  const pendingHarness = createHookHarness()
  const pendingClient = loadClient(null, pendingHarness.react)
  pendingHarness.mount(pendingClient.LeadDrawer, {
    lead: Object.assign({}, approvedLead, { state: 'pending_review' }),
    packs: [],
    busy: false,
    onClose: () => {},
    onReview: () => {},
    onGotoPush: () => calls.push('pending'),
  })
  assert.equal(findByTestId(pendingHarness.tree, 'drawer-goto-push-DS-APP-PUSH').length, 0)
})

test('DeepSalePanel approved drawer push entry jumps to the focused push card without any write request', async () => {
  const approvedLead = {
    lead_id: 51,
    lead_code: 'DS-APP-1',
    task_id: 'task-push',
    content_revision: 'rev-approve',
    state: 'approved',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    text: '已通过的线索样本',
    source_url: 'https://www.xiaohongshu.com/explore/app1',
    delivery_count: 0,
  }
  const items = [
    {
      lead_code: 'DS-APP-1',
      lead_id: 51,
      status: 'awaiting_authorize',
      content_revision: 'rev-approve',
      task_id: 'task-push',
      batch_id: 'batch-push',
      text: '已通过的线索样本',
      quote: '已通过的线索样本',
      source_url: 'https://www.xiaohongshu.com/explore/app1',
      target: '',
      simulated: true,
      real_outbound: false,
      can_authorize: true,
      can_execute: false,
      can_cancel: true,
    },
    {
      lead_code: 'DS-OTHER',
      lead_id: 52,
      status: 'awaiting_authorize',
      content_revision: 'rev-other',
      task_id: 'task-push',
      text: '另一条待推送样本',
      quote: '另一条待推送样本',
      source_url: 'https://www.xiaohongshu.com/explore/other',
      target: '',
      simulated: true,
      real_outbound: false,
      can_authorize: true,
      can_execute: false,
      can_cancel: true,
    },
  ]
  const router = panelRouter([approvedLead], {
    deliveries: { items, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
    funnel: { pending_review: 0, pending_push: 2, approved: 2, delivered_cards: 0, feedback: {} },
  })
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  // Open 线索库 to reach the approved lead, then open its drawer.
  byTestId(harness.tree, 'tab-leads').props.onClick()
  await harness.settle(12)
  await harness.settle(12)
  assert.equal(findByTestId(harness.tree, 'view-leads').length, 1)
  const openLeadRow = byTestId(harness.tree, 'lead-row-DS-APP-1')
  assert.ok(openLeadRow)
  openLeadRow.props.onClick()
  await harness.settle(4)
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 1)
  const gotoPush = byTestId(harness.tree, 'drawer-goto-push-DS-APP-1')
  assert.ok(gotoPush)
  gotoPush.props.onClick()
  await harness.settle(16)
  await harness.settle(12)
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 0)
  assert.equal(findByTestId(harness.tree, 'view-review').length, 1)
  assert.equal(byTestId(harness.tree, 'review-tab-push').props['aria-selected'], 'true')
  assert.equal(byTestId(harness.tree, 'pipeline-unpushed').props.className.includes('on'), true)
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'unpushed')
  assert.equal(byTestId(harness.tree, 'push-filter-unpushed').props.className, 'on')
  assert.equal(byTestId(harness.tree, 'push-filter-unpushed').props['aria-pressed'], 'true')
  assert.equal(byTestId(harness.tree, 'push-filter-sent').props['aria-pressed'], 'false')
  const focused = byTestId(harness.tree, 'push-DS-APP-1')
  assert.ok(focused)
  assert.equal(focused.props['data-focus'], 'true')
  assert.ok(focused.props.className.includes('ds-push-focus'))
  const other = byTestId(harness.tree, 'push-DS-OTHER')
  assert.equal(other.props['data-focus'], undefined)
  assert.equal(findByTestId(harness.tree, 'push-focus-missing').length, 0)
  assert.equal(
    router.state.calls.some((call) => call.method !== 'GET'),
    false,
  )
})

test('DeepSalePanel enriches live /deliveries missing display fields from approved /leads truth and never uses raw text', async () => {
  const rawBody = 'RAW-LIVE-BODY-SHOULD-NOT-BECOME-TITLE-OR-SUMMARY'
  const approvedLead = {
    lead_id: 61,
    lead_code: 'DS-ENRICH',
    task_id: 'task-enrich',
    content_revision: 'rev-enrich',
    state: 'approved',
    platform: 'xiaohongshu',
    pack_name: 'travel',
    pack_version: '1.0.0',
    title: '真实标题来自线索',
    analysis: { reason: '真实摘要来自证据句', evidence_quote: '证据句' },
    extended: {},
    text: rawBody,
    source_url: 'https://www.xiaohongshu.com/explore/enrich',
    created_at: '2026-12-20T08:00:00+08:00',
    delivery_count: 1,
  }
  const withTruthItem = {
    lead_code: 'DS-ENRICH',
    lead_id: 61,
    status: 'awaiting_authorize',
    content_revision: 'rev-enrich',
    task_id: 'task-enrich',
    batch_id: 'batch-enrich',
    text: rawBody,
    quote: rawBody,
    source_url: 'https://www.xiaohongshu.com/explore/enrich',
    target: '',
    simulated: true,
    real_outbound: false,
    can_authorize: true,
    can_execute: false,
    can_cancel: true,
  }
  const bareItem = {
    lead_code: 'DS-BARE',
    lead_id: 62,
    status: 'awaiting_authorize',
    content_revision: 'rev-bare',
    task_id: 'task-enrich',
    batch_id: 'batch-enrich',
    text: 'RAW-BARE-BODY',
    quote: 'RAW-BARE-BODY',
    source_url: 'https://www.xiaohongshu.com/explore/bare',
    target: '',
    simulated: true,
    real_outbound: false,
    can_authorize: true,
    can_execute: false,
    can_cancel: true,
  }
  const router = panelRouter([approvedLead], {
    deliveries: {
      items: [withTruthItem, bareItem],
      targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    },
    funnel: { pending_review: 0, pending_push: 2, approved: 1, delivered_cards: 0, feedback: {} },
  })
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  await harness.settle(12)
  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle(8)
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await harness.settle(8)

  // Live /deliveries lacked title/summary/pack; the approved /leads truth fills them in.
  assert.equal(textOf(byTestId(harness.tree, 'push-title-DS-ENRICH')), '真实标题来自线索')
  assert.equal(textOf(byTestId(harness.tree, 'push-summary-DS-ENRICH')), '真实摘要来自证据句')
  const rowText = textOf(byTestId(harness.tree, 'push-DS-ENRICH'))
  assert.equal(rowText.includes(rawBody), false)
  assert.ok(rowText.includes('旅游'))
  assert.ok(rowText.includes('待推送'))
  // Without any approved truth, title is 「（无标题）」 and summary is omitted — raw body never fills in.
  assert.equal(textOf(byTestId(harness.tree, 'push-title-DS-BARE')), '（无标题）')
  assert.equal(findByTestId(harness.tree, 'push-summary-DS-BARE').length, 0)
  assert.equal(textOf(harness.tree).includes('RAW-BARE-BODY'), false)
  assert.equal(textOf(harness.tree).includes(rawBody), false)

  // Drawer shows the same enriched title/summary; raw body stays in the folded original block only.
  const openBtn = byTestId(harness.tree, 'push-next-DS-ENRICH')
  assert.ok(openBtn)
  openBtn.props.onClick({ stopPropagation: () => {} })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-title-DS-ENRICH')), '真实标题来自线索')
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-summary-DS-ENRICH')), '真实摘要来自证据句')
  assert.equal(textOutsideDetails(harness.tree).includes(rawBody), false)
  const original = byTestId(harness.tree, 'push-original-DS-ENRICH')
  assert.ok(original)
  assert.notEqual(original.props.open, true)
  assert.ok(textOf(byTestId(harness.tree, 'push-original-text-DS-ENRICH')).includes(rawBody))
  assert.equal(router.state.calls.some((call) => call.method !== 'GET'), false)
})

test('DeepSalePanel renders ops-joined legacy delivery fields: real title, single-line summary and created time, never raw text head24', async () => {
  // Shape produced by plugin/src/node/ops.js deliveries join for the live preview
  // engine: legacy /deliveries items (text/quote/preview only) joined with
  // /leads rich fields. No approved /leads truth is supplied to the client here,
  // so the row can only render if the ops join fields are present and correct.
  const rawBody = 'HEAD24-RAWBODY-NEVER-SHOW-123' + '-TAIL-' + 'Y'.repeat(160)
  const rawHead = rawBody.slice(0, 24)
  const rawBody2 = 'HEAD24-BARE-RAW-NEVER-SHOW-456' + '-TAIL-' + 'Z'.repeat(160)
  const rawHead2 = rawBody2.slice(0, 24)
  const rawBodyB = 'HEAD24-FEEDBACK-RAW-NEVER-SHOW-789' + '-TAIL-' + 'W'.repeat(160)
  const rawHeadB = rawBodyB.slice(0, 24)
  const baseItem = {
    status: 'awaiting_authorize',
    task_id: 'task-join',
    batch_id: 'batch-join',
    platform: 'xiaohongshu',
    author_display: '合成作者',
    target: '',
    simulated: true,
    real_outbound: false,
    can_authorize: true,
    can_execute: false,
    can_cancel: true,
  }
  const joinedItems = [
    Object.assign({}, baseItem, {
      lead_code: 'DS-JOIN-1',
      lead_id: 71,
      content_revision: 'rev-join-1',
      title: '真实入库标题',
      summary: '单行证据摘要',
      analysis: { reason: '证据理由一', evidence_quote: '证据句' },
      extended: { title: '真实入库标题' },
      claims: { claims: [] },
      created_at: '2026-12-20T08:00:00+08:00',
      pack: { name: 'travel', version: '1.0.0' },
      pack_name: 'travel',
      pack_version: '1.0.0',
      text: rawBody,
      quote: rawBody,
      preview: { text: rawBody },
    }),
    Object.assign({}, baseItem, {
      lead_code: 'DS-JOIN-2',
      lead_id: 72,
      content_revision: 'rev-join-2',
      title: '',
      summary: '',
      analysis: {},
      extended: {},
      claims: { claims: [] },
      created_at: '2026-12-21T09:30:00+08:00',
      pack: null,
      pack_name: null,
      pack_version: null,
      text: rawBody2,
      quote: rawBody2,
      preview: { text: rawBody2 },
    }),
    Object.assign({}, baseItem, {
      lead_code: 'DS-JOIN-B',
      lead_id: 73,
      content_revision: 'rev-join-3',
      status: 'delivered',
      delivery_ref: 'delivery-join-b',
      feedback: { reply: 'B', state: 'not_contacted' },
      title: '回执B真实标题',
      summary: '回执B单行摘要',
      analysis: { reason: '回执B理由' },
      extended: {},
      claims: { claims: [] },
      created_at: '2026-12-22T10:00:00+08:00',
      pack: { name: 'design', version: '1.0.0' },
      pack_name: 'design',
      pack_version: '1.0.0',
      text: rawBodyB,
      quote: rawBodyB,
      preview: { text: rawBodyB },
    }),
  ]
  const router = panelRouter([], {
    deliveries: {
      items: joinedItems,
      delivery_join: { applied: true, source: '/api/v1/leads?limit=500', enriched: 3, unmatched: 0, degraded: false },
      targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    },
    funnel: {
      pending_review: 0,
      pending_push: 2,
      approved: 1,
      delivered_cards: 1,
      feedback: { A: 0, B: 1, C: 0, D: 0, pending_feedback: 0 },
    },
  })
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  await harness.settle(12)
  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle(8)
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await harness.settle(8)

  // Push row: real title + single-line summary from the ops join; raw head24 never appears.
  assert.equal(textOf(byTestId(harness.tree, 'push-title-DS-JOIN-1')), '真实入库标题')
  assert.equal(textOf(byTestId(harness.tree, 'push-summary-DS-JOIN-1')), '单行证据摘要')
  assert.equal(textOf(byTestId(harness.tree, 'push-summary-DS-JOIN-1')).includes('\n'), false)
  const rowText1 = textOf(byTestId(harness.tree, 'push-DS-JOIN-1'))
  assert.equal(rowText1.includes(rawHead), false)
  assert.equal(rowText1.includes(rawBody), false)
  assert.ok(rowText1.includes('旅游'))
  // Missing truth fields stay honest: no raw title/summary fallback.
  assert.equal(textOf(byTestId(harness.tree, 'push-title-DS-JOIN-2')), '（无标题）')
  assert.equal(findByTestId(harness.tree, 'push-summary-DS-JOIN-2').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'push-DS-JOIN-2')).includes(rawHead2), false)

  // Push drawer: 原帖摘要 + 入库时间 use real joined fields; raw text stays folded.
  byTestId(harness.tree, 'push-next-DS-JOIN-1').props.onClick({ stopPropagation: () => {} })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-title-DS-JOIN-1')), '真实入库标题')
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-summary-DS-JOIN-1')), '单行证据摘要')
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-created-DS-JOIN-1')), '2026-12-20 08:00')
  const drawerText1 = textOutsideDetails(byTestId(harness.tree, 'push-drawer'))
  assert.equal(drawerText1.includes(rawHead), false)
  assert.equal(drawerText1.includes(rawBody), false)
  const original1 = byTestId(harness.tree, 'push-original-text-DS-JOIN-1')
  assert.ok(original1)
  assert.ok(textOf(original1).includes(rawBody))
  byTestId(harness.tree, 'push-drawer-close').props.onClick()
  await flush(harness)

  byTestId(harness.tree, 'push-next-DS-JOIN-2').props.onClick({ stopPropagation: () => {} })
  await flush(harness)
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-title-DS-JOIN-2')), '（无标题）')
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-summary-DS-JOIN-2')), '—')
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-created-DS-JOIN-2')), '2026-12-21 09:30')
  assert.equal(textOutsideDetails(byTestId(harness.tree, 'push-drawer')).includes(rawHead2), false)
  byTestId(harness.tree, 'push-drawer-close').props.onClick()
  await flush(harness)

  // Feedback B archive row also uses the joined title/summary and never raw text.
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await harness.settle(8)
  byTestId(harness.tree, 'archive-filter-B').props.onClick()
  await flush(harness)
  await harness.settle(4)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-JOIN-B').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'archive-title-DS-JOIN-B')), '回执B真实标题')
  assert.equal(textOf(byTestId(harness.tree, 'archive-summary-DS-JOIN-B')), '回执B单行摘要')
  assert.equal(textOf(byTestId(harness.tree, 'archive-lead-DS-JOIN-B')).includes(rawHeadB), false)
  assert.equal(router.state.calls.some((call) => call.method !== 'GET'), false)
})

test('Every rendered button has readable text or an aria-label and the query-plan preview stays visibly labelled', () => {
  const client = loadClient()
  const buttons = []
  const walkAllButtons = (node) => {
    if (node === null || node === undefined || typeof node !== 'object') return
    if (Array.isArray(node)) {
      node.forEach(walkAllButtons)
      return
    }
    if (node.type === 'button') buttons.push(node)
    ;(node.children || []).forEach(walkAllButtons)
  }
  const props = {
    data: {
      workspace: {
        storage: { mode: 'self-hosted', workspace: 'self-hosted/default', client: 'default', db_size_bytes: 4096 },
        paths: [],
        exports: [],
      },
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      readiness: { sources: [], risk: {}, judge: { available: true }, sinks: [] },
      status: { status: { funnel: { total_leads: 2 } } },
    },
    busy: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  }
  const expandFunctions = (node) => {
    if (node === null || node === undefined || typeof node !== 'object') return node
    if (Array.isArray(node)) return node.map(expandFunctions)
    if (typeof node.type === 'function') return expandFunctions(node.type(node.props || {}))
    return {
      type: node.type,
      props: node.props || {},
      children: (node.children || []).map(expandFunctions).filter((child) => child !== null && child !== undefined && child !== false),
    }
  }
  const tree = expandFunctions(client.InsightsView(props))
  walkAllButtons(tree)
  assert.ok(buttons.length > 0)
  for (const button of buttons) {
    const label = textOf(button).trim() || String(button.props['aria-label'] || '').trim()
    assert.ok(label, 'button without visible text or aria-label: ' + JSON.stringify(button.props))
    assert.equal(button.props.type, 'button')
  }
  const preview = byTestId(tree, 'query-plan-preview')
  assert.ok(preview)
  assert.equal(textOf(preview).trim(), '预览调词计划')
  assert.ok(preview.props.className.includes('btn'))
  assert.equal(preview.props['aria-label'], '预览调词计划')
  // P-14: advanced fold (risk diagnostics + query-plan tuning) is collapsed by default
  // and stays keyboard-expandable via native <details><summary>.
  const details = findByType(tree, 'details')
  const advanced = details.find((node) => textOf(node).includes('关键词调词与拒因对账'))
  assert.ok(advanced)
  assert.equal(advanced.props.open, undefined)
  assert.ok(findByType(advanced, 'summary').some((node) => textOf(node).includes('关键词调词与拒因对账')))
})

test('Every interactive button across the primary views has visible text or aria-label, type=button and a handler', async () => {
  const leadBase = {
    content_revision: 'rev-nav',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    city: '杭州',
    text: '想找靠谱牙科诊所',
    published_at: '2026-01-01T00:00:00+08:00',
    source_url: 'https://www.xiaohongshu.com/explore/nav',
    extended: {},
    claims: { claims: [], unknowns: [] },
  }
  const leads = [
    Object.assign({}, leadBase, { lead_id: 1, lead_code: 'DS-NAV-P', task_id: 'task-nav', state: 'pending_review' }),
    Object.assign({}, leadBase, { lead_id: 2, lead_code: 'DS-NAV-R', task_id: 'task-nav', state: 'rejected_human', decision: { reason_text: '同行广告' } }),
  ]
  const delivery = {
    lead_code: 'DS-NAV-A',
    lead_id: 3,
    content_revision: 'rev-nav',
    task_id: 'task-nav',
    platform: 'xiaohongshu',
    source_url: 'https://www.xiaohongshu.com/explore/nav',
    simulated: true,
    real_outbound: false,
    can_authorize: true,
    can_execute: false,
    can_cancel: false,
    can_feedback: false,
    status: 'awaiting_authorize',
    text: '已通过待推送线索',
    quote: '已通过待推送线索',
    feedback: null,
  }
  const router = panelRouter(leads, {
    deliveries: { items: [delivery], targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
    funnel: { pending_push: 1, approved: 1, delivered_cards: 0, rejected_human: 1, feedback: {} },
  })
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle()
  const audit = (label) => {
    const buttons = findByType(harness.tree, 'button')
    assert.ok(buttons.length > 0, label + ' rendered no buttons')
    for (const button of buttons) {
      const text = textOf(button).trim()
      const aria = String(button.props['aria-label'] || '').trim()
      assert.ok(text || aria, label + ' has unlabeled button: ' + JSON.stringify(button.props))
      assert.equal(button.props.type, 'button', label + ' has a button without type=button')
      const className = String(button.props.className || '').trim()
      const styledByState =
        button.props.role === 'tab' ||
        button.props['aria-pressed'] !== undefined ||
        /\bpstep\b/.test(className)
      assert.ok(className || styledByState, label + ' has an unstyled native button: ' + JSON.stringify(button.props) + ' ' + text)
      if (button.props.disabled !== true) {
        assert.equal(typeof button.props.onClick, 'function', label + ' has an enabled button without onClick: ' + JSON.stringify(button.props) + ' ' + text)
      }
    }
  }
  for (const id of ['tasks', 'leads', 'dashboard', 'insights']) {
    byTestId(harness.tree, 'tab-' + id).props.onClick()
    await harness.settle()
    audit(id)
  }
  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle()
  audit('review:tab-review')
  byTestId(harness.tree, 'flow-lead-DS-NAV-P').props.onClick()
  await harness.settle(3)
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 1)
  audit('review:drawer')
  byTestId(harness.tree, 'lead-drawer-close').props.onClick()
  await harness.settle(3)
  for (const id of ['push', 'sent']) {
    byTestId(harness.tree, 'review-tab-' + id).props.onClick()
    await harness.settle(3)
    audit('review:tab-' + id)
  }
  assert.equal(router.state.calls.some((call) => call.method !== 'GET'), false)
})

test('responseScopeMatches validates every document in batch arrays and nested payloads', () => {
  const client = loadClient()
  const scope = 'agency/client_alpha::client_alpha'
  const own = { workspace: 'agency/client_alpha', client: 'client_alpha', ok: true }
  const foreign = { workspace: 'agency/client_beta', client: 'client_beta', ok: true }
  const unscoped = { ok: true }
  assert.equal(client.responseScopeMatches(scope, own), true)
  assert.equal(client.responseScopeMatches(scope, foreign), false)
  assert.equal(client.responseScopeMatches(scope, unscoped), true)
  assert.equal(client.responseScopeMatches(scope, [own, unscoped]), true)
  assert.equal(client.responseScopeMatches(scope, [own, foreign]), false)
  assert.equal(client.responseScopeMatches(scope, [[own], [foreign]]), false)
  assert.equal(client.responseScopeMatches(scope, []), true)
  assert.equal(client.responseScopeMatches(scope, null), true)
  assert.equal(client.responseScopeMatches('', foreign), true)
})

test('Batch confirmation timers are cleared on unmount for ReviewView', async () => {
  let nextTimerId = 0
  const timers = new Map()
  const cleared = []
  const fakeSetTimeout = (fn, ms) => {
    const id = ++nextTimerId
    timers.set(id, { fn, ms })
    return id
  }
  const fakeClearTimeout = (id) => {
    cleared.push(id)
    timers.delete(id)
  }
  const extras = { setTimeout: fakeSetTimeout, clearTimeout: fakeClearTimeout }
  const lead = {
    lead_id: 71,
    lead_code: 'DS-TIMER',
    task_id: 'task-timer',
    content_revision: 'rev-timer',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '批量确认计时器清理',
    text: '想找 AI 生图团队',
    analysis: { classification: 'buyer_active', task_match: true, worth_following: true, confidence: 0.8 },
  }
  const reviewHarness = createHookHarness()
  const reviewClient = loadClient(
    () => responseOf({ ok: true, lead: { lead_code: 'DS-TIMER', state: 'approved' } }),
    reviewHarness.react,
    extras,
  )
  reviewHarness.mount(reviewClient.ReviewView, {
    data: {
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      queue: { queue: [], count: 0 },
      leadsPending: [lead],
      deliveries: { items: [], targets: [] },
      status: { status: { funnel: { pending_review: 1 } } },
    },
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: (operation) => Promise.resolve().then(operation),
    onOpenLead: () => {},
  })
  byTestId(reviewHarness.tree, 'batch-pass').props.onClick()
  await flush(reviewHarness)
  assert.equal(timers.size, 1)
  assert.equal(timers.values().next().value.ms, 6000)
  reviewHarness.mount(() => null, {})
  assert.equal(timers.size, 0)
  assert.equal(cleared.length, 1)
})

const LEADS_DATA = [
  {
    lead_id: 1,
    lead_code: 'DS-A1',
    task_id: 'task-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    text: '想找杭州牙科种植',
    city: '杭州',
    published_at: '2026-01-01T00:00:00+08:00',
    source_url: 'https://www.xiaohongshu.com/explore/a?xsec_token=TOK-A&xsec_source=pc_search',
  },
  {
    lead_id: 2,
    lead_code: 'DS-B2',
    task_id: 'task-2',
    state: 'rejected_human',
    platform: 'boss_zhipin',
    pack_name: 'travel',
    pack_version: '1.0.0',
    text: '同行广告内容',
    city: '上海',
    decision: { reason_text: '同行广告' },
    source_url: 'javascript:alert(1)',
  },
  {
    lead_id: 3,
    lead_code: 'DS-C3',
    task_id: 'task-1',
    state: 'unresolved',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    text: '旅游线路报价',
    city: '成都',
    source_url: '',
  },
]

function leadsProps(overrides) {
  return Object.assign(
    {
      data: {
        packs: [
          { name: 'design', version: '1.0.0', display_name: '设计' },
          { name: 'travel', version: '1.0.0', display_name: '旅行' },
        ],
        runs: [
          { run_id: 'run-1', task_id: 'task-1', pack: { name: 'design', version: '1.0.0' }, status: 'completed', conditions: { goal: '找杭州口腔诊所客户' } },
          { run_id: 'run-2', task_id: 'task-2', pack: { name: 'travel', version: '1.0.0' }, status: 'completed', conditions: { goal: '找旅行社合作' } },
        ],
        leads: LEADS_DATA,
      },
      busy: false,
      act: (operation, message) =>
        Promise.resolve()
          .then(operation)
          .then((doc) => {
            if (typeof message === 'function') message(doc)
            return doc
          }),
      loading: false,
      nonce: 0,
      setNotice: () => {},
      scopeKey: 'agency/client_alpha::client_alpha',
      onOpenLead: () => {},
    },
    overrides || {},
  )
}

function leadsFetch(calls, options) {
  const opts = options || {}
  const sourceLeads = Array.isArray(opts.leads) ? opts.leads : LEADS_DATA
  const identity = { workspace: 'agency/client_alpha', client: 'client_alpha' }
  const epochOf = (lead) => {
    const raw = String((lead && (lead.created_at || lead.published_at)) || '')
    const parsed = raw ? Date.parse(raw) : NaN
    return isFinite(parsed) ? parsed : 0
  }
  const funnelFor = (list) => {
    const funnel = {
      total_leads: list.length,
      pending_review: 0,
      needs_rejudge: 0,
      unresolved: 0,
      rejected_auto: 0,
      rejected_human: 0,
      approved: 0,
      delivered_cards: 0,
      pending_push: 0,
      feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 },
    }
    list.forEach((lead) => {
      const state = String((lead && lead.state) || '')
      if (state === 'pending_review') funnel.pending_review += 1
      else if (state === 'needs_rejudge') funnel.needs_rejudge += 1
      else if (state === 'unresolved' || state === 'decided_other') funnel.unresolved += 1
      else if (state === 'rejected_auto') funnel.rejected_auto += 1
      else if (state === 'rejected_human') funnel.rejected_human += 1
      else if (state === 'approved') funnel.approved += 1
      const code = String((lead && lead.feedback_code) || '').toUpperCase()
      if (code === 'A' || code === 'B' || code === 'C' || code === 'D') funnel.feedback[code] += 1
    })
    return funnel
  }
  return (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ path, init, url })
    if (url.pathname === '/deepsale/api/v1/runs') {
      return responseOf(Object.assign({}, identity, { ok: true, runs: Array.isArray(opts.runs) ? opts.runs : [] }))
    }
    if (url.pathname === '/deepsale/api/v1/status') {
      const wantRan = url.searchParams.get('scope') === 'ran'
      const ranSupported = opts.ranSupported !== false
      if (wantRan && opts.ranFail) {
        return responseOf({ ok: false, error: 'engine down' }, 502)
      }
      const ranLeads = opts.ranLeads !== undefined ? opts.ranLeads : sourceLeads
      const body = {
        ok: true,
        workspace: identity.workspace,
        client: identity.client,
        status: { funnel: funnelFor(wantRan && ranSupported ? ranLeads : sourceLeads) },
      }
      if (wantRan && ranSupported) body.scope = 'ran'
      // 当前 DSH 预览引擎（基线）忽略 ?scope=ran：返回全量且不带 scope 字段。
      return responseOf(body)
    }
    if (url.pathname === '/deepsale/api/v1/leads') {
      if (opts.foreign) {
        return responseOf({
          ok: true,
          workspace: 'agency/client_beta',
          client: 'client_beta',
          leads: [Object.assign({}, LEADS_DATA[0], { lead_code: 'DS-FOREIGN', text: 'FOREIGN-CLIENT-LEAK' })],
        })
      }
      const state = url.searchParams.get('state') || ''
      const task = url.searchParams.get('task_id') || ''
      const pack = url.searchParams.get('pack') || ''
      const scopeRan = url.searchParams.get('scope') === 'ran' && opts.ranSupported !== false
      const base = scopeRan && opts.ranLeads !== undefined ? opts.ranLeads : sourceLeads
      const serverRows = base.filter((lead) => {
        if (state && lead.state !== state) return false
        if (task && String(lead.task_id || '') !== task) return false
        if (pack && lead.pack_name + '@' + lead.pack_version !== pack && lead.pack_name !== pack) return false
        return true
      })
      const libraryMode = url.searchParams.get('library') === '1' && opts.library === true
      if (libraryMode) {
        const includePending = url.searchParams.get('include_pending') !== '0'
        const includeRejected = url.searchParams.get('include_rejected') !== '0'
        const counts = {
          pending_review: 0,
          needs_rejudge: 0,
          unresolved: 0,
          rejected_auto: 0,
          approved: 0,
          rejected_human: 0,
          feedback: { A: 0, B: 0, C: 0, D: 0 },
          deal: 0,
        }
        const packCounts = { all: base.length, design: 0, travel: 0, aivideo: 0, other: 0 }
        base.forEach((lead) => {
          const key = String(lead.pack_name || (lead.pack && lead.pack.name) || '')
          if (key === 'design' || key === 'travel' || key === 'aivideo') packCounts[key] += 1
          else packCounts.other += 1
          const leadState = String(lead.state || 'pending_review')
          if (leadState in counts) counts[leadState] += 1
          const code = String(lead.feedback_code || '').toUpperCase()
          if (code === 'A' || code === 'B' || code === 'C' || code === 'D') {
            counts.feedback[code] += 1
            if (code === 'D') counts.deal += 1
          }
        })
        const filtered = serverRows
          .filter((lead) => {
            const leadState = String(lead.state || 'pending_review')
            if (!includePending && leadState === 'pending_review') return false
            if (!includeRejected && (leadState === 'rejected_human' || leadState === 'rejected_auto')) return false
            return true
          })
          .slice()
          .sort((a, b) => epochOf(b) - epochOf(a) || Number(b.lead_id || 0) - Number(a.lead_id || 0))
        const offset = Math.max(0, Number(url.searchParams.get('offset') || 0))
        const cap = Number(opts.libraryCap || 500)
        const limit = Math.max(1, Math.min(cap, Number(url.searchParams.get('limit') || 200)))
        const page = filtered.slice(offset, offset + limit)
        return responseOf(
          Object.assign({}, identity, {
            ok: true,
            scope: scopeRan ? 'ran' : 'all',
            leads: page,
            library: {
              total: filtered.length,
              library_total: base.length,
              offset,
              limit,
              has_more: offset + page.length < filtered.length,
              counts,
              pack_counts: packCounts,
            },
          }),
        )
      }
      const limit = Math.max(1, Math.min(500, Number(url.searchParams.get('limit') || 500)))
      return responseOf(Object.assign({}, identity, { ok: true, leads: serverRows.slice(0, limit) }))
    }
    if (url.pathname === '/deepsale/api/v1/export') {
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        exports: [
          {
            relative_path: 'exports/leads-test.csv',
            rows: 2,
            path: PRIVATE_CSV,
          },
        ],
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
}
const LIBRARY_LEADS = [
  {
    lead_id: 101,
    lead_code: 'LIB-A',
    task_id: 'task-1',
    state: 'pending_review',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '杭州口腔诊所装修设计',
    summary: '新店开业需要牙科空间设计',
    author_display: '牙科张医生',
    created_at: '2026-12-20T08:00:00+08:00',
    text: 'RAW-BODY-DO-NOT-SHOW 杭州口腔诊所装修设计全文',
  },
  {
    lead_id: 102,
    lead_code: 'LIB-B',
    task_id: 'task-2',
    state: 'rejected_human',
    pack_name: 'travel',
    pack_version: '1.0.0',
    title: '旅行社合作推广',
    summary: '',
    analysis: { reason: '同行广告', evidence_quote: '我们也是做旅游的' },
    decision: { reason_text: '同行广告' },
    author_display: '旅行小王',
    created_at: '2026-12-18T09:30:00+08:00',
    text: 'RAW-BODY-B',
  },
  {
    lead_id: 103,
    lead_code: 'LIB-C',
    task_id: 'task-1',
    state: 'approved',
    pack_name: 'aivideo',
    pack_version: '1.0.0',
    title: 'AI 视频剪辑需求',
    summary: '需要做产品短视频',
    feedback_code: 'D',
    delivery_count: 1,
    author_display: '视频李',
    created_at: '2026-12-15T10:00:00+08:00',
    text: 'RAW-BODY-C',
  },
  {
    lead_id: 104,
    lead_code: '',
    state: 'approved',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '',
    summary: '',
    text: 'RAW-BODY-D',
  },
  {
    lead_id: 105,
    lead_code: 'LIB-E',
    task_id: 'task-1',
    state: 'rejected_auto',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '自动拒绝线索',
    summary: '命中排除词',
    reject_reason: { code: 'semantic_classification:noise' },
    created_at: '2026-12-10T10:00:00+08:00',
    text: 'RAW-BODY-E',
  },
]

const LIBRARY_PACKS = [
  { name: 'design', version: '1.0.0', display_name: '设计' },
  { name: 'travel', version: '1.0.0', display_name: '旅行' },
  { name: 'aivideo', version: '1.0.0', display_name: 'AI 视频' },
]

function makeManyLeads(count, packName) {
  const rows = []
  for (let index = 1; index <= count; index += 1) {
    rows.push({
      lead_id: index,
      lead_code: 'MANY-' + String(index).padStart(3, '0'),
      state: 'approved',
      pack_name: packName || 'design',
      pack_version: '1.0.0',
      title: '线索标题 ' + index,
      summary: '摘要内容 ' + index,
      created_at: new Date(Date.UTC(2026, 0, 1) + index * 60000).toISOString(),
      text: 'RAW-BODY-' + index,
    })
  }
  return rows
}

function makeLibraryLeads(count) {
  const rows = []
  for (let index = 1; index <= count; index += 1) {
    const pack = index % 3 === 0 ? 'design' : index % 3 === 1 ? 'travel' : 'aivideo'
    const row = {
      lead_id: index,
      lead_code: 'LIB-' + String(index).padStart(3, '0'),
      state: 'approved',
      pack_name: pack,
      pack_version: '1.0.0',
      title: '线索 ' + index,
      summary: '摘要 ' + index,
      created_at: new Date(Date.UTC(2026, 5, 1) + index * 60000).toISOString(),
      text: 'RAW-LIB-' + index,
    }
    if (index === 1) row.state = 'pending_review'
    if (index % 10 === 0) row.feedback_code = 'D'
    rows.push(row)
  }
  return rows
}

function visibleLeadRowIds(tree) {
  return findByType(tree, 'tr')
    .filter((row) => String((row.props && row.props['data-testid']) || '').startsWith('lead-row-'))
    .map((row) => row.props['data-testid'])
}

test('LeadsView compact library: 6-column rows, focusbar, pack chips, include checks, search, export and row drawer', async () => {
  const calls = []
  const copied = []
  const opened = []
  const harness = createHookHarness()
  const client = loadClient(leadsFetch(calls, { leads: LIBRARY_LEADS }), harness.react, {
    navigator: {
      clipboard: {
        writeText: (value) => {
          copied.push(value)
          return Promise.resolve()
        },
      },
    },
  })
  const props = leadsProps({
    data: { packs: LIBRARY_PACKS, runs: [], leads: LIBRARY_LEADS },
    onOpenLead: (lead) => opened.push(lead),
  })
  harness.mount(client.LeadsView, props)
  await harness.settle(8)
  await flush(harness)

  // First reads /status, then the read-only library request with include flags.
  assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/status').length, 1)
  const leadCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(leadCalls.length, 1)
  const firstQuery = leadCalls[0].url.searchParams
  assert.equal(firstQuery.get('library'), '1')
  assert.equal(firstQuery.get('limit'), '500')
  assert.equal(firstQuery.get('offset'), '0')
  assert.equal(firstQuery.get('include_pending'), '1')
  assert.equal(firstQuery.get('include_rejected'), '1')
  assert.equal(firstQuery.get('pack'), null)
  assert.equal(firstQuery.get('scope'), null)

  // Focusbar shows all-history truth from /status funnel.
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')

  // Six compact columns; legacy batch checkboxes/select-all/state/task selects are gone.
  assert.deepEqual(findByType(harness.tree, 'th').map((node) => textOf(node)), [
    '编号',
    '包',
    '平台',
    '标题',
    '摘要',
    '状态',
    '入库时间',
  ])
  assert.equal(findByTestId(harness.tree, 'leads-select-all').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-batchbar').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-state-filter').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-task-filter').length, 0)

  // Rows are sorted newest first; unknown title/date/code use honest fallbacks.
  assert.deepEqual(visibleLeadRowIds(harness.tree), [
    'lead-row-LIB-A',
    'lead-row-LIB-B',
    'lead-row-LIB-C',
    'lead-row-LIB-E',
    'lead-row-',
  ])
  assert.equal(textOf(byTestId(harness.tree, 'lead-title-LIB-A')), '杭州口腔诊所装修设计')
  assert.equal(textOf(byTestId(harness.tree, 'lead-summary-LIB-A')), '新店开业需要牙科空间设计')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-LIB-A')), '待审核')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-LIB-B')), '已拒绝')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-LIB-C')), '已成单')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-LIB-E')), '已拒绝')
  assert.equal(textOf(byTestId(harness.tree, 'lead-date-LIB-A')), '2026-12-20')
  assert.equal(byTestId(harness.tree, 'lead-date-LIB-A').props.title, '入库 2026-12-20 08:00')
  assert.equal(textOf(byTestId(harness.tree, 'lead-nocode-104')), '无编号')
  assert.equal(textOf(byTestId(harness.tree, 'lead-title-')), '（无标题）')
  assert.equal(textOf(byTestId(harness.tree, 'lead-date-')), '—')
  assert.equal(byTestId(harness.tree, 'lead-date-').props.title, '入库时间未知')
  assert.equal(textOf(byTestId(harness.tree, 'lead-state-')), '待推送')
  // Summary falls back to analysis reason; raw post body never leaks.
  assert.equal(textOf(byTestId(harness.tree, 'lead-summary-LIB-B')), '同行广告')
  assert.equal(textOf(harness.tree).includes('RAW-BODY'), false)
  assert.equal(textOf(harness.tree).includes('非买家需求'), false)

  // Pack chips carry counts, selected one is pressed; include checkboxes present.
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-all')).includes('全部'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-all')).includes('5'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-design')).includes('3'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-travel')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-aivideo')).includes('1'))
  assert.equal(byTestId(harness.tree, 'leads-pack-all').props['aria-pressed'], 'true')
  assert.equal(byTestId(harness.tree, 'leads-include-pending').props.checked, true)
  assert.equal(byTestId(harness.tree, 'leads-include-rejected').props.checked, true)
  assert.ok(textOf(harness.tree).includes('含待审核'))
  assert.ok(textOf(harness.tree).includes('含审核拒绝'))

  // Summary strip.
  const summaryText = textOf(byTestId(harness.tree, 'leads-summary'))
  assert.ok(summaryText.includes('库内 5 条'))
  assert.ok(summaryText.includes('当前筛选 5 条'))
  assert.ok(summaryText.includes('待审核 1 条'))
  assert.ok(summaryText.includes('已成单 1 条'))
  assert.equal(findByTestId(harness.tree, 'leads-displayed').length, 0)

  // Local search: title/code/summary/author/human reject label, never raw text or enum codes.
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '牙科' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 0)
  assert.match(textOf(byTestId(harness.tree, 'leads-search-scope')), /已载入的 5 条/)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: 'LIB-B' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 0)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '同行广告' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 1)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '旅行小王' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 1)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '噪声' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-E').length, 1)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: 'buyer_active' } })
  await flush(harness)
  assert.ok(textOf(byTestId(harness.tree, 'leads-empty')).includes('没有匹配搜索词的线索'))
  assert.equal(byTestId(harness.tree, 'leads-search-input').props.value, 'buyer_active')
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: 'RAW-BODY' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'leads-empty').length, 1)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '' } })
  await flush(harness)
  assert.equal(visibleLeadRowIds(harness.tree).length, 5)

  // Include checks re-request with params and also filter loaded rows locally.
  const beforeCheck = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').length
  byTestId(harness.tree, 'leads-include-pending').props.onChange({ target: { checked: false } })
  await flush(harness)
  const pendingCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(pendingCalls.length, beforeCheck + 1)
  assert.equal(pendingCalls[pendingCalls.length - 1].url.searchParams.get('include_pending'), '0')
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 0)
  byTestId(harness.tree, 'leads-include-pending').props.onChange({ target: { checked: true } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 1)
  byTestId(harness.tree, 'leads-include-rejected').props.onChange({ target: { checked: false } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 0)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-E').length, 0)
  byTestId(harness.tree, 'leads-include-rejected').props.onChange({ target: { checked: true } })
  await flush(harness)

  // Pack filter button requests the pack and filters rows.
  byTestId(harness.tree, 'leads-pack-travel').props.onClick()
  await flush(harness)
  const packCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(packCall.url.searchParams.get('pack'), 'travel')
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 0)
  assert.equal(byTestId(harness.tree, 'leads-pack-travel').props['aria-pressed'], 'true')
  byTestId(harness.tree, 'leads-pack-all').props.onClick()
  await flush(harness)

  // Whole row opens drawer via click / Enter; clicks on inner controls are ignored.
  byTestId(harness.tree, 'lead-row-LIB-A').props.onClick({ target: { closest: () => null }, currentTarget: {} })
  assert.equal(opened.length, 1)
  assert.equal(opened[0].lead_code, 'LIB-A')
  const enterTarget = {}
  byTestId(harness.tree, 'lead-row-LIB-B').props.onKeyDown({
    key: 'Enter',
    target: enterTarget,
    currentTarget: enterTarget,
    preventDefault: () => {},
  })
  assert.equal(opened.length, 2)
  assert.equal(opened[1].lead_code, 'LIB-B')
  byTestId(harness.tree, 'lead-row-LIB-C').props.onClick({
    target: { closest: (selector) => (String(selector).includes('button') ? {} : null) },
  })
  assert.equal(opened.length, 2)

  // Export is retained (new-version-only feature) and uses relative paths only.
  assert.ok(textOf(byTestId(harness.tree, 'export-scope-label')).includes('固定导出全工作区已通过项'))
  assert.equal(findByTestId(harness.tree, 'export-html').length, 1)
  byTestId(harness.tree, 'export-csv').props.onClick()
  await flush(harness)
  await harness.settle(4)
  const exportCall = calls.find((call) => call.url.pathname === '/deepsale/api/v1/export')
  assert.ok(exportCall)
  assert.equal(exportCall.init.method, 'POST')
  assert.equal(JSON.parse(exportCall.init.body).format, 'csv')
  const afterExportText = textOf(harness.tree)
  assert.ok(afterExportText.includes('exports/leads-test.csv'))
  assert.equal(afterExportText.includes(PRIVATE_ROOT), false)
  const copyPaths = findByTestId(harness.tree, 'copy-path')
  assert.equal(copyPaths.length, 1)
  assert.equal(copyPaths[0].props.className, 'btn mini')
  copyPaths[0].props.onClick()
  await harness.settle(2)
  assert.deepEqual(copied, ['exports/leads-test.csv'])

  // Scope change clears search, pack filter and include checks.
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '牙科' } })
  await flush(harness)
  byTestId(harness.tree, 'leads-pack-travel').props.onClick()
  await flush(harness)
  harness.props = Object.assign({}, props, { scopeKey: 'agency/client_beta::client_beta' })
  await flush(harness)
  assert.equal(byTestId(harness.tree, 'leads-search-input').props.value, '')
  assert.equal(byTestId(harness.tree, 'leads-pack-all').props['aria-pressed'], 'true')
  assert.equal(byTestId(harness.tree, 'leads-include-pending').props.checked, true)
  assert.equal(byTestId(harness.tree, 'leads-include-rejected').props.checked, true)
})

test('LeadsView fallback degrades honestly on the live baseline: 500 cap, 200 DOM rows, load more and dash counts', async () => {
  const calls = []
  const rows = makeManyLeads(505, 'design')
  const harness = createHookHarness()
  const client = loadClient(leadsFetch(calls, { leads: rows }), harness.react)
  harness.mount(client.LeadsView, leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: rows } }))
  await harness.settle(8)
  await flush(harness)

  // Current engine ignores library=1: one leads call with 500 limit, no library envelope.
  const leadCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(leadCalls.length, 1)
  assert.equal(leadCalls[0].url.searchParams.get('library'), '1')
  assert.equal(leadCalls[0].url.searchParams.get('limit'), '500')

  const summaryText = textOf(byTestId(harness.tree, 'leads-summary'))
  assert.ok(summaryText.includes('库内 505 条'))
  assert.ok(summaryText.includes('当前筛选 505 条'))
  assert.ok(summaryText.includes('待审核 0 条'))
  assert.ok(summaryText.includes('已成单 0 条'))
  const displayed = byTestId(harness.tree, 'leads-displayed')
  assert.ok(displayed)
  assert.ok(textOf(displayed).includes('已显示 200 / 505 条'))

  // Pack counts are unavailable without the library envelope, shown as dash (all uses funnel truth).
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-all')).includes('505'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-travel')).includes('—'))

  // DOM row cap 200; sorted newest first; truncated fetch covers 500 newest-ish rows.
  assert.equal(visibleLeadRowIds(harness.tree).length, 200)
  assert.equal(findByTestId(harness.tree, 'lead-row-MANY-500').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-MANY-301').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-MANY-300').length, 0)
  assert.equal(findByTestId(harness.tree, 'lead-row-MANY-001').length, 0)
  const more = byTestId(harness.tree, 'leads-load-more')
  assert.ok(more)
  assert.equal(textOf(more), '加载更多（还有 305 条）')
  assert.ok(more.props.className.includes('ds-lib-more-btn'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-degrade-note')).includes('当前引擎不支持分页'))
  assert.equal(findByTestId(harness.tree, 'leads-error').length, 0)

  // First click reveals locally (200 -> 400) without another request.
  more.props.onClick()
  await flush(harness)
  assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').length, 1)
  assert.equal(visibleLeadRowIds(harness.tree).length, 400)
  assert.equal(textOf(byTestId(harness.tree, 'leads-load-more')), '加载更多（还有 105 条）')
  byTestId(harness.tree, 'leads-load-more').props.onClick()
  await flush(harness)
  assert.equal(visibleLeadRowIds(harness.tree).length, 500)
  assert.equal(findByTestId(harness.tree, 'leads-load-more').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-degrade-note').length, 1)

  // With a pack filter and no pack_counts, the secondary degrade note appears.
  byTestId(harness.tree, 'leads-pack-design').props.onClick()
  await flush(harness)
  const packCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(packCall.url.searchParams.get('pack'), 'design')
  assert.equal(findByTestId(harness.tree, 'leads-pack-degrade-note').length, 1)
  assert.equal(visibleLeadRowIds(harness.tree).length, 200)
  assert.equal(findByTestId(harness.tree, 'leads-displayed').length, 0)
})

test('LeadsView library mode uses backend totals, pack counts and offset pagination', async () => {
  const calls = []
  const rows = makeLibraryLeads(260)
  const harness = createHookHarness()
  const client = loadClient(leadsFetch(calls, { leads: rows, library: true, libraryCap: 200 }), harness.react)
  harness.mount(client.LeadsView, leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: rows } }))
  await harness.settle(8)
  await flush(harness)

  const firstCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(firstCalls.length, 1)
  assert.equal(firstCalls[0].url.searchParams.get('library'), '1')
  assert.equal(firstCalls[0].url.searchParams.get('limit'), '500')
  assert.equal(firstCalls[0].url.searchParams.get('offset'), '0')

  const summaryText = textOf(byTestId(harness.tree, 'leads-summary'))
  assert.ok(summaryText.includes('库内 260 条'))
  assert.ok(summaryText.includes('当前筛选 260 条'))
  assert.ok(summaryText.includes('待审核 1 条'))
  assert.ok(summaryText.includes('已成单 26 条'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-displayed')).includes('已显示 200 / 260 条'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-all')).includes('260'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-design')).includes('86'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-travel')).includes('87'))
  assert.ok(textOf(byTestId(harness.tree, 'leads-pack-aivideo')).includes('87'))
  assert.equal(visibleLeadRowIds(harness.tree).length, 200)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-260').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-061').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-060').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'leads-load-more')), '加载更多（还有 60 条）')

  // Next page is fetched from the backend with offset = already loaded rows.
  byTestId(harness.tree, 'leads-load-more').props.onClick()
  await flush(harness)
  const pageCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(pageCalls.length, 2)
  assert.equal(pageCalls[1].url.searchParams.get('offset'), '200')
  assert.equal(pageCalls[1].url.searchParams.get('library'), '1')
  assert.equal(visibleLeadRowIds(harness.tree).length, 260)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-001').length, 1)
  assert.equal(findByTestId(harness.tree, 'leads-load-more').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-degrade-note').length, 0)

  // Search over loaded rows stays local and accurate.
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: 'LIB-001' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-001').length, 1)
  assert.equal(visibleLeadRowIds(harness.tree).length, 1)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '' } })
  await flush(harness)

  // Pack filter asks the backend with the pack and include flags.
  byTestId(harness.tree, 'leads-pack-travel').props.onClick()
  await flush(harness)
  const travelCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(travelCall.url.searchParams.get('pack'), 'travel')
  assert.equal(travelCall.url.searchParams.get('include_pending'), '1')
  assert.equal(travelCall.url.searchParams.get('include_rejected'), '1')
  assert.equal(visibleLeadRowIds(harness.tree).length, 87)
  assert.equal(findByTestId(harness.tree, 'leads-displayed').length, 0)
  const travelSummary = textOf(byTestId(harness.tree, 'leads-summary'))
  assert.ok(travelSummary.includes('库内 260 条'))
  assert.ok(travelSummary.includes('当前筛选 87 条'))

  // Turning off include_pending re-requests with include_pending=0.
  byTestId(harness.tree, 'leads-pack-all').props.onClick()
  await flush(harness)
  byTestId(harness.tree, 'leads-include-pending').props.onChange({ target: { checked: false } })
  await flush(harness)
  const pendingCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(pendingCall.url.searchParams.get('include_pending'), '0')
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-001').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'leads-summary')).includes('当前筛选 259 条'))
})

test('LeadsView ran scope: supported engine filters to ran leads; unsupported engine falls back honestly', async () => {
  const ranLeads = [LIBRARY_LEADS[0], LIBRARY_LEADS[2]]

  // Supported engine: /status?scope=ran returns scope=ran and ran leads with scope query.
  {
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(leadsFetch(calls, { leads: LIBRARY_LEADS, ranLeads }), harness.react)
    harness.mount(client.LeadsView, leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: LIBRARY_LEADS } }))
    await harness.settle(8)
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const statusRan = calls.filter(
      (call) => call.url.pathname === '/deepsale/api/v1/status' && call.url.searchParams.get('scope') === 'ran',
    )
    assert.equal(statusRan.length, 1)
    const leadsRan = calls.filter(
      (call) => call.url.pathname === '/deepsale/api/v1/leads' && call.url.searchParams.get('scope') === 'ran',
    )
    assert.equal(leadsRan.length, 1)
    assert.equal(leadsRan[0].url.searchParams.get('library'), '1')
    assert.equal(
      calls.filter(
        (call) =>
          call.url.pathname === '/deepsale/api/v1/leads' &&
          !call.url.searchParams.get('library') &&
          !call.url.searchParams.get('state') &&
          call.url.searchParams.get('limit') === '500',
      ).length,
      0,
    )
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：2 条（历史 5 条已隐藏）')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '显示全部历史')
    assert.deepEqual(visibleLeadRowIds(harness.tree), ['lead-row-LIB-A', 'lead-row-LIB-C'])
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
    assert.equal(visibleLeadRowIds(harness.tree).length, 5)
  }

  // Live baseline engine ignores ?scope=ran and returns no scope field: verify via
  // /runs batch ids + every lead's batches array through read-only /leads?limit=500.
  // Here 5/5 leads hit runs, so the all-leads response is accepted as the ran view.
  {
    const calls = []
    const derivedLeads = LIBRARY_LEADS.map((lead, index) =>
      Object.assign({}, lead, {
        batches: index === 1 || index === 3 ? ['batch-3'] : ['batch-1'],
      }),
    )
    const harness = createHookHarness()
    const client = loadClient(
      leadsFetch(calls, { leads: derivedLeads, ranSupported: false }),
      harness.react,
    )
    harness.mount(
      client.LeadsView,
      leadsProps({
        data: {
          packs: LIBRARY_PACKS,
          runs: [{ batch_id: 'batch-1' }, { batch_id: 'batch-3' }],
          leads: [],
        },
      }),
    )
    await harness.settle(8)
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(findByTestId(harness.tree, 'focusbar-error').length, 0)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：5 条（历史 5 条已隐藏）')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '显示全部历史')
    assert.deepEqual(visibleLeadRowIds(harness.tree), [
      'lead-row-LIB-A',
      'lead-row-LIB-B',
      'lead-row-LIB-C',
      'lead-row-LIB-E',
      'lead-row-',
    ])
    // Derived ran stats (all 5 leads): library 5, filtered 5, pending 1, deal 1; pack counts from all rows.
    const summary = textOf(byTestId(harness.tree, 'leads-summary'))
    assert.ok(summary.includes('库内 5 条'))
    assert.ok(summary.includes('当前筛选 5 条'))
    assert.ok(summary.includes('待审核 1 条'))
    assert.ok(summary.includes('已成单 1 条'))
    assert.ok(textOf(byTestId(harness.tree, 'leads-pack-all')).includes('5'))
    assert.ok(textOf(byTestId(harness.tree, 'leads-pack-design')).includes('3'))
    assert.ok(textOf(byTestId(harness.tree, 'leads-pack-travel')).includes('1'))
    assert.ok(textOf(byTestId(harness.tree, 'leads-pack-aivideo')).includes('1'))
    // The fallback read is the plain all-leads GET, no scope param and no library param.
    const derivedFetch = calls.filter(
      (call) => call.url.pathname === '/deepsale/api/v1/leads' && !call.url.searchParams.get('library'),
    )
    assert.equal(derivedFetch.length, 1)
    assert.equal(derivedFetch[0].url.searchParams.get('limit'), '500')
    assert.equal(derivedFetch[0].url.searchParams.get('scope'), null)
    assert.equal(derivedFetch[0].url.searchParams.get('state'), null)
    assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/runs').length, 0)
    assert.equal(
      calls.filter(
        (call) => call.url.pathname === '/deepsale/api/v1/leads' && call.url.searchParams.get('scope') === 'ran',
      ).length,
      0,
    )
    // Local filters stay consistent in derived ran mode (uncheck rejected removes LIB-B/LIB-E).
    byTestId(harness.tree, 'leads-include-rejected').props.onChange({ target: { checked: false } })
    await flush(harness)
    assert.deepEqual(visibleLeadRowIds(harness.tree), ['lead-row-LIB-A', 'lead-row-LIB-C', 'lead-row-'])
    assert.ok(textOf(byTestId(harness.tree, 'leads-summary')).includes('当前筛选 3 条'))
    byTestId(harness.tree, 'leads-include-rejected').props.onChange({ target: { checked: true } })
    await flush(harness)
    byTestId(harness.tree, 'leads-pack-travel').props.onClick()
    await flush(harness)
    assert.deepEqual(visibleLeadRowIds(harness.tree), ['lead-row-LIB-B'])
    byTestId(harness.tree, 'leads-pack-all').props.onClick()
    await flush(harness)
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
  }

  // With data.runs empty, the fallback fetches GET /runs to learn the ran batch ids.
  {
    const calls = []
    const derivedLeads = LIBRARY_LEADS.map((lead) =>
      Object.assign({}, lead, { batches: ['batch-1'] }),
    )
    const harness = createHookHarness()
    const client = loadClient(
      leadsFetch(calls, {
        leads: derivedLeads,
        ranSupported: false,
        runs: [{ batch_id: 'batch-1' }],
      }),
      harness.react,
    )
    harness.mount(client.LeadsView, leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: [] } }))
    await harness.settle(8)
    await flush(harness)
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(findByTestId(harness.tree, 'focusbar-error').length, 0)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：5 条（历史 5 条已隐藏）')
    assert.equal(visibleLeadRowIds(harness.tree).length, 5)
    const runsCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/runs')
    assert.equal(runsCalls.length, 1)
    assert.equal(runsCalls[0].method, undefined)
  }

  // Unsupported engine with no run batches: honest fallback to all history.
  {
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(
      leadsFetch(calls, { leads: LIBRARY_LEADS, ranSupported: false, runs: [] }),
      harness.react,
    )
    harness.mount(client.LeadsView, leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: [] } }))
    await harness.settle(8)
    await flush(harness)
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const errorNode = byTestId(harness.tree, 'focusbar-error')
    assert.ok(errorNode)
    assert.equal(
      textOf(errorNode),
      '当前引擎未提供「只看跑过的批次」范围（没有可用的运行批次），已恢复显示全部历史。',
    )
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')
    assert.equal(visibleLeadRowIds(harness.tree).length, 5)
    assert.equal(
      calls.filter(
        (call) => call.url.pathname === '/deepsale/api/v1/leads' && call.url.searchParams.get('scope') === 'ran',
      ).length,
      0,
    )
  }

  // Truncated old-engine /leads (500-row cap): cannot verify exact scope, so fall back honestly.
  {
    const many = makeManyLeads(500, 'design').map((lead, index) =>
      Object.assign({}, lead, { batches: index === 0 ? ['batch-1'] : ['batch-2'] }),
    )
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(
      leadsFetch(calls, { leads: many, ranSupported: false }),
      harness.react,
    )
    harness.mount(
      client.LeadsView,
      leadsProps({ data: { packs: LIBRARY_PACKS, runs: [{ batch_id: 'batch-1' }], leads: [] } }),
    )
    await harness.settle(8)
    await flush(harness)
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const errorNode = byTestId(harness.tree, 'focusbar-error')
    assert.ok(errorNode)
    assert.ok(textOf(errorNode).includes('线索超过 500 条上限，无法完整自算'))
    assert.ok(textOf(errorNode).endsWith('已恢复显示全部历史。'))
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：500 条')
  }

  // Ran-scope request failure also restores all history with an explicit message.
  {
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(leadsFetch(calls, { leads: LIBRARY_LEADS, ranFail: true }), harness.react)
    harness.mount(client.LeadsView, leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: LIBRARY_LEADS } }))
    await harness.settle(8)
    await flush(harness)
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const errorTextValue = textOf(byTestId(harness.tree, 'focusbar-error'))
    assert.ok(errorTextValue.startsWith('只看跑过的批次读取失败：'))
    assert.ok(errorTextValue.endsWith('；已恢复显示全部历史。'))
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：5 条')
    assert.equal(visibleLeadRowIds(harness.tree).length, 5)
  }
})

test('LeadsView ignores a response that belongs to another workspace/client scope', async () => {
  const calls = []
  const harness = createHookHarness()
  const client = loadClient(leadsFetch(calls, { foreign: true }), harness.react)
  harness.mount(client.LeadsView, leadsProps({ data: { packs: [], runs: [], leads: [] } }))
  await harness.settle(6)
  assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').length, 1)
  const text = textOf(harness.tree)
  assert.equal(text.includes('FOREIGN-CLIENT-LEAK'), false)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-FOREIGN').length, 0)
  assert.match(text, /暂无线索/)
})

test('LeadsView keeps old rows mounted while a filter refetch is pending, then swaps rows', async () => {
  const calls = []
  const baseFetch = leadsFetch(calls, { leads: LIBRARY_LEADS })
  let resolveHeld = null
  let holdLeads = false
  const fetchImpl = (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    if (holdLeads && url.pathname === '/deepsale/api/v1/leads') {
      holdLeads = false
      calls.push({ path, init, url })
      return new Promise((resolve) => {
        resolveHeld = resolve
      })
    }
    return baseFetch(path, init)
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: LIBRARY_LEADS } })
  harness.mount(client.LeadsView, props)
  await harness.settle(8)
  await flush(harness)
  assert.equal(visibleLeadRowIds(harness.tree).length, 5)

  holdLeads = true
  byTestId(harness.tree, 'leads-include-pending').props.onChange({ target: { checked: false } })
  harness.rerender()
  await harness.settle(8)
  harness.rerender()

  // While the refetch is pending the table and old rows stay mounted; no
  // full-card loading placeholder replaces them.
  assert.equal(findByTestId(harness.tree, 'leads-loading').length, 0)
  assert.equal(findByTestId(harness.tree, 'leads-refreshing').length, 1)
  assert.match(textOf(byTestId(harness.tree, 'leads-refreshing')), /正在刷新筛选结果/)
  assert.equal(findByType(harness.tree, 'table').length, 1)
  assert.ok(visibleLeadRowIds(harness.tree).length > 0)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-C').length, 1)

  // Once the response arrives the rows swap to the new payload and the hint clears.
  assert.equal(typeof resolveHeld, 'function')
  resolveHeld({
    ok: true,
    status: 200,
    json: () =>
      Promise.resolve({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: [LIBRARY_LEADS[2]],
      }),
  })
  await flush(harness)
  await harness.settle(4)
  assert.equal(findByTestId(harness.tree, 'leads-refreshing').length, 0)
  assert.deepEqual(visibleLeadRowIds(harness.tree), ['lead-row-LIB-C'])
})

test('LeadsView clears client A rows immediately when switching to client B before B responds', async () => {
  const calls = []
  let mode = 'A'
  let resolveB = null
  const fetchImpl = (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ path, init, url })
    if (url.pathname === '/deepsale/api/v1/status') {
      return responseOf({
        ok: true,
        workspace: mode === 'A' ? 'agency/client_alpha' : 'agency/client_beta',
        client: mode === 'A' ? 'client_alpha' : 'client_beta',
        status: { funnel: { total_leads: 5 } },
      })
    }
    if (url.pathname === '/deepsale/api/v1/leads') {
      if (mode === 'B') {
        return new Promise((resolve) => {
          resolveB = resolve
        })
      }
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: LIBRARY_LEADS,
      })
    }
    return responseOf({ ok: true })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = leadsProps({ data: { packs: LIBRARY_PACKS, runs: [], leads: LIBRARY_LEADS } })
  harness.mount(client.LeadsView, props)
  await harness.settle(8)
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-B').length, 1)

  mode = 'B'
  harness.props = Object.assign({}, props, { scopeKey: 'agency/client_beta::client_beta' })
  harness.rerender()
  await harness.settle(8)
  harness.rerender()

  // Client B has not answered yet: every old client A row is already gone.
  assert.equal(typeof resolveB, 'function')
  assert.deepEqual(visibleLeadRowIds(harness.tree), [])
  for (const code of ['LIB-A', 'LIB-B', 'LIB-C', 'LIB-D', 'LIB-E']) {
    assert.equal(findByTestId(harness.tree, 'lead-row-' + code).length, 0)
  }
  const text = textOf(harness.tree)
  for (const title of ['杭州口腔诊所装修设计', '旅行社合作推广', 'AI 视频剪辑需求', '自动拒绝线索']) {
    assert.equal(text.includes(title), false)
  }

  resolveB({
    ok: true,
    status: 200,
    json: () =>
      Promise.resolve({
        ok: true,
        workspace: 'agency/client_beta',
        client: 'client_beta',
        leads: [
          {
            lead_id: 201,
            lead_code: 'LIB-BETA',
            state: 'approved',
            pack_name: 'design',
            pack_version: '1.0.0',
            title: '客户 B 的线索',
            summary: '仅属于客户 B',
            created_at: '2026-12-20T08:00:00+08:00',
          },
        ],
      }),
  })
  await flush(harness)
  assert.deepEqual(visibleLeadRowIds(harness.tree), ['lead-row-LIB-BETA'])
  assert.equal(findByTestId(harness.tree, 'lead-row-LIB-A').length, 0)
})

test('DashboardView renders funnel/KPIs/runs counts with missing values as dash and hides internal IDs', () => {
  const client = loadClient()
  const tree = client.DashboardView({
    data: {
      packs: [{ name: 'travel', version: '1.0.0', display_name: '旅行' }],
      status: {
        status: {
          funnel: {
            total_leads: 9,
            pending_review: 4,
            approved: 3,
            delivered_cards: 2,
            feedback: { A: 1, D: 2 },
          },
        },
      },
      runs: [
        {
          run_id: 'run-secret-id-77',
          task_id: 'task-secret-88',
          pack: { name: 'design', version: '1.0.0', display_name: '设计' },
          source: 'bsk',
          status: 'completed',
          stage: 'completed',
          conditions: { goal: '找口腔客户' },
          counts: { loads_used: 6, observations_total: 11, leads_total: 5, pending_review: 2 },
        },
        {
          run_id: 'run-secret-id-78',
          task_id: 'task-secret-89',
          pack: { name: 'travel', version: '1.0.0' },
          source: 'sample',
          status: 'running',
          counts: {},
        },
      ],
    },
  })
  const text = textOf(tree)
  assert.ok(text.includes('口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝；待推送为「已通过」中尚未交付的子集。'))
  assert.ok(text.includes('未判定/中止'))
  assert.ok(text.includes('找口腔客户'))
  assert.ok(text.includes('设计'))
  assert.ok(text.includes('BSK 免费只读线'))
  // Missing counters render as em dash, not undefined/NaN.
  assert.ok(text.includes('—'))
  assert.equal(text.includes('undefined'), false)
  assert.equal(text.includes('NaN'), false)
  assert.equal(text.includes('run-secret-id-77'), false)
  assert.equal(text.includes('task-secret-88'), false)
  assert.equal(text.includes('run-secret-id-78'), false)
  // Runs counts rendered: loads 6, found 11, leads 5, pending 2.
  const rows = findByType(tree, 'tr')
  const runRow = rows.find((row) => textOf(row).includes('找口腔客户'))
  assert.ok(runRow)
  const cells = (runRow.children || []).filter((cell) => cell && cell.type === 'td').map((cell) => textOf(cell))
  assert.deepEqual(cells, ['找口腔客户', '设计', 'BSK 免费只读线', '已完成', '6', '11', '5', '2'])
  const emptyRunRow = rows.find((row) => textOf(row).includes('旅行'))
  assert.ok(emptyRunRow)
  const emptyCells = (emptyRunRow.children || []).filter((cell) => cell && cell.type === 'td').map((cell) => textOf(cell))
  assert.deepEqual(emptyCells, ['未填写目标描述', '旅行', '离线样例', '运行中', '—', '—', '—', '—'])
  assert.ok(text.includes('A 已联系不计入成交；仅 D 计为成交'))
})

test('InsightsView groups settings, shows human mode/identity, risk recovery and never exposes absolute paths', () => {
  const client = loadClient()
  const props = {
    data: {
      workspace: {
        storage: {
          mode: 'self-hosted',
          workspace: 'self-hosted/default',
          client: 'default',
          db_size_bytes: 4096,
        },
        paths: [{ label: '数据库', path: PRIVATE_DB }],
        exports: [
          {
            export_id: 'exp-1',
            kind: 'csv',
            relative_path: 'exports/leads-a.csv',
            path: PRIVATE_EXPORT,
            item_count: 3,
            size_bytes: 2048,
            exported_at: '2026-01-01T00:00:00+08:00',
          },
        ],
      },
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      readiness: {
        sources: [
          {
            id: 'tikhub',
            label: 'TikHub 付费只读线',
            available: false,
            configured: true,
            enabled: false,
            status: 'disabled',
            budget: { budget_cents: 0, budget_usd: '0.00' },
          },
        ],
        risk: {},
        judge: { available: true, real_model_ready: false },
        sinks: [
          {
            id: 'simulated_local',
            label: '本地模拟出口（无真实外发）',
            available: true,
            configured: true,
            simulated: true,
            status: 'ready',
          },
          {
            id: 'wecom',
            label: '企业微信',
            available: false,
            configured: false,
            status: 'not_implemented',
          },
        ],
      },
      status: { status: { funnel: { total_leads: 123 } } },
    },
    busy: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  }
  const tree = client.InsightsView(props)
  const text = textOf(tree)
  for (const heading of ['连接与工作区', '抓取来源与安全状态', '模型与付费源', '本机数据与导出历史', '行业包与客户偏好', '引擎', '包（行业配置）', '腾讯表与同步', '跑批与审核']) {
    assert.ok(text.includes(heading), heading)
  }
  // Live settings read-only cards: engine/packs/tencent/run all honest for 2B.
  assert.ok(byTestId(tree, 'settings-engine-card'))
  assert.ok(textOf(byTestId(tree, 'settings-engine-card')).includes('本机 DeepSale 引擎'))
  assert.equal(textOf(byTestId(tree, 'settings-packs-list')), '设计')
  const tencentCard = byTestId(tree, 'settings-tencent-card')
  assert.ok(tencentCard)
  assert.ok(textOf(tencentCard).includes('暂未接入 · 当前仅在本机工作区运行'))
  assert.ok(textOf(tencentCard).includes('不提供回写按钮'))
  assert.equal(
    findByType(tencentCard, 'button').some((node) => textOf(node).includes('回写')),
    false,
  )
  assert.ok(textOf(byTestId(tree, 'settings-run-card')).includes('每批最多加载 12 页'))
  assert.ok(textOf(byTestId(tree, 'settings-run-card')).includes('飞书/企微为真实通道'))
  assert.ok(text.includes('本机自托管'))
  assert.ok(text.includes('self-hosted/default'))
  assert.equal(textOf(byTestId(tree, 'settings-identity')), 'self-hosted/default')
  assert.ok(text.includes('exports/leads-a.csv'))
  assert.ok(text.includes('CSV 表格'))
  assert.ok(text.includes('导出历史 1 条'))
  assert.ok(text.includes('数据库大小 4.0 KB'))
  assert.equal(text.includes(PRIVATE_ROOT), false)
  assert.equal(text.includes('PrivateUser'), false)
  assert.equal(text.includes('hidden.db'), false)
  assert.ok(text.includes('关键词调词与拒因对账'))
  assert.ok(text.includes('可用 · 仅本地模拟，无真实外发'))
  assert.ok(text.includes('当前版本未接入'))
  assert.equal(text.includes('not_implemented'), false)
  assert.equal(text.includes('ready ·'), false)
  const summary = findByType(tree, 'summary').find((node) => textOf(node).includes('关键词调词与拒因对账'))
  assert.ok(summary)
  const budgetInput = byTestId(tree, 'tikhub-budget-input')
  assert.equal(budgetInput.props.value, '')
  assert.equal(byTestId(tree, 'tikhub-open').props.disabled, true)
  assert.ok(text.includes('请先输入大于 0 的美元上限后再手动开闸'))
  // Funnel metrics moved to DashboardView, not repeated as the old settings card.
  assert.equal(text.includes('看板 · 漏斗与回执'), false)
  const copyNodes = []
  walk(tree, (node) => {
    if (node && node.props && node.props.label === '复制相对路径') copyNodes.push(node)
  })
  assert.equal(copyNodes.length, 1)
  assert.equal(copyNodes[0].props.value, 'exports/leads-a.csv')
  assert.equal(copyNodes[0].props.label, '复制相对路径')

  const agencyTree = client.InsightsView(
    Object.assign({}, props, {
      data: Object.assign({}, props.data, {
        workspace: Object.assign({}, props.data.workspace, {
          storage: { mode: 'agency', workspace: 'agency/client_alpha', client: 'client_alpha', db_size_bytes: 10 },
        }),
      }),
    }),
  )
  const agencyText = textOf(agencyTree)
  assert.ok(agencyText.includes('代运营多客户'))
  assert.ok(agencyText.includes('agency/client_alpha'))
})

test('ReviewView push/ended tabs use live empty states and honest 2B archive rows (no fake 2C record, no 2C banner)', async () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  harness.mount(client.ReviewView, {
    data: {
      packs: [],
      queue: { queue: [], count: 0 },
      leadsPending: [],
      deliveries: { items: [], targets: [] },
      status: { status: { funnel: { pending_review: 0, pending_push: 0, rejected_human: 1, rejected_auto: 2 } } },
    },
    busy: false,
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: () => {},
  })
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('已结束'), true)
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('3'))
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-panel').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-empty-unpushed').length, 1)
  const emptyUnpushed = textOf(byTestId(harness.tree, 'push-empty-unpushed'))
  assert.ok(emptyUnpushed.includes('这一环节还没有线索'))
  assert.ok(emptyUnpushed.includes('没有待推送的线索。审核通过后会停在这里，等你推送执行卡。'))
  // The old top simulator banner is gone (2B boundary is stated in drawer/empty copy instead).
  assert.equal(textOf(harness.tree).includes('2C 阶段接入'), false)

  // Sent sub-filter empty copy keeps the live wording plus the honest 2B local-simulation note.
  byTestId(harness.tree, 'push-filter-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-empty-sent').length, 1)
  const emptySent = textOf(byTestId(harness.tree, 'push-empty-sent'))
  assert.ok(emptySent.includes('还没有推送记录。审核通过后，推送执行卡会出现在这里；回执状态与多阶段跟进记录会同步展示。'))
  assert.equal(emptySent.includes('2B 阶段'), false)
  byTestId(harness.tree, 'push-filter-contacted').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-empty-contacted').length, 1)
  assert.ok(textOf(byTestId(harness.tree, 'push-empty-contacted')).includes('还没有已联系的线索。记回执 A 后出现在这里。'))

  // Ended tab: default 已拒绝, live machine note, no fake 2C placeholder/note.
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-sent-placeholder').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-panel').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-2c-note').length, 0)
  assert.equal(textOf(harness.tree).includes('已推送 · 2C 阶段接入'), false)
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), '本页含 2 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。')
  assert.ok(textOf(byTestId(harness.tree, 'archive-empty')).includes('还没有归档的线索。拒绝，或回执 B/C/D 后会归档。'))
  // No archive "全部" chip and no B/C/D prefixes in labels.
  assert.equal(findByTestId(harness.tree, 'archive-filter-all').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')), '已拒绝3')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-B')), '未联系0')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-C')), '不感兴趣0')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-D')), '已成单0')
})

test('ReviewView pipeline filters push sub-states and a 结束 tab lists rejected + B/C/D feedback leads with live compact rows', async () => {
  const rejectedHuman = {
    lead_id: 21,
    lead_code: 'DS-REJ-H',
    task_id: 'task-1',
    state: 'rejected_human',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '人工拒绝标题',
    text: '人工拒绝的线索样本',
    decision: { reason_text: '同行广告' },
    source_url: 'https://www.xiaohongshu.com/explore/rejh',
  }
  const rejectedAuto = {
    lead_id: 22,
    lead_code: 'DS-REJ-A',
    task_id: 'task-1',
    state: 'rejected_auto',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '自动拒绝标题',
    text: '自动拒绝的线索样本',
    reject_reason: { code: 'semantic_classification:noise', text: 'machine sentence' },
  }
  const rejectedHuman2 = {
    lead_id: 23,
    lead_code: 'DS-REJ-H2',
    task_id: 'task-2',
    state: 'rejected_human',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    text: '另一个任务的人工拒绝样本',
  }
  const deliveryBase = {
    content_revision: 'rev-1',
    task_id: 'task-1',
    platform: 'xiaohongshu',
    source_url: 'https://www.xiaohongshu.com/explore/x',
    simulated: true,
    real_outbound: false,
    can_authorize: false,
    can_execute: false,
    can_cancel: false,
    can_feedback: true,
  }
  const items = [
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-PENDING',
      lead_id: 31,
      status: 'awaiting_authorize',
      title: '待推送标题',
      summary: '待推送证据摘要',
      text: '待推送全文 RAW-PENDING-TEXT',
      quote: '待推送全文 RAW-PENDING-TEXT',
      can_authorize: true,
      can_feedback: false,
      feedback: null,
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-SENT',
      lead_id: 32,
      status: 'delivered',
      delivery_ref: 'delivery-sent',
      title: '已推送待回执标题',
      summary: '已推送待回执摘要',
      text: '已推送全文 RAW-SENT-TEXT',
      quote: '已推送全文 RAW-SENT-TEXT',
      feedback: null,
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-CONTACTED',
      lead_id: 33,
      status: 'delivered',
      delivery_ref: 'delivery-contacted',
      title: '已联系标题',
      summary: '已联系摘要',
      text: '已联系全文 RAW-CONTACTED-TEXT',
      quote: '已联系全文 RAW-CONTACTED-TEXT',
      feedback: { reply: 'A', state: 'contacted' },
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-FB-B',
      lead_id: 34,
      status: 'delivered',
      delivery_ref: 'delivery-b',
      title: '未联系标题',
      summary: '未联系摘要',
      text: '未联系全文 RAW-B-TEXT',
      quote: '未联系全文 RAW-B-TEXT',
      feedback: { reply: 'B', state: 'not_contacted' },
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-FB-D',
      lead_id: 35,
      status: 'delivered',
      delivery_ref: 'delivery-d',
      title: '已成单标题',
      summary: '已成单摘要',
      text: '已成单全文 RAW-D-TEXT',
      quote: '已成单全文 RAW-D-TEXT',
      feedback: { reply: 'D', state: 'deal' },
    }),
  ]
  const fetches = []
  const opened = []
  const fetchImpl = (path, init) => {
    fetches.push({ path: String(path), method: (init && init.method) || 'GET' })
    if (String(path).includes('/leads?') && String(path).includes('state=rejected_human')) {
      return responseOf({ ok: true, leads: [rejectedHuman, rejectedHuman2] })
    }
    if (String(path).includes('/leads?') && String(path).includes('state=rejected_auto')) {
      return responseOf({ ok: true, leads: [rejectedAuto] })
    }
    return responseOf({ ok: true, leads: [] })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.ReviewView, {
    data: {
      packs: [
        { name: 'design', version: '1.0.0', display_name: '设计' },
        { name: 'travel', version: '1.0.0', display_name: '旅游' },
        { name: 'aivideo', version: '1.0.0', display_name: 'AI 视频' },
      ],
      runs: [{ task_id: 'task-1', pack: { name: 'design', version: '1.0.0' } }],
      queue: { queue: [], count: 0 },
      leadsPending: [],
      deliveries: { items, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
      status: {
        status: {
          funnel: {
            total_leads: 11,
            pending_review: 0,
            pending_push: 1,
            approved: 5,
            rejected_human: 1,
            rejected_auto: 1,
            delivered_cards: 4,
            feedback: { A: 1, B: 1, C: 0, D: 1, pending_feedback: 1 },
          },
        },
      },
    },
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: (lead) => opened.push(lead),
  })
  // Pipeline and tab counts come from the same real funnel numbers.
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-unpushed')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-sent')).includes('4'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-contacted')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('4'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-push')).includes('5'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('4'))

  // 已推送 pipeline click shows the single delivered-records panel (all delivered records).
  byTestId(harness.tree, 'pipeline-sent').props.onClick()
  await flush(harness)
  assert.equal(byTestId(harness.tree, 'review-tab-push').props['aria-selected'], 'true')
  assert.equal(byTestId(harness.tree, 'pipeline-sent').props.className.includes('on'), true)
  assert.equal(byTestId(harness.tree, 'pipeline-unpushed').props.className.includes('on'), false)
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'sent')
  assert.equal(byTestId(harness.tree, 'push-filter-sent').props.className, 'on')
  assert.equal(findByTestId(harness.tree, 'delivered-records-panel').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-list').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-empty-sent').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-SENT').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-PENDING').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-FB-B').length, 0)
  for (const key of ['delivery-sent', 'delivery-contacted', 'delivery-b', 'delivery-d']) {
    assert.equal(findByTestId(harness.tree, 'delivered-record-' + key).length, 1, key)
  }
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-sent')), '待反馈')
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-contacted')), 'A 已联系')
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-b')), 'B 未联系')
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-d')), 'D 已成单')
  const sentRecordText = textOf(byTestId(harness.tree, 'delivered-record-delivery-sent'))
  assert.ok(sentRecordText.includes('已推送待回执标题'))
  assert.equal(sentRecordText.includes('RAW-SENT-TEXT'), false)
  for (const letter of ['A', 'B', 'C', 'D']) {
    assert.ok(byTestId(harness.tree, 'delivered-feedback-' + letter + '-delivery-sent'), letter)
  }
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)

  // 已联系 pipeline click filters to feedback A cards only.
  byTestId(harness.tree, 'pipeline-contacted').props.onClick()
  await flush(harness)
  assert.equal(byTestId(harness.tree, 'pipeline-contacted').props.className.includes('on'), true)
  assert.equal(byTestId(harness.tree, 'pipeline-sent').props.className.includes('on'), false)
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'contacted')
  assert.equal(findByTestId(harness.tree, 'push-DS-CONTACTED').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-SENT').length, 0)
  // Live compact row: status badge + next-step link; click opens the detail drawer.
  assert.ok(textOf(byTestId(harness.tree, 'push-DS-CONTACTED')).includes('已联系，跟进中'))
  assert.equal(textOf(byTestId(harness.tree, 'push-status-DS-CONTACTED')), '已联系')
  assert.equal(textOf(byTestId(harness.tree, 'push-next-DS-CONTACTED')), '已联系，跟进中')
  assert.equal(textOf(byTestId(harness.tree, 'push-DS-CONTACTED')).includes('RAW-CONTACTED-TEXT'), false)
  byTestId(harness.tree, 'push-DS-CONTACTED').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 1)
  assert.ok(textOf(byTestId(harness.tree, 'push-drawer')).includes('已记回执：已联系'))
  assert.ok(textOf(byTestId(harness.tree, 'push-drawer')).includes('已联系标题'))
  const contactedDrawerText = textOutsideDetails(byTestId(harness.tree, 'push-drawer'))
  assert.equal(contactedDrawerText.includes('RAW-CONTACTED-TEXT'), false)
  assert.equal(findByTestId(harness.tree, 'push-original-DS-CONTACTED').length, 1)
  assert.equal(byTestId(harness.tree, 'push-original-DS-CONTACTED').props.open, undefined)

  // 待推送 pipeline click filters system pending cards.
  byTestId(harness.tree, 'pipeline-unpushed').props.onClick()
  await flush(harness)
  assert.equal(byTestId(harness.tree, 'pipeline-unpushed').props.className.includes('on'), true)
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'unpushed')
  assert.equal(findByTestId(harness.tree, 'push-DS-PENDING').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-SENT').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)
  const pendingRow = byTestId(harness.tree, 'push-DS-PENDING')
  assert.equal(textOf(byTestId(harness.tree, 'push-status-DS-PENDING')), '待推送')
  assert.equal(textOf(byTestId(harness.tree, 'push-next-DS-PENDING')), '推送执行卡')
  assert.ok(textOf(pendingRow).includes('推送执行卡'))
  assert.equal(textOf(pendingRow).includes('RAW-PENDING-TEXT'), false)
  // Header shows the two-step batch push button capped at 10 (1 visible row here).
  assert.equal(textOf(byTestId(harness.tree, 'batch-push')), '批量推送（最多 1 条）')
  byTestId(harness.tree, 'push-DS-PENDING').props.onClick()
  await flush(harness)
  const pendingDrawer = byTestId(harness.tree, 'push-drawer')
  assert.ok(textOf(pendingDrawer).includes('推送执行卡'))
  assert.ok(textOf(pendingDrawer).includes('取消/撤出待推送'))
  assert.ok(textOf(pendingDrawer).includes('已通过，停在「待推送」。可在上方查看完整情报卡预览并点「重新生成话术」'))
  assert.ok(textOf(byTestId(harness.tree, 'push-drawer-channel-note-DS-PENDING')).includes('飞书/企微为真实通道'))
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-summary-DS-PENDING')), '待推送证据摘要')
  assert.equal(textOutsideDetails(pendingDrawer).includes('RAW-PENDING-TEXT'), false)
  byTestId(harness.tree, 'push-drawer-close').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)

  // Clicking an empty sub-filter shows its honest empty state.
  byTestId(harness.tree, 'push-filter-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'delivered-record-delivery-sent').length, 1)
  // A second harness with zero deliveries proves the contacted empty hint.
  const emptyHarness = createHookHarness()
  const emptyClient = loadClient(null, emptyHarness.react)
  emptyHarness.mount(emptyClient.PushView, {
    data: {
      deliveries: { items: [], targets: [] },
      status: { status: { funnel: { pending_push: 0, feedback: { A: 0, pending_feedback: 0 } } } },
    },
    busy: false,
    sub: 'contacted',
    counts: { unpushed: 0, sent: 0, contacted: 0 },
    loading: false,
  })
  assert.equal(findByTestId(emptyHarness.tree, 'push-empty-contacted').length, 1)
  assert.match(textOf(byTestId(emptyHarness.tree, 'push-empty-contacted')), /还没有已联系的线索。记回执 A 后出现在这里。/)

  // 已归档 pipeline click switches to the ended tab with 已拒绝 selected by default.
  fetches.length = 0
  byTestId(harness.tree, 'pipeline-archive').props.onClick()
  await flush(harness)
  await harness.settle(4)
  assert.equal(byTestId(harness.tree, 'review-tab-sent').props['aria-selected'], 'true')
  assert.equal(byTestId(harness.tree, 'pipeline-archive').props.className.includes('on'), true)
  assert.equal(findByTestId(harness.tree, 'archive-panel').length, 1)
  assert.equal(byTestId(harness.tree, 'archive-filter-rejected').props.className, 'on')
  assert.equal(byTestId(harness.tree, 'archive-filter-rejected').props['aria-pressed'], 'true')
  assert.equal(findByTestId(harness.tree, 'archive-filter-all').length, 0)
  // Rejected rows only in the default sub-filter; B/C/D rows live behind their own chips.
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-REJ-H').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-REJ-A').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-REJ-H2').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-FB-B').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-FB-D').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-CONTACTED').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-PENDING').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'archive-lead-DS-REJ-H')).includes('同行广告'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-lead-DS-REJ-A')).includes('非买家需求（噪声）'))
  assert.equal(textOf(byTestId(harness.tree, 'archive-status-DS-REJ-A')), '已拒绝')
  assert.equal(textOf(byTestId(harness.tree, 'archive-next-DS-REJ-A')), '已归档')
  assert.equal(textOf(byTestId(harness.tree, 'archive-lead-DS-REJ-H')).includes('人工拒绝的线索样本'), false)
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), '本页含 1 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。')
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-rejected')).includes('2'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-B')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-D')).includes('1'))
  assert.equal(findByTestId(harness.tree, 'archive-filter-all').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'pack-filter-all')), '全部')
  assert.equal(
    fetches.some((call) => call.method !== 'GET'),
    false,
  )
  assert.equal(
    fetches.filter((call) => call.path.includes('state=rejected_human')).length,
    1,
  )
  assert.equal(
    fetches.filter((call) => call.path.includes('state=rejected_auto')).length,
    1,
  )

  // Archive sub-filters narrow to real rows and honest empty states.
  byTestId(harness.tree, 'archive-filter-D').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-FB-D').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-REJ-H').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'archive-status-DS-FB-D')), '已成单')
  assert.equal(textOf(byTestId(harness.tree, 'archive-title-DS-FB-D')), '已成单标题')
  assert.equal(textOf(byTestId(harness.tree, 'archive-summary-DS-FB-D')), '已成单摘要')
  assert.equal(textOf(byTestId(harness.tree, 'archive-next-DS-FB-D')), '已归档')
  assert.equal(textOf(byTestId(harness.tree, 'archive-lead-DS-FB-D')).includes('RAW-D-TEXT'), false)
  byTestId(harness.tree, 'archive-filter-B').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-FB-B').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'archive-status-DS-FB-B')), '未联系')
  byTestId(harness.tree, 'archive-filter-rejected').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-REJ-H').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-REJ-A').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-FB-B').length, 0)
  byTestId(harness.tree, 'archive-filter-C').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 1)
  assert.match(textOf(byTestId(harness.tree, 'archive-empty')), /还没有「不感兴趣」的线索。记回执 C 后出现在这里。/)
  assert.equal(findByTestId(harness.tree, 'archive-machine-note').length, 0)

  // Clicking an archived row opens the same drawer payload (no fake data).
  byTestId(harness.tree, 'archive-filter-D').props.onClick()
  await flush(harness)
  byTestId(harness.tree, 'archive-lead-DS-FB-D').props.onClick()
  assert.equal(opened.length, 1)
  assert.equal(opened[0].lead_code, 'DS-FB-D')
  assert.equal(opened[0].feedback_code, 'D')
  assert.equal(opened[0].state, 'approved')
  byTestId(harness.tree, 'archive-filter-rejected').props.onClick()
  await flush(harness)
  byTestId(harness.tree, 'archive-lead-DS-REJ-H').props.onClick()
  assert.equal(opened.length, 2)
  assert.equal(opened[1].state, 'rejected_human')
})

test('PushCard requires explicit two-step confirmation before local-simulation authorize and withdraws locally', async () => {
  const fetchCalls = []
  const fetchImpl = (path, init) => {
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    fetchCalls.push({ path, method: (init && init.method) || 'GET', body })
    if (String(path).endsWith('/deliveries/authorize')) {
      return responseOf({ ok: true, status: 'delivered' })
    }
    return responseOf({ ok: true })
  }
  let lastMessage = ''
  const act = (operation, message) =>
    Promise.resolve()
      .then(operation)
      .then((doc) => {
        lastMessage = typeof message === 'function' ? message(doc) : message || ''
        return doc
      })
  const item = {
    lead_code: 'DS-PUSH-1',
    status: 'awaiting_authorize',
    content_revision: 'rev-push-1',
    task_id: 'task-push-1',
    batch_id: 'batch-push-1',
    text: '本地模拟推送文本',
    quote: '本地模拟推送文本',
    source_url: 'https://www.xiaohongshu.com/explore/x?xsec_token=PUSH-TOKEN&xsec_source=pc_search',
    can_cancel: true,
    can_execute: false,
    can_authorize: true,
    target: '',
    simulated: true,
    real_outbound: false,
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.PushCard, {
    item,
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    busy: false,
    act,
  })
  await harness.settle(2)
  const root = byTestId(harness.tree, 'push-DS-PUSH-1')
  assert.ok(root)
  const visible = textOutsideDetails(root)
  assert.ok(visible.includes('本地模拟出口 · 无真实外发'))
  assert.ok(visible.includes('取消/撤出待推送'))
  assert.ok(visible.includes('不会发生任何外发'))
  assert.equal(visible.includes('PUSH-TOKEN'), false)
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-PUSH-1').length, 0)

  byTestId(harness.tree, 'push-confirm-open-DS-PUSH-1').props.onClick()
  harness.rerender()
  const summary = textOf(byTestId(harness.tree, 'push-confirm-summary-DS-PUSH-1'))
  assert.ok(summary.includes('实际目标：本地模拟出口'))
  assert.ok(summary.includes('内容版本：rev-push-1'))
  byTestId(harness.tree, 'push-confirm-final-DS-PUSH-1').props.onClick()
  await harness.settle(6)
  const authorizeCall = fetchCalls.find((call) => call.path.endsWith('/deliveries/authorize'))
  assert.ok(authorizeCall)
  assert.equal(authorizeCall.method, 'POST')
  assert.deepEqual(authorizeCall.body, {
    actor: 'human',
    confirm: true,
    lead_code: 'DS-PUSH-1',
    target: 'simulated_local',
    scope: 'im_card',
    content_revision: 'rev-push-1',
  })
  assert.match(lastMessage, /无真实外发/)
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-PUSH-1').length, 0)

  // A fresh pending card withdraws locally with sidebar_withdraw (no real send).
  fetchCalls.length = 0
  const withdrawHarness = createHookHarness()
  const withdrawClient = loadClient(fetchImpl, withdrawHarness.react)
  withdrawHarness.mount(withdrawClient.PushCard, {
    item,
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    busy: false,
    act,
  })
  await withdrawHarness.settle(2)
  byTestId(withdrawHarness.tree, 'push-withdraw-DS-PUSH-1').props.onClick()
  await withdrawHarness.settle(6)
  const withdrawCall = fetchCalls.find((call) => call.path.endsWith('/deliveries/DS-PUSH-1/cancel'))
  assert.ok(withdrawCall)
  assert.deepEqual(withdrawCall.body, { actor: 'human', reason: 'sidebar_withdraw' })
  assert.match(lastMessage, /不会发生任何外发/)
})

test('PushCard renders feedback in human labels without raw state enums', async () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  harness.mount(client.PushCard, {
    item: {
      lead_code: 'DS-FB-1',
      status: 'delivered',
      delivery_ref: 'delivery-fb-1',
      task_ref: 'task-fb-1',
      target: 'simulated_local',
      content_revision: 'rev-fb-1',
      text: '已完成本地模拟交付的线索',
      quote: '已完成本地模拟交付的线索',
      source_url: 'https://www.xiaohongshu.com/explore/x',
      simulated: true,
      real_outbound: false,
      feedback: { reply: 'A', state: 'contacted' },
      can_authorize: false,
      can_execute: false,
      can_cancel: false,
    },
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    busy: false,
    act: () => Promise.resolve(),
  })
  await harness.settle(2)
  const visible = textOutsideDetails(harness.tree)
  assert.ok(visible.includes('回执 A 已联系'))
  assert.equal(visible.includes('contacted'), false)
})

test('Reject reasons and tuning diagnostics render human Chinese labels, never raw codes or English templates', async () => {
  // Pure mappings cover every backend reject code family observed in real runs.
  const client = loadClient(null, simpleReact())
  assert.equal(client.rejectCodeLabel('semantic_classification:noise'), '非买家需求（噪声）')
  assert.equal(client.rejectCodeLabel('semantic_classification:past_recap'), '过往复盘/已结束')
  assert.equal(client.rejectCodeLabel('semantic_classification:guide_share'), '攻略分享/非买家')
  assert.equal(client.rejectCodeLabel('semantic_classification:seller_ad'), '商家/同行广告')
  assert.equal(client.rejectCodeLabel('semantic_classification:peer_or_job_seeker'), '同行/求职者')
  assert.equal(client.rejectCodeLabel('semantic_classification:unknown_kind'), '非买家需求（其他）')
  assert.equal(client.rejectCodeLabel('semantic_window:unknown'), '需求时间不明确')
  assert.equal(client.rejectCodeLabel('event_date_expired'), '活动时间已过期')
  assert.equal(client.rejectCodeLabel('publish_time_unknown'), '发布时间未知，无法确认时效')
  assert.equal(client.rejectCodeLabel('guide_in_title'), '标题为攻略/复盘，无买家诉求')
  assert.equal(client.rejectCodeLabel('task_mismatch'), '与任务需求不匹配')
  assert.equal(client.rejectCodeLabel('human_reject'), '人工拒绝')
  assert.equal(client.rejectCodeLabel('never_seen_code'), '其他原因')
  assert.equal(client.rejectCodeLabel(''), '')
  assert.equal(client.rejectReasonLabel({ reject_reason: { code: 'task_mismatch', text: 'Task does not match the pack task.' } }), '与任务需求不匹配')
  assert.equal(client.rejectReasonLabel({ state: 'rejected_human', decision: { reason_text: '同行广告' } }), '同行广告')
  assert.equal(client.tuningActionLabel('append_buyer_cue'), '追加买家线索词')
  assert.equal(client.tuningActionLabel('append_demand_token'), '追加需求形态词')
  assert.equal(client.tuningActionLabel('prepend_city'), '前置目标城市')
  assert.equal(client.tuningActionLabel('append_budget'), '追加预算词')
  assert.equal(client.tuningActionLabel('no_change'), '保持查询不变')
  assert.equal(client.tuningActionLabel('some_future_action'), '保持查询不变')
  assert.equal(client.applyModeLabel('explicit_only'), '仅人工确认生效')

  const packs = [{ name: 'design', version: '1.0.0', display_name: '设计' }]
  const autoRejected = {
    lead_id: 9,
    lead_code: 'DS-R9',
    task_id: 'task-1',
    state: 'rejected_auto',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    city: '宜昌',
    text: '自动拒绝样例',
    published_at: '2026-01-01T00:00:00+08:00',
    reject_reason: { code: 'semantic_classification:noise', text: 'Semantic classification is not buyer_active: noise.' },
    source_url: '',
  }

  // Drawer: auto reject shows the human label in both default and details views.
  const drawerHarness = createHookHarness()
  const drawerClient = loadClient(null, drawerHarness.react)
  drawerHarness.mount(drawerClient.LeadDrawer, { lead: autoRejected, packs, busy: false, onClose: () => {} })
  const drawerText = textOf(byTestId(drawerHarness.tree, 'lead-drawer'))
  assert.ok(drawerText.includes('判定未通过：非买家需求（噪声）'))
  assert.ok(drawerText.includes('拒因记录：非买家需求（噪声）'))
  assert.equal(drawerText.includes('Semantic classification'), false)
  assert.equal(drawerText.includes('buyer_active'), false)
  assert.equal(drawerText.includes('noise.'), false)
  assert.equal(drawerText.includes('rejected_auto'), false)

  // Leads library: status column and search use the same human label.
  const leadsHarness = createHookHarness()
  const leadsClient = loadClient(
    (path) => {
      const url = new URL(path, 'http://local.invalid')
      if (url.pathname === '/deepsale/api/v1/leads') {
        return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha', leads: [autoRejected] })
      }
      return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
    },
    leadsHarness.react,
  )
  leadsHarness.mount(
    leadsClient.LeadsView,
    leadsProps({
      data: { packs, runs: [], leads: [autoRejected] },
    }),
  )
  await flush(leadsHarness)
  const rowText = textOf(byTestId(leadsHarness.tree, 'lead-row-DS-R9'))
  // Compact 6-column row shows the unified status badge; the human reject label
  // participates in search without adding a 7th column or leaking raw codes.
  assert.equal(textOf(byTestId(leadsHarness.tree, 'lead-state-DS-R9')), '已拒绝')
  assert.ok(rowText.includes('已拒绝'))
  assert.equal(rowText.includes('Semantic classification'), false)
  assert.equal(rowText.includes('buyer_active'), false)
  assert.equal(rowText.includes('rejected_auto'), false)
  assert.equal(textOf(leadsHarness.tree).includes('非买家需求（噪声）'), false)
  byTestId(leadsHarness.tree, 'leads-search-input').props.onChange({ target: { value: '噪声' } })
  await flush(leadsHarness)
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-R9').length, 1)
  byTestId(leadsHarness.tree, 'leads-search-input').props.onChange({ target: { value: 'buyer_active' } })
  await flush(leadsHarness)
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-R9').length, 0)
  assert.equal(findByTestId(leadsHarness.tree, 'leads-empty').length, 1)

  // Settings advanced query plan: histogram and tuning rows show only human labels.
  const planHarness = createHookHarness()
  const planClient = loadClient(
    () =>
      responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        plan: {
          pack: { name: 'design', version: '1.0.0' },
          goal: '',
          city: '',
          base_queries: ['设计 求推荐'],
          queries: ['设计 求推荐 外包'],
          reject_histogram: {
            'semantic_classification:noise': 57,
            'semantic_classification:guide_share': 8,
            event_date_expired: 2,
            human_reject: 2,
            task_mismatch: 2,
          },
          min_tuning_count: 2,
          tuning: [
            { code: 'semantic_classification:noise', count: 57, action: 'append_buyer_cue', added_terms: ['求推荐'], note: '投放词/同行广告偏多：追加本包买家求购线索词' },
            { code: 'event_date_expired', count: 2, action: 'no_change', added_terms: [], note: '过期内容偏多：保持查询并依赖时间窗口与早停' },
          ],
          early_stop: { max_empty_searches: 1, max_duplicate_searches: 2 },
          word_audit: { zero_yield: [] },
        },
      }),
    planHarness.react,
  )
  planHarness.mount(planClient.QueryPlanPanel, {
    packs,
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    busy: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    onDone: () => {},
  })
  byTestId(planHarness.tree, 'query-plan-preview').props.onClick()
  await flush(planHarness)
  await planHarness.settle(4)
  const histogram = textOf(byTestId(planHarness.tree, 'query-plan-reject-histogram'))
  assert.ok(histogram.includes('非买家需求（噪声）×57'))
  assert.ok(histogram.includes('攻略分享/非买家×8'))
  assert.ok(histogram.includes('活动时间已过期×2'))
  assert.ok(histogram.includes('人工拒绝×2'))
  assert.ok(histogram.includes('与任务需求不匹配×2'))
  const planText = textOf(byTestId(planHarness.tree, 'query-plan-result'))
  assert.ok(planText.includes('拒因 非买家需求（噪声） ×57'))
  assert.ok(planText.includes('追加买家线索词'))
  assert.ok(planText.includes('拒因 活动时间已过期 ×2'))
  assert.ok(planText.includes('保持查询不变'))
  for (const raw of ['semantic_classification', 'semantic_window', 'event_date_expired', 'human_reject', 'task_mismatch', 'no_change', 'append_buyer_cue']) {
    assert.equal(planText.includes(raw), false, raw)
  }
})

function insightsData(clientName, options) {
  const opts = options || {}
  return {
    workspace: {
      storage: {
        mode: 'agency',
        workspace: 'agency/' + clientName,
        client: clientName,
        db_size_bytes: 4096,
      },
      paths: [],
      exports: [],
    },
    status: { status: { funnel: {} } },
    readiness: {
      judge: opts.judge || { available: true, real_model_ready: false },
      risk: opts.risk || {},
      sources: opts.sources || [],
      sinks: opts.sinks || [],
      real_integrations_ready: false,
    },
    packs: [],
  }
}

test('Source, risk and LLM failure labels always render Chinese, never raw backend enums', async () => {
  const client = loadClient(null, simpleReact())
  assert.equal(client.sourceStatusLabel({ available: false, status: 'request_limit_reached' }, false), '已达请求上限')
  assert.equal(client.sourceStatusLabel({ available: false, status: 'cooldown' }, false), '失败冷却中')
  assert.equal(client.sourceStatusLabel({ available: false, status: 'future_unknown_status' }, false), '当前不可用')
  assert.equal(client.sourceStatusLabel({ available: true, status: 'ready' }, false), '可用')
  assert.equal(client.riskReasonLabel('daily_limit'), '今日轮次限额已用尽')
  assert.equal(client.riskReasonLabel('cooldown'), '失败冷却中')
  assert.equal(client.riskReasonLabel('wall'), '风控熔断')
  assert.equal(client.riskReasonLabel('future_unknown_reason'), '已触发风控保护（需人工确认）')
  assert.equal(client.llmErrorLabel('PROBE_FAILED'), '端点未返回有效连通响应')
  assert.equal(client.llmErrorLabel('TIMEOUT'), '连接超时')
  assert.equal(client.llmErrorLabel('http_502'), '模型接口返回 HTTP 502 错误')
  assert.equal(client.llmErrorLabel('FUTURE_RAW_CODE'), '连通检测未通过')
  assert.equal(client.llmFailureLabel({ message: 'PROBE_FAILED' }), '端点未返回有效连通响应')
  assert.equal(client.llmFailureLabel({ message: 'PROBE_FAILED：detail' }), '端点未返回有效连通响应')
  assert.equal(client.llmFailureLabel({ message: 'http_502' }), '模型接口返回 HTTP 502 错误')
  assert.equal(client.llmFailureLabel({ message: 'FETCH_ERROR' }), '连通检测未通过')
  assert.equal(client.llmFailureLabel(new Error('Failed to fetch')), '网络异常或端点不可达')
  assert.equal(client.budgetDraftFromSource({ budget: { budget_cents: 0, budget_usd: '0.00' } }), '')
  assert.equal(client.budgetDraftFromSource({ budget: { budget_cents: 42, budget_usd: '0.42' } }), '0.42')

  const fetchCalls = []
  const notices = []
  const harness = createHookHarness()
  const fetchImpl = (path, init) => {
    fetchCalls.push({ path, method: (init && init.method) || 'GET' })
    if (String(path).includes('/settings/test-llm')) {
      return responseOf({
        ok: false,
        configured: true,
        reachable: false,
        error_code: 'PROBE_FAILED',
        error: 'PROBE_FAILED',
        latency_ms: 0,
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const mounted = loadClient(fetchImpl, harness.react)
  const data = insightsData('client_alpha', {
    sources: [
      { id: 'sample', label: '离线样例（合成素材）', available: true, configured: true, status: 'ready' },
      {
        id: 'bsk',
        label: 'BSK 免费只读线',
        available: false,
        configured: true,
        status: 'cooldown',
        reason: 'cooldown_active',
      },
      {
        id: 'tikhub',
        label: 'TikHub 付费线',
        available: false,
        configured: true,
        enabled: true,
        status: 'request_limit_reached',
        reason: 'request_limit_reached',
        budget: { budget_cents: 4200, budget_usd: '0.42', spent_usd: '0.00', reserved_usd: '0.00', available_usd: '0.42' },
      },
    ],
    risk: {
      blocked_reason: 'daily_limit',
      daily_limit: 10,
      rounds_today: 10,
      cooldown_s: 0,
      risk_hits: 0,
      wall_reason: null,
    },
    judge: { available: true, real_model_ready: false, detail: '未检测到可用的真实模型配置' },
  })
  harness.mount(mounted.InsightsView, {
    data,
    scopeKey: 'agency/client_alpha::client_alpha',
    busy: false,
    switchingClient: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: (notice) => notices.push(notice),
    selectedPackKey: '',
    onSelectPackKey: () => {},
  })
  await harness.settle(2)
  const before = textOf(harness.tree)
  assert.ok(before.includes('已达请求上限'))
  assert.ok(before.includes('已阻断：今日轮次限额已用尽'))
  assert.ok(before.includes('阻断原因：今日轮次限额已用尽'))
  for (const raw of ['request_limit_reached', 'daily_limit', 'STATE_ABNORMAL']) {
    assert.equal(before.includes(raw), false, raw)
  }
  let judgeChip = null
  walk(harness.tree, (node) => {
    if (
      node.props &&
      typeof node.props.className === 'string' &&
      node.props.className.indexOf('ds-chip ') === 0 &&
      textOf(node) === '真实判官'
    ) {
      judgeChip = node
    }
  })
  assert.ok(judgeChip)
  assert.ok(judgeChip.props.className.includes('ds-chip-warn'))
  assert.equal(judgeChip.props.className.includes('ds-chip-ok'), false)

  byTestId(harness.tree, 'test-llm').props.onClick()
  await harness.settle(6)
  const after = textOf(harness.tree)
  assert.equal(after.includes('PROBE_FAILED'), false)
  assert.equal(findByTestId(harness.tree, 'test-llm-result').length, 0)
  const lastNotice = notices[notices.length - 1]
  assert.ok(lastNotice && lastNotice.kind === 'error')
  assert.ok(lastNotice.text.includes('端点未返回有效连通响应'))
  assert.equal(lastNotice.text.includes('PROBE_FAILED'), false)
  assert.equal(fetchCalls.filter((call) => call.path.includes('/settings/test-llm')).length, 1)
})

test('PushCard confirmation is scoped to workspace/client and cannot authorize across a scope switch', async () => {
  let actCalls = 0
  const harness = createHookHarness()
  const client = loadClient(
    () => {
      throw new Error('PushCard guard test must not issue a request')
    },
    harness.react,
  )
  const item = {
    lead_code: 'DS-SCOPE-PUSH',
    status: 'awaiting_authorize',
    content_revision: 'rev-same',
    task_id: 'task-same',
    batch_id: 'batch-same',
    text: '跨客户端确认隔离样例',
    quote: '跨客户端确认隔离样例',
    source_url: 'https://www.xiaohongshu.com/explore/x',
    target: '',
    simulated: true,
    real_outbound: false,
    can_execute: false,
    can_authorize: true,
    can_cancel: true,
  }
  const baseProps = {
    item,
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    scopeKey: 'agency/client_alpha::client_alpha',
    busy: false,
    switchingClient: false,
    act: () => {
      actCalls += 1
      return Promise.resolve(null)
    },
  }
  harness.mount(client.PushCard, baseProps)
  await harness.settle(2)
  byTestId(harness.tree, 'push-confirm-open-DS-SCOPE-PUSH').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-SCOPE-PUSH').length, 1)

  // Same lead code, revision, task and status, but a different client scope.
  harness.props = Object.assign({}, baseProps, {
    scopeKey: 'agency/client_beta::client_beta',
  })
  harness.rerender()
  await harness.settle(2)
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-SCOPE-PUSH').length, 0)
  assert.equal(actCalls, 0)

  harness.props = Object.assign({}, harness.props, { switchingClient: true })
  harness.rerender()
  const openButton = byTestId(harness.tree, 'push-confirm-open-DS-SCOPE-PUSH')
  assert.equal(openButton.props.disabled, true)
  openButton.props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-SCOPE-PUSH').length, 0)
  assert.equal(actCalls, 0)
})

test('InsightsView clears budget draft and LLM result on scope switch and blocks mutations while switching', async () => {
  const fetchCalls = []
  let actCalls = 0
  const notices = []
  const fetchImpl = (path, init) => {
    fetchCalls.push({ path, method: (init && init.method) || 'GET' })
    if (String(path).includes('/settings/test-llm')) {
      return responseOf({
        ok: true,
        configured: true,
        reachable: true,
        latency_ms: 12,
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const dataA = insightsData('client_alpha', {
    sources: [
      { id: 'tikhub', label: 'TikHub 付费线', available: false, configured: false, enabled: false, status: 'disabled', budget: { budget_cents: 0, budget_usd: '0.00' } },
    ],
  })
  const baseProps = {
    data: dataA,
    scopeKey: 'agency/client_alpha::client_alpha',
    busy: false,
    switchingClient: false,
    nonce: 0,
    act: (operation, message) => {
      actCalls += 1
      return Promise.resolve()
        .then(operation)
        .then((doc) => {
          if (typeof message === 'function') message(doc)
          return doc
        })
    },
    setNotice: (notice) => notices.push(notice),
    selectedPackKey: '',
    onSelectPackKey: () => {},
  }
  harness.mount(client.InsightsView, baseProps)
  await harness.settle(2)
  fetchCalls.length = 0
  byTestId(harness.tree, 'tikhub-budget-input').props.onChange({ target: { value: '9.99' } })
  harness.rerender()
  assert.equal(byTestId(harness.tree, 'tikhub-budget-input').props.value, '9.99')

  harness.props = Object.assign({}, baseProps, { switchingClient: true })
  harness.rerender()
  const llmButton = byTestId(harness.tree, 'test-llm')
  const openButton = byTestId(harness.tree, 'tikhub-open')
  assert.equal(llmButton.props.disabled, true)
  assert.equal(openButton.props.disabled, true)
  llmButton.props.onClick()
  openButton.props.onClick()
  await harness.settle(2)
  assert.equal(fetchCalls.length, 0)
  assert.equal(actCalls, 0)

  harness.props = Object.assign({}, baseProps, { switchingClient: false })
  harness.rerender()
  byTestId(harness.tree, 'test-llm').props.onClick()
  await harness.settle(6)
  assert.equal(findByTestId(harness.tree, 'test-llm-result').length, 1)
  assert.equal(fetchCalls.filter((call) => call.path.includes('/settings/test-llm')).length, 1)

  harness.props = Object.assign({}, baseProps, {
    data: insightsData('client_beta', {
      sources: [
        { id: 'tikhub', label: 'TikHub 付费线', available: false, configured: false, enabled: false, status: 'disabled', budget: { budget_cents: 0, budget_usd: '0.00' } },
      ],
    }),
    scopeKey: 'agency/client_beta::client_beta',
  })
  harness.rerender()
  await harness.settle(2)
  assert.equal(byTestId(harness.tree, 'tikhub-budget-input').props.value, '')
  assert.equal(findByTestId(harness.tree, 'test-llm-result').length, 0)
})

test('Review, drawer, leads and preference mutations respect switchingClient', async () => {
  // ReviewView rejudge button is disabled and handler is a no-op.
  let reviewActCalls = 0
  const reviewHarness = createHookHarness()
  const reviewClient = loadClient(null, reviewHarness.react)
  reviewHarness.mount(reviewClient.ReviewView, {
    data: {
      packs: [],
      queue: { queue: [], count: 1 },
      leadsPending: [],
      deliveries: { items: [], targets: [] },
      status: { status: { funnel: { pending_review: 0, pending_push: 0, rejected_human: 0, rejected_auto: 0 } } },
    },
    busy: false,
    switchingClient: true,
    act: () => {
      reviewActCalls += 1
    },
    loading: false,
    onOpenLead: () => {},
  })
  const rejudge = byTestId(reviewHarness.tree, 'rejudge-run')
  assert.equal(rejudge.props.disabled, true)
  rejudge.props.onClick()
  await reviewHarness.settle(2)
  assert.equal(reviewActCalls, 0)

  // LeadDrawer review actions are disabled and never call back.
  let drawerReviews = 0
  const drawerHarness = createHookHarness()
  const drawerClient = loadClient(null, drawerHarness.react)
  drawerHarness.mount(drawerClient.LeadDrawer, {
    lead: REVIEW_LEAD,
    packs: [],
    busy: false,
    switchingClient: true,
    onClose: () => {},
    onReview: () => {
      drawerReviews += 1
    },
  })
  const passButton = byTestId(drawerHarness.tree, 'review-pass')
  const rejectButton = byTestId(drawerHarness.tree, 'review-reject')
  assert.equal(passButton.props.disabled, true)
  assert.equal(rejectButton.props.disabled, true)
  passButton.props.onClick()
  rejectButton.props.onClick()
  assert.equal(drawerReviews, 0)

  // Leads library export never fires while switching.
  let leadsActCalls = 0
  const leadsHarness = createHookHarness()
  const leadsCalls = []
  const leadsClient = loadClient(leadsFetch(leadsCalls), leadsHarness.react)
  leadsHarness.mount(
    leadsClient.LeadsView,
    leadsProps({
      switchingClient: true,
      act: () => {
        leadsActCalls += 1
      },
    }),
  )
  await flush(leadsHarness)
  const exportCsv = byTestId(leadsHarness.tree, 'export-csv')
  const exportHtml = byTestId(leadsHarness.tree, 'export-html')
  assert.equal(exportCsv.props.disabled, true)
  assert.equal(exportHtml.props.disabled, true)
  exportCsv.props.onClick()
  exportHtml.props.onClick()
  assert.equal(leadsActCalls, 0)

  // Preferences save/clear never fire while switching even when bound.
  let prefActCalls = 0
  const prefHarness = createHookHarness()
  const prefClient = loadClient(
    (path) => {
      if (String(path).includes('/packs/design/preferences')) {
        return responseOf({
          ok: true,
          workspace: 'agency/client_alpha',
          client: 'client_alpha',
          pack: { name: 'design', version: '1.0.0' },
          preferences: {
            work_mode: 'any',
            contract_entity: 'any',
            excluded_subtypes: [],
            min_budget_note: '',
            extra_exclusions: [],
          },
          fields: [],
          suggestions: [],
          overrides: { feedback_hints: [], feedback_exclude: [], has_override: false },
        })
      }
      return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
    },
    prefHarness.react,
  )
  prefHarness.mount(prefClient.PreferencesPanel, {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'agency/client_alpha::client_alpha',
    expectedWorkspace: 'agency/client_alpha',
    expectedClient: 'client_alpha',
    busy: false,
    switchingClient: true,
    nonce: 0,
    act: () => {
      prefActCalls += 1
    },
    setNotice: () => {},
  })
  await prefHarness.settle(6)
  const savePref = byTestId(prefHarness.tree, 'preferences-save')
  const clearPref = byTestId(prefHarness.tree, 'preferences-clear')
  assert.equal(savePref.props.disabled, true)
  assert.equal(clearPref.props.disabled, true)
  savePref.props.onClick()
  clearPref.props.onClick()
  assert.equal(prefActCalls, 0)
})

test('DeepSalePanel cross-client refresh remounts views and drops a pending push confirmation', async () => {
  const pushItem = {
    lead_code: 'DS-CROSS-PUSH',
    status: 'awaiting_authorize',
    content_revision: 'rev-cross',
    task_id: 'task-cross',
    batch_id: 'batch-cross',
    text: '跨工作区确认隔离',
    quote: '跨工作区确认隔离',
    source_url: 'https://www.xiaohongshu.com/explore/x',
    target: '',
    simulated: true,
    real_outbound: false,
    can_execute: false,
    can_authorize: true,
    can_cancel: true,
  }
  const state = {
    workspace: 'agency/client_alpha',
    client: 'client_alpha',
    calls: [],
  }
  const identity = () => ({ workspace: state.workspace, client: state.client })
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    state.calls.push({ path, method, body })
    const endpoint = String(path).split('?')[0].replace('/deepsale/api/v1', '')
    if (endpoint === '/status') {
      return responseOf(
        Object.assign({}, identity(), {
          status: {
            funnel: { pending_review: 0, pending_push: 1, rejected_human: 0, rejected_auto: 0 },
          },
        }),
      )
    }
    if (endpoint === '/packs') {
      return responseOf(
        Object.assign({}, identity(), {
          packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
        }),
      )
    }
    if (endpoint === '/runs') return responseOf(Object.assign({}, identity(), { runs: [] }))
    if (endpoint === '/rejudge/queue') return responseOf(Object.assign({}, identity(), { queue: [], count: 0 }))
    if (endpoint === '/deliveries') {
      return responseOf(
        Object.assign({}, identity(), {
          items: [pushItem],
          targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
        }),
      )
    }
    if (endpoint === '/leads') return responseOf(Object.assign({}, identity(), { leads: [] }))
    if (endpoint === '/workspace') {
      return responseOf(
        Object.assign({}, identity(), {
          storage: {
            mode: 'agency',
            workspace: state.workspace,
            client: state.client,
            db_size_bytes: 4096,
          },
          paths: [],
          exports: [],
        }),
      )
    }
    if (endpoint === '/readiness') {
      return responseOf(
        Object.assign({}, identity(), {
          sources: [],
          risk: {},
          judge: { available: true, real_model_ready: false },
          sinks: [],
          real_integrations_ready: false,
        }),
      )
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle(4)
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-DS-CROSS-PUSH').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-open-DS-CROSS-PUSH').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-CROSS-PUSH').length, 1)

  state.workspace = 'agency/client_beta'
  state.client = 'client_beta'
  const refreshButton = byTestId(harness.tree, 'refresh-all')
  assert.ok(refreshButton)
  assert.equal(refreshButton.props.disabled, false)
  refreshButton.props.onClick()
  await harness.settle(16)
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-CROSS-PUSH').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)
  assert.ok(textOf(harness.tree).includes('agency/client_beta'))
  assert.equal(textOf(harness.tree).includes('agency/client_alpha'), false)
  assert.equal(
    state.calls.filter((call) => call.method === 'POST' && /deliveries\/(authorize|.*\/execute|cancel)/.test(call.path)).length,
    0,
  )

  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle(4)
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-CROSS-PUSH').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)
  byTestId(harness.tree, 'push-DS-CROSS-PUSH').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-open-DS-CROSS-PUSH').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-CROSS-PUSH').length, 1)
})

test('DeepSalePanel fails closed and clears stale scope data on mixed-scope responses or refresh failure', async () => {
  const base = panelRouter([])
  let mode = 'ok'
  const fetchImpl = (path, init) => {
    const endpoint = String(path).split('?')[0].replace('/deepsale/api/v1', '')
    if (mode === 'fail') {
      return Promise.resolve({
        ok: false,
        status: 503,
        json: () => Promise.resolve({ ok: false, error: 'backend_down' }),
      })
    }
    if (mode === 'mismatch' && endpoint === '/status') {
      return responseOf({
        ok: true,
        workspace: 'agency/client_beta',
        client: 'client_beta',
        status: { funnel: {} },
      })
    }
    return base.fetchImpl(path, init)
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  assert.equal(findByTestId(harness.tree, 'view-tasks').length, 1)

  mode = 'mismatch'
  byTestId(harness.tree, 'refresh-all').props.onClick()
  await harness.settle(12)
  assert.equal(findByTestId(harness.tree, 'view-tasks').length, 0)
  assert.ok(textOf(harness.tree).includes('工作区/客户端响应不一致'))

  mode = 'ok'
  byTestId(harness.tree, 'refresh-all').props.onClick()
  await harness.settle(12)
  assert.equal(findByTestId(harness.tree, 'view-tasks').length, 1)

  mode = 'fail'
  byTestId(harness.tree, 'refresh-all').props.onClick()
  await harness.settle(12)
  assert.equal(findByTestId(harness.tree, 'view-tasks').length, 0)
  const failedText = textOf(harness.tree)
  assert.ok(failedText.includes('DeepSale 引擎查询失败'))
  assert.ok(failedText.includes('不会显示旧缓存'))
})

test('Default UI error notices humanize backend codes, internal IDs and network failures', async () => {
  const client = loadClient(null, simpleReact())
  assert.equal(
    client.errorText({ code: 'judge_not_configured', detail: 'missing_required_config:DEEPSALE_LLM_BASE_URL' }),
    '真实判官模型尚未配置完成；请先在设置完成模型配置',
  )
  assert.equal(
    client.errorText({ code: 'run_in_progress', detail: 'run-0123456789abcdef' }),
    '已有跑批正在进行，请等待结束或先停止当前跑批',
  )
  assert.equal(
    client.errorText({ code: 'risk_blocked', detail: 'wall: environment_error:bsk_cli_exit' }),
    '触发风控保护，当前操作已阻断；请确认风控状态后由人工处理',
  )
  assert.equal(
    client.errorText({ code: 'invalid_options', detail: 'small_trial_quote_stale' }),
    '小批试跑报价已变化；请刷新页面确认最新单价与本批费用上限后重试',
  )
  assert.equal(
    client.errorText({ code: 'invalid_options', detail: 'small_trial_quote_invalid' }),
    '小批试跑报价无效；请刷新页面确认最新单价与本批费用上限后重试',
  )
  assert.equal(
    client.errorText({ code: 'invalid_options', detail: 'small_trial_quote_required' }),
    '小批试跑需要先确认报价；请刷新页面确认最新单价与本批费用上限后重试',
  )
  assert.equal(
    client.errorText({ code: 'invalid_options', detail: 'other_machine_option_reason' }),
    '启动选项已失效或发生变化，请刷新后重新确认',
  )
  assert.equal(client.errorText({ code: 'unauthorized_actor' }), '仅人工显式操作可执行该动作')
  assert.ok(
    client
      .errorText({ code: 'small_trial_quote_stale' })
      .includes('请刷新页面确认最新单价与本批费用上限后重试'),
  )
  assert.equal(client.errorText(new Error('Failed to fetch')), '无法连接本地 DeepSale 引擎，请确认引擎运行正常后重试')
  assert.equal(client.errorText(new Error('copy failed')), '请手动选择文本复制')
  assert.equal(client.errorText(new Error('空内容')), '没有可复制的内容')
  const unknown = client.errorText({ code: 'future_backend_code', detail: 'run-abcdef0123456789' })
  assert.ok(/[一-鿿]/.test(unknown))
  assert.equal(unknown.includes('future_backend_code'), false)
  assert.equal(unknown.includes('run-abcdef'), false)

  // Task start failure: backend 409 judge_not_configured + machine detail never reach the notice bar.
  const base = panelRouter([])
  let mode = 'start-fail'
  const fetchImpl = (path, init) => {
    const endpoint = String(path).split('?')[0].replace('/deepsale/api/v1', '')
    const method = (init && init.method) || 'GET'
    if (mode === 'start-fail' && endpoint === '/runs' && method === 'POST') {
      return responseOf(
        { ok: false, error: 'judge_not_configured', detail: 'missing_required_config:DEEPSALE_LLM_BASE_URL' },
        409,
      )
    }
    if (mode === 'refresh-fail' && endpoint === '/status') {
      return responseOf({ ok: false, error: 'engine_unreachable', detail: 'fetch failed' }, 502)
    }
    return base.fetchImpl(path, init)
  }
  const harness = createHookHarness()
  const mounted = loadClient(fetchImpl, harness.react)
  harness.mount(mounted.DeepSalePanel, {})
  await harness.settle(12)
  byTestId(harness.tree, 'start-run').props.onClick()
  await harness.settle(16)
  const startNotice = textOf(byTestId(harness.tree, 'notice'))
  assert.ok(startNotice.includes('真实判官模型尚未配置完成'))
  for (const raw of ['judge_not_configured', 'missing_required_config', 'DEEPSALE_LLM_BASE_URL']) {
    assert.equal(startNotice.includes(raw), false, raw)
  }

  mode = 'refresh-fail'
  byTestId(harness.tree, 'refresh-all').props.onClick()
  await harness.settle(12)
  const refreshFailText = textOf(harness.tree)
  assert.ok(refreshFailText.includes('无法连接本地 DeepSale 引擎'))
  for (const raw of ['engine_unreachable', 'fetch failed']) {
    assert.equal(refreshFailText.includes(raw), false, raw)
  }

  // Leads filter load failure uses the same humanized error path.
  const leadsHarness = createHookHarness()
  const leadsClient = loadClient(
    () => responseOf({ ok: false, error: 'unknown_path', detail: '/leads' }, 404),
    leadsHarness.react,
  )
  leadsHarness.mount(leadsClient.LeadsView, leadsProps())
  await flush(leadsHarness)
  const leadsText = textOf(leadsHarness.tree)
  assert.ok(leadsText.includes('筛选失败：本地服务接口不可用'))
  assert.equal(leadsText.includes('unknown_path'), false)

  // Preferences load failure and query-plan preview failure stay Chinese-only.
  const prefHarness = createHookHarness()
  const prefClient = loadClient(
    () => responseOf({ ok: false, error: 'invalid_pack', detail: 'design@1.0.0' }, 400),
    prefHarness.react,
  )
  prefHarness.mount(prefClient.PreferencesPanel, {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'agency/client_alpha::client_alpha',
    expectedWorkspace: 'agency/client_alpha',
    expectedClient: 'client_alpha',
    busy: false,
    switchingClient: false,
    nonce: 0,
    act: () => Promise.resolve(),
    setNotice: () => {},
  })
  await prefHarness.settle(6)
  const prefText = textOf(prefHarness.tree)
  assert.ok(prefText.includes('偏好读取失败：行业包信息无效'))
  assert.equal(prefText.includes('invalid_pack'), false)

  const planHarness = createHookHarness()
  const planClient = loadClient(
    () => responseOf({ ok: false, error: 'invalid_options', detail: 'small_trial_quote_stale' }, 409),
    planHarness.react,
  )
  planHarness.mount(planClient.QueryPlanPanel, {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    busy: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    onDone: () => {},
  })
  byTestId(planHarness.tree, 'query-plan-preview').props.onClick()
  await flush(planHarness)
  const planText = textOf(planHarness.tree)
  assert.ok(planText.includes('调词计划失败：小批试跑报价已变化；请刷新页面确认最新单价与本批费用上限后重试'))
  assert.equal(planText.includes('invalid_options'), false)
  assert.equal(planText.includes('small_trial_quote_stale'), false)
})

test('P2B-1-Fix50: task pending counts live, review jump filters by task, rerun keeps source, diagnostics humanize and query-plan wording is honest', async () => {
  const client = loadClient(null, simpleReact())
  assert.ok(client.runErrorLabel('environment_error: bsk_cli_exit [command=status exit=2 detail=daemon_not_running]').includes('BSK 守护进程未运行'))
  assert.ok(client.runErrorLabel('environment_error: bsk_cli_exit [command=status exit=1]').includes('BSK 命令执行失败'))
  assert.ok(client.runErrorLabel('tikhub_comments_failed: auth_failed:http_403').includes('TikHub 鉴权失败'))
  assert.equal(client.runErrorLabel('some_unknown_thing'), '')
  assert.equal(client.defaultRunSource({ sources: [{ id: 'bsk', available: true }], risk: {} }), 'bsk')
  assert.equal(client.defaultRunSource({ sources: [{ id: 'bsk', available: true }], risk: { wall: true } }), 'sample')
  assert.equal(client.defaultRunSource({ sources: [{ id: 'bsk', available: false }], risk: {} }), 'sample')

  const packs = [{ name: 'dental', version: '1.0.0', display_name: '口腔', source: 'workspace' }]
  const runs = [
    { run_id: 'run-old', task_id: 'task-old', pack: { name: 'dental', version: '1.0.0' }, source: 'bsk', status: 'completed', stage: 'completed', created_at: '2026-12-23T18:13:36+08:00', counts: { pending_review: 7, leads_total: 101 } },
    { run_id: 'run-new', task_id: 'task-new', pack: { name: 'dental', version: '1.0.0' }, source: 'bsk', status: 'completed', stage: 'completed', created_at: '2026-12-23T23:19:18+08:00', counts: { pending_review: 16, leads_total: 132 } },
  ]
  const livePending = Array.from({ length: 13 }, (_, index) => ({
    lead_id: 'live-' + index,
    lead_code: 'DS-' + String(100 + index),
    task_id: 'task-new',
    state: 'pending_review',
    object_type: 'post',
    text: '待审线索 ' + index,
  }))
  let openedTask = null
  const tasksHarness = createHookHarness()
  const tasksClient = loadClient(null, tasksHarness.react)
  tasksHarness.mount(tasksClient.TasksView, {
    data: { packs, runs, leads: livePending, leadsPending: livePending, readiness: { sources: [], risk: {} } },
    busy: false,
    act: () => Promise.resolve(),
    loading: false,
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'dental@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'self-hosted/default',
    onOpenReview: (taskId) => { openedTask = taskId },
  })
  const tasksText = textOf(tasksHarness.tree)
  assert.ok(tasksText.includes('审核第 1 批 · 13 条'))
  assert.equal(tasksText.includes('审核第 1 批 · 16 条'), false)
  assert.equal(textOf(byTestId(tasksHarness.tree, 'batch-metric-pending')), '13')
  assert.ok(tasksText.includes('跑批时快照待审核 16 条，当前实际待审核 13 条'))
  byTestId(tasksHarness.tree, 'open-review-task').props.onClick()
  assert.equal(openedTask, 'task-new')
  byTestId(tasksHarness.tree, 'rerun-task').props.onClick()
  const composerTree = tasksHarness.rerender()
  assert.equal(byTestId(composerTree, 'source-select').props.value, 'bsk')
  assert.ok(textOf(composerTree).includes('数据源与高级选项（当前：BSK 免费只读线）'))

  let cleared = 0
  const reviewLeads = [
    { lead_id: 'a1', lead_code: 'DS-A1', task_id: 'task-old', state: 'pending_review', text: 'A 线索' },
    { lead_id: 'b1', lead_code: 'DS-B1', task_id: 'task-new', state: 'pending_review', text: 'B 线索 1' },
    { lead_id: 'b2', lead_code: 'DS-B2', task_id: 'task-new', state: 'pending_review', text: 'B 线索 2' },
  ]
  const reviewHarness = createHookHarness()
  const reviewClient = loadClient(null, reviewHarness.react)
  const reviewProps = {
    data: {
      queue: { queue: [], count: 0 },
      leadsPending: reviewLeads,
      deliveries: { items: [], targets: [] },
      status: { status: { funnel: { pending_review: 3 } } },
    },
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: () => Promise.resolve(),
    loading: false,
    taskFilter: 'task-new',
    onOpenLead: () => {},
    onClearTaskFilter: () => { cleared += 1 },
  }
  reviewHarness.mount(reviewClient.ReviewView, reviewProps)
  let reviewText = textOf(reviewHarness.tree)
  assert.ok(reviewText.includes('仅显示所选任务的待审核线索（当前 2 条）'))
  assert.equal(reviewText.includes('task-new'), false)
  assert.equal(byTestId(reviewHarness.tree, 'review-task-filter').props['data-task-id'], 'task-new')
  assert.equal(findByTestId(reviewHarness.tree, 'flow-lead-DS-A1').length, 0)
  assert.equal(findByTestId(reviewHarness.tree, 'flow-lead-DS-B1').length, 1)
  byTestId(reviewHarness.tree, 'review-task-filter-clear').props.onClick()
  assert.equal(cleared, 1)
  reviewHarness.props = Object.assign({}, reviewProps, { taskFilter: '' })
  reviewText = textOf(reviewHarness.rerender())
  assert.equal(findByTestId(reviewHarness.tree, 'flow-lead-DS-A1').length, 1)
  assert.equal(reviewText.includes('仅显示任务'), false)

  const planNotices = []
  const planHarness = createHookHarness()
  const planClient = loadClient(
    () =>
      responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        plan: {
          pack: { name: 'dental', version: '1.0.0' },
          goal: '',
          city: '',
          base_queries: ['口腔 种植'],
          queries: ['口腔 种植'],
          reject_histogram: {},
          tuning: [],
        },
      }),
    planHarness.react,
  )
  planHarness.mount(planClient.QueryPlanPanel, {
    packs,
    selectedPackKey: 'dental@1.0.0',
    onSelectPackKey: () => {},
    busy: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    onDone: (message) => planNotices.push(message),
  })
  const planIntroText = textOf(planHarness.tree)
  assert.ok(planIntroText.includes('填写目标且已配置模型时，预览生成检索词会调用模型'))
  assert.equal(planIntroText.includes('不调用模型'), false)
  byTestId(planHarness.tree, 'query-plan-preview').props.onClick()
  await flush(planHarness)
  assert.ok(planNotices[planNotices.length - 1].includes('如填写目标且已配置模型，生成检索词会调用模型'))
  assert.equal(planNotices[planNotices.length - 1].includes('不调用模型'), false)

  assert.ok(sourceCode.includes('ds-leads-table'))
  assert.ok(sourceCode.includes('@container dsroot (max-width: 900px)'))
})

test('Round 3 P1-1: LeadsView failure hides cached rows and stats, offers retry, and keeps error codes distinct', async () => {
  let mode = 'fail'
  const calls = []
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push(url)
    if (mode === 'fail') return responseOf({ ok: false, error: 'response_too_large' }, 502)
    if (mode === 'identity') return responseOf({ ok: false, error: 'identity_mismatch' }, 502)
    return responseOf({
      ok: true,
      workspace: 'agency/client_alpha',
      client: 'client_alpha',
      leads: [LEADS_DATA[1]],
    })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.LeadsView, leadsProps())
  await harness.settle(8)
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 0)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-C3').length, 0)
  const errorNode = byTestId(harness.tree, 'leads-error')
  assert.ok(errorNode)
  assert.match(textOf(errorNode), /返回数据过大/)
  assert.equal(textOf(harness.tree).includes('身份不一致'), false)
  assert.equal(findByTestId(harness.tree, 'leads-summary').length, 0)
  assert.equal(textOf(harness.tree).includes('库内 3 条'), false)
  assert.equal(textOf(harness.tree).includes('当前筛选 3 条'), false)
  assert.ok(byTestId(harness.tree, 'leads-retry'))

  // Retry after the backend recovers renders only the real response rows.
  mode = 'ok'
  const beforeRetry = calls.length
  byTestId(harness.tree, 'leads-retry').props.onClick()
  await flush(harness)
  assert.ok(calls.length > beforeRetry)
  assert.equal(findByTestId(harness.tree, 'leads-error').length, 0)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  assert.ok(byTestId(harness.tree, 'leads-summary'))

  // A real identity mismatch keeps its specific error wording and still shows no cached rows.
  mode = 'identity'
  byTestId(harness.tree, 'leads-include-rejected').props.onChange({ target: { checked: false } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 0)
  assert.match(textOf(byTestId(harness.tree, 'leads-error')), /身份不一致/)
  assert.equal(findByTestId(harness.tree, 'leads-summary').length, 0)
})

function archiveReviewProps(overrides) {
  return Object.assign(
    {
      data: {
        packs: [],
        queue: { queue: [], count: 0 },
        leadsPending: [],
        deliveries: { items: [], targets: [] },
        status: {
          status: {
            funnel: { pending_review: 0, rejected_human: 60, rejected_auto: 61, feedback: {} },
          },
        },
      },
      busy: false,
      switchingClient: false,
      scopeKey: 'agency/client_alpha::client_alpha',
      act: () => Promise.resolve(),
      loading: false,
      onOpenLead: () => {},
    },
    overrides || {},
  )
}

function archiveCallsOf(calls) {
  return calls.filter(
    (url) =>
      url.pathname === '/deepsale/api/v1/leads' &&
      (url.searchParams.get('state') === 'rejected_human' ||
        url.searchParams.get('state') === 'rejected_auto'),
  )
}

test('Round 3 P1-1: ReviewView archive failure renders only an honest error with placeholder counts, then retry restores rows', async () => {
  let mode = 'fail'
  const calls = []
  const archived = [
    {
      lead_id: 'arch-h',
      lead_code: 'DS-ARCH-H',
      task_id: 'task-new',
      state: 'rejected_human',
      decision: { reason_text: '同行广告' },
      text: '人工拒绝线索',
    },
    {
      lead_id: 'arch-a',
      lead_code: 'DS-ARCH-A',
      task_id: 'task-old',
      state: 'rejected_auto',
      reject_reason: { code: 'semantic_classification:noise', text: 'noise' },
      text: '自动拒绝线索',
    },
  ]
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push(url)
    if (url.pathname === '/deepsale/api/v1/leads') {
      if (mode === 'fail') return responseOf({ ok: false, error: 'response_too_large' }, 502)
      if (mode === 'identity') return responseOf({ ok: false, error: 'identity_mismatch' }, 502)
      const state = url.searchParams.get('state')
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: archived.filter((lead) => lead.state === state),
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = archiveReviewProps()
  harness.mount(client.ReviewView, props)
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  assert.equal(archiveCallsOf(calls).length, 2)
  const errorNode = byTestId(harness.tree, 'archive-error')
  assert.ok(errorNode)
  assert.match(textOf(errorNode), /返回数据过大/)
  assert.equal(textOf(harness.tree).includes('身份不一致'), false)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-loading').length, 0)
  // Honest placeholders on all four 环节 chips and the tabs/pipeline; never stale funnel counts.
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-rejected')).includes('—'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-B')).includes('—'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-C')).includes('—'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-D')).includes('—'))
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')).includes('121'), false)
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('—'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('—'))
  assert.equal(findByTestId(harness.tree, 'archive-machine-note').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-truncated').length, 0)
  const errorTextValue = textOf(errorNode)
  assert.equal(errorTextValue.includes('rejected_human'), false)
  assert.equal(errorTextValue.includes('rejected_auto'), false)

  // Retry succeeds -> real rows replace the error; funnel counts stay authoritative for the chips.
  mode = 'ok'
  byTestId(harness.tree, 'archive-retry').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-error').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-ARCH-H').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-ARCH-A').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')), '已拒绝121')
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('121'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('121'))
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), '本页含 61 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。')

  // A real identity failure still shows its own wording and never the empty state.
  mode = 'identity'
  harness.props = Object.assign({}, props, { taskFilter: 'task-old' })
  harness.rerender()
  await flush(harness)
  assert.match(textOf(byTestId(harness.tree, 'archive-error')), /身份不一致/)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-rejected')).includes('—'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('—'))
})

test('Round 3 P2-4/P2-5: archive effect ignores props.data churn and uses placeholders under taskFilter until loaded', async () => {
  const calls = []
  const pendingResolvers = []
  const archived = [
    { lead_id: 't-new', lead_code: 'DS-T-NEW', task_id: 'task-new', state: 'rejected_human', decision: { reason_text: '同行广告' }, text: '本任务拒绝' },
    { lead_id: 't-old', lead_code: 'DS-T-OLD', task_id: 'task-old', state: 'rejected_human', decision: { reason_text: '同行广告' }, text: '旧任务拒绝' },
  ]
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push(url)
    if (url.pathname === '/deepsale/api/v1/leads') {
      return new Promise((resolve) => {
        pendingResolvers.push({ url, resolve })
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const baseData = {
    packs: [],
    queue: { queue: [], count: 0 },
    leadsPending: [],
    deliveries: { items: [], targets: [] },
    status: { status: { funnel: { pending_review: 1, rejected_human: 60, rejected_auto: 61, feedback: {} } } },
    runs: [],
  }
  const props = archiveReviewProps({ data: baseData, taskFilter: 'task-new' })
  harness.mount(client.ReviewView, props)
  assert.equal(archiveCallsOf(calls).length, 0)
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  assert.equal(archiveCallsOf(calls).length, 2)
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('—'))
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('0'), false)
  // Pipeline archive stays on the global funnel count while the task-filtered tab waits for real rows.
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('121'))
  assert.ok(textOf(byTestId(harness.tree, 'archive-filter-rejected')).includes('—'))
  assert.ok(textOf(byTestId(harness.tree, 'review-task-filter')).includes('载入中'))

  // High-frequency props.data changes (like a live run poll) must not refetch archive requests.
  for (let index = 0; index < 4; index += 1) {
    harness.props = Object.assign({}, props, {
      data: Object.assign({}, baseData, {
        status: { status: { funnel: { pending_review: index, rejected_human: 60 + index, rejected_auto: 61, feedback: {} } } },
      }),
    })
    harness.rerender()
    await harness.settle(3)
  }
  assert.equal(archiveCallsOf(calls).length, 2)

  pendingResolvers.forEach(({ url, resolve }) => {
    const state = url.searchParams.get('state')
    resolve({
      ok: true,
      status: 200,
      json: () =>
        Promise.resolve({
          ok: true,
          workspace: 'agency/client_alpha',
          client: 'client_alpha',
          leads: archived.filter((lead) => lead.state === state && lead.task_id === 'task-new'),
        }),
    })
  })
  await flush(harness)
  assert.equal(archiveCallsOf(calls).length, 2)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-T-NEW').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-T-OLD').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('1'))
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')), '已拒绝1')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('1'), true)

  harness.props = Object.assign({}, harness.props, { data: Object.assign({}, baseData, { runs: [{ run_id: 'run-live' }] }) })
  harness.rerender()
  await harness.settle(3)
  assert.equal(archiveCallsOf(calls).length, 2)

  harness.props = Object.assign({}, harness.props, { taskFilter: 'task-old' })
  harness.rerender()
  await harness.settle(3)
  assert.equal(archiveCallsOf(calls).length, 4)
})

test('Review F1: task filter scopes push cards, sub counts, pipeline and tab counts to the selected task', async () => {
  const deliveryBase = {
    content_revision: 'rev-1',
    platform: 'xiaohongshu',
    source_url: 'https://www.xiaohongshu.com/explore/f1',
    simulated: true,
    real_outbound: false,
    can_authorize: false,
    can_execute: false,
    can_cancel: false,
    can_feedback: true,
  }
  const items = [
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-T1-PENDING',
      lead_id: 101,
      task_id: 'task-1',
      status: 'awaiting_authorize',
      text: '任务一待推送',
      quote: '任务一待推送',
      can_authorize: true,
      can_feedback: false,
      feedback: null,
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-T1-SENT',
      lead_id: 102,
      task_id: 'task-1',
      status: 'delivered',
      delivery_ref: 'd-t1-sent',
      text: '任务一已推送',
      quote: '任务一已推送',
      feedback: null,
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-T1-CONTACTED',
      lead_id: 103,
      task_id: 'task-1',
      status: 'delivered',
      delivery_ref: 'd-t1-contacted',
      text: '任务一已联系',
      quote: '任务一已联系',
      feedback: { reply: 'A', state: 'contacted' },
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-T2-PENDING',
      lead_id: 201,
      task_id: 'task-2',
      status: 'awaiting_authorize',
      text: '任务二待推送',
      quote: '任务二待推送',
      can_authorize: true,
      can_feedback: false,
      feedback: null,
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-T2-SENT',
      lead_id: 202,
      task_id: 'task-2',
      status: 'delivered',
      delivery_ref: 'd-t2-sent',
      text: '任务二已推送',
      quote: '任务二已推送',
      feedback: null,
    }),
    Object.assign({}, deliveryBase, {
      lead_code: 'DS-T2-CONTACTED',
      lead_id: 203,
      task_id: 'task-2',
      status: 'delivered',
      delivery_ref: 'd-t2-contacted',
      text: '任务二已联系',
      quote: '任务二已联系',
      feedback: { reply: 'A', state: 'contacted' },
    }),
  ]
  const data = {
    packs: [],
    queue: { queue: [], count: 0 },
    leadsPending: [
      { lead_id: 1, lead_code: 'DS-L-T1-1', task_id: 'task-1', state: 'pending_review', text: '任务一待审一' },
      { lead_id: 2, lead_code: 'DS-L-T1-2', task_id: 'task-1', state: 'pending_review', text: '任务一待审二' },
      { lead_id: 3, lead_code: 'DS-L-T2-1', task_id: 'task-2', state: 'pending_review', text: '任务二待审' },
    ],
    deliveries: { items, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
    status: {
      status: {
        funnel: {
          total_leads: 40,
          pending_review: 9,
          pending_push: 7,
          delivered_cards: 11,
          feedback: { A: 5, B: 2, C: 1, D: 3, pending_feedback: 4 },
        },
      },
    },
  }
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  const props = {
    data,
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: () => Promise.resolve(),
    loading: false,
    taskFilter: 'task-1',
    onOpenLead: () => {},
  }
  harness.mount(client.ReviewView, props)
  assert.ok(textOf(byTestId(harness.tree, 'review-task-filter')).includes('仅显示所选任务的待审核线索（当前 2 条）'))
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-review')), '待审核2')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-audit')), '2待审核')
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-L-T1-2').length, 1)
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-L-T2-1').length, 0)

  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.ok(textOf(byTestId(harness.tree, 'review-task-filter')).includes('仅显示所选任务的待推送/已推送/已联系线索（当前 3 条）'))
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-push')), '跟进中3')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-unpushed')), '1待推送')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-sent')), '2已推送')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-contacted')), '1已联系')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-unpushed')), '待推送1')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-sent')), '已推送2')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-contacted')), '已联系1')
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'unpushed')
  assert.equal(findByTestId(harness.tree, 'push-DS-T1-PENDING').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-T2-PENDING').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-T2-SENT').length, 0)

  byTestId(harness.tree, 'push-filter-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'delivered-record-d-t1-sent').length, 1)
  assert.equal(findByTestId(harness.tree, 'delivered-record-d-t1-contacted').length, 1)
  assert.equal(findByTestId(harness.tree, 'delivered-record-d-t2-sent').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-T1-PENDING').length, 0)

  byTestId(harness.tree, 'push-filter-contacted').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-DS-T1-CONTACTED').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-T2-CONTACTED').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-T1-SENT').length, 0)

  // PushView also filters its own items/counts when mounted directly with taskFilter.
  const pushHarness = createHookHarness()
  const pushClient = loadClient(null, pushHarness.react)
  pushHarness.mount(pushClient.PushView, {
    data,
    busy: false,
    loading: false,
    scopeKey: 'self-hosted/default',
    taskFilter: 'task-1',
    act: () => Promise.resolve(),
  })
  assert.equal(textOf(byTestId(pushHarness.tree, 'push-filter-unpushed')), '待推送1')
  assert.equal(textOf(byTestId(pushHarness.tree, 'push-filter-sent')), '已推送2')
  assert.equal(textOf(byTestId(pushHarness.tree, 'push-filter-contacted')), '已联系1')
  assert.equal(findByTestId(pushHarness.tree, 'push-DS-T1-PENDING').length, 1)
  assert.equal(findByTestId(pushHarness.tree, 'push-DS-T2-PENDING').length, 0)
  byTestId(pushHarness.tree, 'push-filter-sent').props.onClick()
  pushHarness.rerender()
  assert.equal(findByTestId(pushHarness.tree, 'delivered-record-d-t1-sent').length, 1)
  assert.equal(findByTestId(pushHarness.tree, 'delivered-record-d-t2-sent').length, 0)
  pushHarness.props = Object.assign({}, pushHarness.props, { taskFilter: 'task-2' })
  pushHarness.rerender()
  assert.equal(findByTestId(pushHarness.tree, 'delivered-record-d-t2-sent').length, 1)
  assert.equal(findByTestId(pushHarness.tree, 'delivered-record-d-t1-sent').length, 0)
})

test('Review F3: archive scope mismatch fails closed with error, clears rows and never leaves loading state', async () => {
  const calls = []
  let phase = 'ok'
  const goodLead = {
    lead_id: 'g1',
    lead_code: 'DS-GOOD',
    task_id: 'task-new',
    state: 'rejected_human',
    decision: { reason_text: '同行广告' },
    text: '本任务归档',
  }
  const oldLead = {
    lead_id: 'o1',
    lead_code: 'DS-OLD',
    task_id: 'task-old',
    state: 'rejected_human',
    decision: { reason_text: '同行广告' },
    text: '旧任务归档',
  }
  const badLead = {
    lead_id: 'b1',
    lead_code: 'DS-BAD-SCOPE',
    task_id: 'task-new',
    state: 'rejected_auto',
    text: '越界归档',
  }
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push(url)
    if (url.pathname === '/deepsale/api/v1/leads') {
      const state = url.searchParams.get('state')
      if (phase === 'misplaced') {
        if (state === 'rejected_human') {
          return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha', leads: [goodLead] })
        }
        return responseOf({ ok: true, workspace: 'agency/client_beta', client: 'client_beta', leads: [badLead] })
      }
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: [goodLead, oldLead].filter((lead) => lead.state === state),
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = archiveReviewProps()
  harness.mount(client.ReviewView, props)
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  assert.equal(archiveCallsOf(calls).length, 2)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-GOOD').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-OLD').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-truncated').length, 0)

  phase = 'misplaced'
  harness.props = Object.assign({}, props, { taskFilter: 'task-new' })
  harness.rerender()
  await flush(harness)
  assert.equal(archiveCallsOf(calls).length, 4)
  const errorNode = byTestId(harness.tree, 'archive-error')
  assert.ok(errorNode)
  assert.match(textOf(errorNode), /响应作用域不匹配，已丢弃/)
  assert.equal(findByTestId(harness.tree, 'archive-loading').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-GOOD').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-BAD-SCOPE').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-OLD').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'review-task-filter')).includes('归档读取失败'))
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')), '已拒绝—')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')), '已结束—')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-archive')), '—已归档')

  // Retry after the mismatched response restores same-scope rows (error cleared, items loaded).
  phase = 'ok'
  byTestId(harness.tree, 'archive-retry').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-error').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-GOOD').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-DS-OLD').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')), '已拒绝1')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')), '已结束1')
  assert.ok(textOf(byTestId(harness.tree, 'review-task-filter')).includes('（当前 1 条）'))
})

test('Review F5: archive caps at 200 rendered rows with the yellow overflow bar and keeps funnel counts on chips/tabs/pipeline', async () => {
  const calls = []
  const human = []
  for (let index = 1; index <= 300; index += 1) {
    human.push({
      lead_id: 'h-' + index,
      lead_code: 'DS-H-' + index,
      task_id: 'task-1',
      state: 'rejected_human',
      decision: { reason_text: '同行广告' },
      text: '人工拒绝 ' + index,
    })
  }
  const auto = [
    {
      lead_id: 'a-1',
      lead_code: 'DS-A-1',
      task_id: 'task-1',
      state: 'rejected_auto',
      reject_reason: { code: 'semantic_classification:noise', text: 'noise' },
      text: '自动拒绝 1',
    },
    {
      lead_id: 'a-2',
      lead_code: 'DS-A-2',
      task_id: 'task-1',
      state: 'rejected_auto',
      reject_reason: { code: 'semantic_classification:noise', text: 'noise' },
      text: '自动拒绝 2',
    },
  ]
  const feedbackBase = {
    content_revision: 'rev-1',
    task_id: 'task-1',
    platform: 'xiaohongshu',
    pack: { name: 'design', version: '1.0.0' },
    source_url: 'https://www.xiaohongshu.com/explore/f5',
    simulated: true,
    real_outbound: false,
    can_authorize: false,
    can_execute: false,
    can_cancel: false,
    can_feedback: true,
    status: 'delivered',
  }
  const fbItems = [
    Object.assign({}, feedbackBase, {
      lead_id: 501,
      lead_code: 'DS-FB-B',
      delivery_ref: 'd-b',
      title: '未联系标题',
      summary: '未联系摘要',
      text: 'B 回执 RAW-B',
      quote: 'B 回执 RAW-B',
      feedback: { reply: 'B', state: 'not_contacted' },
    }),
    Object.assign({}, feedbackBase, {
      lead_id: 502,
      lead_code: 'DS-FB-C',
      delivery_ref: 'd-c',
      title: '不感兴趣标题',
      summary: '不感兴趣摘要',
      text: 'C 回执 RAW-C',
      quote: 'C 回执 RAW-C',
      feedback: { reply: 'C', state: 'not_interested' },
    }),
    Object.assign({}, feedbackBase, {
      lead_id: 503,
      lead_code: 'DS-FB-D1',
      delivery_ref: 'd-d1',
      title: '已成单标题一',
      summary: '已成单摘要一',
      text: 'D 回执一 RAW-D1',
      quote: 'D 回执一 RAW-D1',
      feedback: { reply: 'D', state: 'deal' },
    }),
    Object.assign({}, feedbackBase, {
      lead_id: 504,
      lead_code: 'DS-FB-D2',
      delivery_ref: 'd-d2',
      title: '已成单标题二',
      summary: '已成单摘要二',
      text: 'D 回执二 RAW-D2',
      quote: 'D 回执二 RAW-D2',
      feedback: { reply: 'D', state: 'deal' },
    }),
  ]
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push(url)
    if (url.pathname === '/deepsale/api/v1/leads') {
      const state = url.searchParams.get('state')
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: state === 'rejected_human' ? human : auto,
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = archiveReviewProps({
    data: {
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      queue: { queue: [], count: 0 },
      leadsPending: [],
      deliveries: { items: fbItems, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
      status: {
        status: {
          funnel: {
            pending_review: 0,
            rejected_human: 600,
            rejected_auto: 150,
            feedback: { A: 0, B: 7, C: 8, D: 9, pending_feedback: 0 },
          },
        },
      },
    },
  })
  harness.mount(client.ReviewView, props)
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  const archiveCalls = archiveCallsOf(calls)
  assert.equal(archiveCalls.length, 2)
  archiveCalls.forEach((url) => assert.equal(url.searchParams.get('limit'), '200'))

  // Yellow overflow bar uses the funnel total for the current sub-filter; counts stay on funnel truth.
  const notice = byTestId(harness.tree, 'archive-truncated')
  assert.ok(notice)
  assert.equal(textOf(notice), '共 750 条 · 已显示前 200 条')
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), '本页含 150 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-rejected')), '已拒绝750')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-B')), '未联系7')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-C')), '不感兴趣8')
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-D')), '已成单9')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')), '已结束774')
  assert.equal(textOf(byTestId(harness.tree, 'pipeline-archive')), '774已归档')

  const rowsOf = (tree) => {
    const rows = []
    walk(tree, (node) => {
      const id = node.props && node.props['data-testid']
      if (typeof id === 'string' && id.startsWith('archive-lead-')) rows.push(id)
    })
    return rows
  }
  let rows = rowsOf(harness.tree)
  assert.equal(rows.length, 200)
  assert.equal(new Set(rows).size, 200)
  assert.equal(rows.includes('archive-lead-DS-H-1'), true)
  assert.equal(rows.includes('archive-lead-DS-H-200'), true)
  assert.equal(rows.includes('archive-lead-DS-H-201'), false)
  assert.equal(rows.includes('archive-lead-DS-A-1'), false)
  // No raw text in rejected rows either.
  assert.equal(textOf(byTestId(harness.tree, 'archive-lead-DS-H-1')).includes('人工拒绝 1'), false)

  // 未联系: 1 rendered row, funnel chip count 7, no overflow bar (7 <= 200).
  byTestId(harness.tree, 'archive-filter-B').props.onClick()
  await flush(harness)
  rows = rowsOf(harness.tree)
  assert.deepEqual(rows, ['archive-lead-DS-FB-B'])
  assert.equal(findByTestId(harness.tree, 'archive-truncated').length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-machine-note').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'archive-title-DS-FB-B')), '未联系标题')
  assert.equal(textOf(byTestId(harness.tree, 'archive-summary-DS-FB-B')), '未联系摘要')
  assert.equal(textOf(byTestId(harness.tree, 'archive-status-DS-FB-B')), '未联系')
  assert.equal(textOf(byTestId(harness.tree, 'archive-lead-DS-FB-B')).includes('RAW-B'), false)

  // 已成单: both D rows.
  byTestId(harness.tree, 'archive-filter-D').props.onClick()
  await flush(harness)
  rows = rowsOf(harness.tree)
  assert.deepEqual(rows.sort(), ['archive-lead-DS-FB-D1', 'archive-lead-DS-FB-D2'])
  assert.equal(textOf(byTestId(harness.tree, 'archive-status-DS-FB-D1')), '已成单')
  assert.equal(textOf(byTestId(harness.tree, 'archive-next-DS-FB-D1')), '已归档')

  // Back to rejected: 200-row cap + yellow bar again.
  byTestId(harness.tree, 'archive-filter-rejected').props.onClick()
  await flush(harness)
  rows = rowsOf(harness.tree)
  assert.equal(rows.length, 200)
  assert.equal(textOf(byTestId(harness.tree, 'archive-truncated')), '共 750 条 · 已显示前 200 条')
  assert.equal(findByTestId(harness.tree, 'archive-machine-note').length, 1)

  // Pack filter narrows rows and hides the funnel bar (filtered rows <= 200); counts stay unchanged.
  byTestId(harness.tree, 'archive-filter-B').props.onClick()
  await flush(harness)
  byTestId(harness.tree, 'pack-filter-travel').props.onClick()
  await flush(harness)
  assert.equal(rowsOf(harness.tree).length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-truncated').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'archive-filter-B')), '未联系7')
  byTestId(harness.tree, 'pack-filter-design').props.onClick()
  await flush(harness)
  assert.deepEqual(rowsOf(harness.tree), ['archive-lead-DS-FB-B'])
})

test('Round 3 P1-2: PushCard shows title + masked summary first, folds original text, keeps actions above details and scrolls to start', async () => {
  const scrolls = []
  const focuses = []
  const fakeNode = {
    scrollIntoView: (options) => scrolls.push(options),
    focus: (options) => focuses.push(options),
  }
  const harness = createHookHarness()
  const reactImpl = Object.assign({}, harness.react, {
    useRef: () => ({ current: fakeNode }),
  })
  const client = loadClient(null, reactImpl)
  const longTail = 'UNIQUE_RAW_TAIL_SHOULD_STAY_FOLDED_9876543210'
  const fixturePhone = ['138', '0013', '8000'].join('')
  const fixtureEmail = ['buyer.secret', 'example.com'].join('@')
  const helperPhone = ['139', '1234', '5678'].join('')
  const helperEmail = ['a', 'b.com'].join('@')
  const rawText =
    `预算有限，想找杭州装修团队。微信：wxid_secret_88888 电话：${fixturePhone} 邮箱：${fixtureEmail} 链接：https://www.xiaohongshu.com/explore/x?xsec_token=SECRETTOKEN 后面是正文。` +
    '这是一段很长的原帖正文，'.repeat(15) +
    longTail
  const item = {
    lead_code: 'DS-LONG',
    status: 'awaiting_authorize',
    content_revision: 'rev-long',
    task_id: 'task-long',
    batch_id: 'batch-long',
    title: '装修报价避坑：找杭州本地团队',
    summary: `有意向，电话 ${fixturePhone} 邮箱 ${fixtureEmail} 链接 https://www.xiaohongshu.com/explore/x?xsec_token=SECRETTOKEN 摘要完。`,
    text: rawText,
    quote: rawText,
    source_url: 'https://www.xiaohongshu.com/explore/x?xsec_token=PUSH-TOKEN',
    can_cancel: true,
    can_execute: false,
    can_authorize: true,
    target: '',
    simulated: true,
    real_outbound: false,
  }
  harness.mount(client.PushCard, {
    item,
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    busy: false,
    act: () => Promise.resolve(),
    focus: true,
    scopeKey: 'agency/client_alpha::client_alpha',
  })
  await harness.settle(2)
  assert.equal(scrolls.length, 1)
  assert.equal(scrolls[0].block, 'start')
  assert.equal(scrolls[0].behavior, 'smooth')
  assert.equal(focuses.length, 1)
  assert.equal(focuses[0].preventScroll, true)
  const root = byTestId(harness.tree, 'push-DS-LONG')
  assert.ok(root)
  const title = byTestId(harness.tree, 'push-title-DS-LONG')
  const summary = byTestId(harness.tree, 'push-summary-DS-LONG')
  assert.equal(textOf(title), '装修报价避坑：找杭州本地团队')
  assert.ok(textOf(summary).length <= 121)
  const visible = textOutsideDetails(root)
  assert.ok(visible.includes('装修报价避坑：找杭州本地团队'))
  assert.ok(visible.includes('确认授权并本地模拟'))
  assert.ok(visible.includes('取消/撤出待推送'))
  assert.ok(visible.includes('本地模拟出口 · 无真实外发'))
  assert.ok(visible.includes('不会发生任何外发'))
  assert.ok(visible.includes('联系方式已折叠'))
  assert.ok(visible.includes('有意向'))
  assert.equal(visible.includes('预算有限'), false)
  assert.equal(visible.includes('这是一段很长的原帖正文'), false)
  for (const secret of ['wxid_secret_88888', fixturePhone, fixtureEmail, 'SECRETTOKEN', 'PUSH-TOKEN', longTail]) {
    assert.equal(visible.includes(secret), false, secret)
  }
  assert.equal(visible.includes('查看待推送内容预览'), false)
  assert.equal(findByTestId(harness.tree, 'push-original-DS-LONG')[0].type, 'details')
  const originalText = textOf(byTestId(harness.tree, 'push-original-text-DS-LONG'))
  assert.ok(originalText.includes(longTail))
  assert.ok(originalText.includes('wxid_secret_88888'))
  assert.ok(textOf(byTestId(harness.tree, 'push-original-DS-LONG')).includes('原文'))

  // Confirm panel preview uses the masked summary too, never the raw quote.
  byTestId(harness.tree, 'push-confirm-open-DS-LONG').props.onClick()
  await flush(harness)
  const confirmSummary = textOf(byTestId(harness.tree, 'push-confirm-summary-DS-LONG'))
  assert.ok(confirmSummary.includes('有意向'))
  assert.ok(confirmSummary.includes('联系方式已折叠'))
  for (const secret of ['wxid_secret_88888', fixturePhone, fixtureEmail, 'SECRETTOKEN', longTail]) {
    assert.equal(confirmSummary.includes(secret), false, secret)
  }
  byTestId(harness.tree, 'push-confirm-cancel-DS-LONG').props.onClick()
  await flush(harness)

  // DOM order: title -> summary -> primary action -> folded original -> technical details.
  const order = []
  walk(harness.tree, (node) => {
    const id = node.props && node.props['data-testid']
    if (id && ['push-title-DS-LONG', 'push-summary-DS-LONG', 'push-confirm-open-DS-LONG', 'push-original-DS-LONG'].includes(id)) {
      order.push(id)
    }
  })
  assert.deepEqual(order, ['push-title-DS-LONG', 'push-summary-DS-LONG', 'push-confirm-open-DS-LONG', 'push-original-DS-LONG'])

  const helper = client.pushCardPreview({
    title: '',
    summary: `微信：abcdef12345 邮箱 ${helperEmail} 手机 ${helperPhone} 链接 https://example.invalid/a?token=1 ` + '长'.repeat(200),
    text: 'RAW-TEXT-SHOULD-NOT-BECOME-TITLE-OR-SUMMARY',
  })
  assert.equal(helper.title, '（无标题）')
  assert.ok(helper.summary.length <= 121)
  assert.ok(helper.summary.includes('联系方式已折叠'))
  for (const secret of ['abcdef12345', helperEmail, helperPhone, 'token=1', '长'.repeat(130), 'RAW-TEXT']) {
    assert.equal(helper.summary.includes(secret), false, secret)
  }
  // No text fallback when neither summary nor analysis exists.
  const bare = client.pushCardPreview({ title: '', text: '只有正文没有摘要的帖子' })
  assert.equal(bare.title, '（无标题）')
  assert.equal(bare.summary, '')
})

test('Round 3 P2-1/P2-2/P2-3/P3-4: settings risk copy is consistent, buttons carry btn classes, and long selects expose full titles', () => {
  const client = loadClient()
  const readiness = {
    sources: [
      {
        id: 'bsk',
        label: 'BSK 免费只读线',
        available: false,
        configured: true,
        status: 'risk_wall',
        limits: { max_searches_per_round: 3, max_round_loads: 25, loads_today: 0 },
      },
    ],
    risk: {
      wall: true,
      walled: true,
      tripped: true,
      wall_reason: 'human_required:captcha_required',
      blocked_reason: 'wall',
      can_resume: true,
      can_start_round: false,
      abnormal: false,
      risk_hits: 1,
      rounds_today: 0,
      daily_limit: 10,
      cooldown_s: 0,
    },
    judge: { available: true, real_model_ready: false },
    sinks: [],
  }
  const pack = { name: 'design', version: '1.0.0', display_name: '远程高客单专业设计外包' }
  const baseProps = {
    data: {
      workspace: {
        storage: { mode: 'self-hosted', workspace: 'self-hosted/default', client: 'default', db_size_bytes: 4096 },
        paths: [],
        exports: [],
      },
      packs: [pack],
      readiness,
      status: { status: { funnel: {} } },
    },
    busy: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  }
  const tree = client.InsightsView(baseProps)
  const text = textOf(tree)
  assert.equal(findByTestId(tree, 'risk-wall-banner').length, 1)
  assert.ok(text.includes('请确认后点击「人工解除熔断」'))
  assert.equal(text.includes('暂不可人工解除'), false)
  assert.equal(text.includes('不放行处理'), false)
  assert.equal(text.includes('后端 409'), false)
  assert.equal(text.includes('就绪体检与熔断状态'), false)
  for (const id of ['risk-resume-btn', 'test-llm', 'tikhub-open', 'tikhub-close']) {
    const button = byTestId(tree, id)
    assert.ok(button, id)
    assert.match(String(button.props.className || ''), /\bbtn\b/, id)
  }
  assert.equal(byTestId(tree, 'risk-resume-btn').props.className, 'btn primary')
  assert.equal(Boolean(byTestId(tree, 'risk-resume-btn').props.disabled), false)
  assert.equal(byTestId(tree, 'test-llm').props.className, 'btn')
  assert.equal(Boolean(byTestId(tree, 'test-llm').props.disabled), false)
  assert.equal(byTestId(tree, 'tikhub-open').props.className, 'btn primary')
  assert.equal(Boolean(byTestId(tree, 'tikhub-open').props.disabled), true)
  assert.equal(byTestId(tree, 'tikhub-close').props.className, 'btn danger')
  assert.equal(Boolean(byTestId(tree, 'tikhub-close').props.disabled), true)
  const wallDetails = findByType(tree, 'details').find((node) => textOf(node).includes('风险诊断详情'))
  assert.ok(wallDetails)
  assert.ok(textOf(wallDetails).includes('熔断原因：'))
  assert.equal(textOf(wallDetails).includes('human_required'), false)

  // Non-resumable risk keeps the locked wording and hides the resume banner/button.
  const lockedTree = client.InsightsView(
    Object.assign({}, baseProps, {
      data: Object.assign({}, baseProps.data, {
        readiness: Object.assign({}, readiness, {
          risk: Object.assign({}, readiness.risk, { can_resume: false, abnormal: false }),
        }),
      }),
    }),
  )
  assert.equal(findByTestId(lockedTree, 'risk-wall-banner').length, 0)
  assert.equal(findByTestId(lockedTree, 'risk-resume-btn').length, 0)
  assert.ok(textOf(lockedTree).includes('当前处于熔断状态且暂不可人工解除；按不放行处理。'))

  // Query-plan long pack select carries a full-text title and a flexible long-select class.
  const planTree = client.QueryPlanPanel({
    packs: [pack],
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    busy: false,
    scopeKey: 'self-hosted/default',
    onDone: () => {},
  })
  const planSelect = byTestId(planTree, 'query-plan-pack')
  assert.ok(planSelect)
  assert.ok(String(planSelect.props.title || '').includes('远程高客单专业设计外包'))
  assert.ok(String(planSelect.props.className || '').includes('ds-long-select'))
  const planOptions = optionsOf(planSelect)
  assert.ok(planOptions.some((option) => textOf(option).includes('远程高客单专业设计外包')))
})

test('Round 3 P2-6/P2-7/P3-4: drawer traps summary, dryrun copy drops raw enum, preferences auto-height CSS and textarea', async () => {
  const lead = {
    lead_id: 9,
    lead_code: 'DS-FOCUS',
    task_id: 'task-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    pack_version: '1.0.0',
    text: '想找靠谱牙科',
    source_url: 'https://www.xiaohongshu.com/explore/abc',
    extended: {},
    claims: { claims: [], unknowns: [] },
  }
  const focused = []
  const selectors = []
  let prevented = false
  const fakeDocument = {
    activeElement: null,
    addEventListener: (type, handler) => {
      fakeDocument[type] = handler
    },
    removeEventListener: (type) => {
      delete fakeDocument[type]
    },
  }
  const makeNode = (name) => ({
    name,
    disabled: false,
    focus() {
      focused.push(name)
      fakeDocument.activeElement = this
    },
  })
  const passNode = makeNode('pass')
  const closeNode = makeNode('close')
  const summaryNode = makeNode('summary')
  const domNodes = [passNode, closeNode, summaryNode]
  const fakeDrawer = {
    querySelectorAll: (selector) => {
      selectors.push(selector)
      return selector.includes('summary') ? domNodes : domNodes.filter((node) => node.name !== 'summary')
    },
  }
  const harness = createHookHarness()
  const reactImpl = Object.assign({}, harness.react, {
    useRef: () => ({ current: fakeDrawer }),
  })
  const client = loadClient(null, reactImpl, { document: fakeDocument })
  harness.mount(client.LeadDrawer, {
    lead,
    packs: [],
    busy: false,
    onReview: () => {},
    onClose: () => {},
    onGotoPush: () => {},
  })
  assert.ok(selectors.length > 0)
  assert.ok(selectors[0].includes('summary'))
  const summary = byTestId(harness.tree, 'drawer-diagnostics-toggle')
  assert.ok(summary)
  assert.equal(summary.type, 'summary')
  assert.equal(summary.props.tabIndex, 0)
  assert.ok(textOf(summary).includes('详情与诊断'))
  // Summary is the last focusable in this sample; Tab from it wraps to the first focusable.
  fakeDocument.activeElement = summaryNode
  fakeDocument.keydown({ key: 'Tab', shiftKey: false, preventDefault: () => { prevented = true } })
  assert.equal(prevented, true)
  assert.equal(fakeDocument.activeElement, passNode)

  // Dry-run preview uses natural language without the raw review_only enum.
  const dryHarness = createHookHarness()
  const dryClient = loadClient(null, dryHarness.react)
  dryHarness.mount(dryClient.LeadDrawer, {
    lead,
    packs: [],
    busy: false,
    onReview: () => {},
    onClose: () => {},
    onGotoPush: () => {},
  })
  byTestId(dryHarness.tree, 'review-dryrun').props.onClick()
  await flush(dryHarness)
  const previewText = textOf(byTestId(dryHarness.tree, 'dryrun-preview'))
  assert.ok(previewText.includes('仅记录人工审核结论'))
  assert.equal(previewText.includes('review_only'), false)

  // Preferences: auto-height CSS rule and min budget note is a textarea like the other long notes.
  assert.ok(sourceCode.includes('.ds-pref-grid .ds-field { flex: 0 0 auto; }'))
  assert.ok(builtCode.includes('.ds-pref-grid .ds-field { flex: 0 0 auto; }'))
  assert.ok(sourceCode.includes('.ds-row > select.ds-long-select'))
  const prefHarness = createHookHarness()
  const prefClient = loadClient(
    (path) => {
      if (String(path).includes('/packs/design/preferences')) {
        return responseOf({
          ok: true,
          workspace: 'agency/client_alpha',
          client: 'client_alpha',
          pack: { name: 'design', version: '1.0.0' },
          preferences: {
            work_mode: 'any',
            contract_entity: 'any',
            excluded_subtypes: [],
            min_budget_note: '',
            extra_exclusions: [],
          },
          fields: [],
          suggestions: [],
          overrides: { feedback_hints: [], feedback_exclude: [], has_override: false },
        })
      }
      return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
    },
    prefHarness.react,
  )
  prefHarness.mount(prefClient.PreferencesPanel, {
    packs: [{ name: 'design', version: '1.0.0', display_name: '远程高客单专业设计外包' }],
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'agency/client_alpha::client_alpha',
    expectedWorkspace: 'agency/client_alpha',
    expectedClient: 'client_alpha',
    busy: false,
    switchingClient: false,
    nonce: 0,
    act: () => Promise.resolve(),
    setNotice: () => {},
  })
  await prefHarness.settle(8)
  assert.equal(byTestId(prefHarness.tree, 'pref-min_budget_note').type, 'textarea')
  const prefSelect = byTestId(prefHarness.tree, 'preferences-pack-select')
  assert.ok(String(prefSelect.props.title || '').includes('远程高客单专业设计外包'))
  assert.ok(String(prefSelect.props.className || '').includes('ds-long-select'))
})

test('Round 3 P3-1/P3-2/P3-3/P3-4/P3-5/P3-6: push tab resets sub-filter, collect is non-clickable, labels and row times are humanized', async () => {
  const client = loadClient(null, simpleReact())
  const deliveries = {
    items: [
      {
        lead_code: 'DS-P3-PENDING',
        status: 'awaiting_authorize',
        content_revision: 'rev-p3',
        task_id: 'task-p3',
        text: '待推送线索',
        quote: '待推送线索',
        source_url: '',
        can_authorize: true,
        can_execute: false,
        can_cancel: true,
        simulated: true,
        real_outbound: false,
      },
      {
        lead_code: 'DS-P3-SENT',
        status: 'delivered',
        delivery_ref: 'delivery-p3',
        target: 'simulated_local',
        content_revision: 'rev-p3',
        task_id: 'task-p3',
        text: '已推送待回执线索',
        quote: '已推送待回执线索',
        source_url: '',
        feedback: null,
        can_authorize: false,
        can_execute: false,
        can_cancel: false,
      },
    ],
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
  }
  const timeLead = {
    lead_id: 'time-1',
    lead_code: 'DS-P3-TIME',
    task_id: 'task-p3',
    state: 'pending_review',
    platform: 'xiaohongshu',
    title: '待审核行时间检查',
    text: '想找牙科诊所',
    published_at: '2026-12-23T17:48:00+08:00',
    source_url: '',
  }
  const reviewHarness = createHookHarness()
  const reviewClient = loadClient(null, reviewHarness.react)
  reviewHarness.mount(reviewClient.ReviewView, {
    data: {
      packs: [],
      queue: { queue: [], count: 0 },
      leadsPending: [timeLead],
      deliveries,
      status: {
        status: {
          funnel: {
            pending_review: 1,
            pending_push: 1,
            approved: 1,
            rejected_human: 0,
            rejected_auto: 0,
            delivered_cards: 1,
            feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 1 },
          },
        },
      },
    },
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: () => {},
  })
  // P3-2: collect is a non-clickable span; audit stays a button.
  const collect = byTestId(reviewHarness.tree, 'pipeline-collect')
  assert.equal(collect.type, 'span')
  assert.equal(collect.props.onClick, undefined)
  assert.equal(collect.props['aria-disabled'], 'true')
  assert.equal(byTestId(reviewHarness.tree, 'pipeline-audit').type, 'button')
  // P3-6: live compact rows show no timestamp at all (no raw ISO / timezone in list rows);
  // the drawer still carries the humanized YYYY-MM-DD HH:MM 入库时间.
  const flowText = textOf(byTestId(reviewHarness.tree, 'flow-lead-DS-P3-TIME'))
  assert.equal(flowText.includes('2026-12-23 17:48'), false)
  assert.equal(flowText.includes('17:48'), false)
  assert.equal(flowText.includes('+08:00'), false)
  assert.equal(flowText.includes('T17:48:00'), false)
  const drawerClient = loadClient(null, simpleReact())
  const drawerTree = drawerClient.LeadDrawer({
    lead: timeLead,
    packs: [],
    busy: false,
    onReview: () => {},
    onClose: () => {},
  })
  assert.equal(textOf(byTestId(drawerTree, 'lead-drawer-created-DS-P3-TIME')), '2026-12-23 17:48')
  // P3-1: entering 跟进中 from another sub-filter resets to 待推送.
  byTestId(reviewHarness.tree, 'pipeline-sent').props.onClick()
  await flush(reviewHarness)
  assert.equal(byTestId(reviewHarness.tree, 'push-panel').props['data-push-sub'], 'sent')
  byTestId(reviewHarness.tree, 'review-tab-push').props.onClick()
  await flush(reviewHarness)
  assert.equal(byTestId(reviewHarness.tree, 'push-panel').props['data-push-sub'], 'unpushed')
  assert.equal(byTestId(reviewHarness.tree, 'push-filter-unpushed').props.className, 'on')

  // P3-3/P3-4: task wording and long pack select.
  const tasksHarness = createHookHarness()
  const tasksClient = loadClient(null, tasksHarness.react)
  const longPack = { name: 'design', version: '1.0.0', display_name: '远程高客单专业设计外包', source: 'workspace' }
  const runs = [
    {
      run_id: 'run-p3',
      task_id: 'task-p3',
      pack: { name: 'design', version: '1.0.0' },
      source: 'bsk',
      status: 'completed',
      stage: 'completed',
      created_at: '2026-12-23T17:48:00+08:00',
      counts: { pending_review: 0, leads_total: 1 },
    },
  ]
  tasksHarness.mount(tasksClient.TasksView, {
    data: {
      packs: [longPack],
      runs,
      leads: [{ lead_id: 'l1', lead_code: 'DS-L1', task_id: 'task-p3', state: 'pending_review', text: '新入库待审' }],
      leadsPending: [{ lead_id: 'l1', lead_code: 'DS-L1', task_id: 'task-p3', state: 'pending_review', text: '新入库待审' }],
      readiness: { sources: [], risk: {} },
    },
    busy: false,
    act: () => Promise.resolve(),
    loading: false,
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'self-hosted/default',
    onOpenReview: () => {},
  })
  const tasksText = textOf(tasksHarness.tree)
  assert.ok(tasksText.includes('差额来自跑批后线索状态变化'))
  assert.equal(tasksText.includes('差额来自跑批后已人工处理'), false)
  assert.ok(tasksText.includes('12-23 17:48'))
  assert.equal(tasksText.includes('2026-12-23 17:48'), false)
  byTestId(tasksHarness.tree, 'new-task').props.onClick()
  await flush(tasksHarness)
  const packSelect = byTestId(tasksHarness.tree, 'pack-select')
  assert.ok(packSelect)
  assert.ok(String(packSelect.props.title || '').includes('远程高客单专业设计外包'))
  assert.ok(String(packSelect.props.className || '').includes('ds-long-select'))
  assert.ok(optionsOf(packSelect).some((option) => textOf(option).includes('远程高客单专业设计外包')))

  // P2-8/P3-5/P3-6 static style regressions: filter chips have pill/on/focus/disabled CSS and task status bar wraps.
  const filterBaseCss = sourceCode.slice(
    sourceCode.indexOf('#deepsale-oss-root .filters button,'),
    sourceCode.indexOf('#deepsale-oss-root .filters button:hover'),
  )
  assert.ok(filterBaseCss.includes('border-radius: 999px'))
  assert.ok(filterBaseCss.includes('background: var(--ds-surface)'))
  assert.ok(filterBaseCss.includes('border: 1px solid var(--ds-line)'))
  const filterActiveCss = sourceCode.slice(
    sourceCode.indexOf('#deepsale-oss-root .filters button.on,'),
    sourceCode.indexOf('#deepsale-oss-root .filters button .n,'),
  )
  assert.ok(filterActiveCss.includes('background: var(--ds-accent-soft)'))
  assert.ok(filterActiveCss.includes('border-color: var(--ds-accent)'))
  assert.ok(filterActiveCss.includes('color: var(--ds-accent-strong)'))
  assert.ok(filterActiveCss.includes('font-weight: 600'))
  assert.ok(filterActiveCss.includes('#deepsale-oss-root .filters button[aria-pressed="true"]'))
  for (const needle of [
    '#deepsale-oss-root .filters button:hover:not(:disabled)',
    '#deepsale-oss-root .filters button:focus-visible',
    '#deepsale-oss-root .filters button:disabled',
    '#deepsale-oss-root .btn:disabled',
    '#deepsale-oss-root .btn.danger',
    "'data-testid': 'review-filters'",
    "'data-testid': 'push-filters'",
    "'data-testid': 'archive-filters'",
  ]) {
    assert.ok(sourceCode.includes(needle), needle)
  }
  assert.ok(sourceCode.includes('.jc-h {') && sourceCode.includes('flex-wrap: wrap'))
  assert.equal(/\.jc-state \{[^}]*white-space: nowrap/.test(sourceCode), false)
  assert.ok(builtCode.includes('#deepsale-oss-root .filters button.on'))
  assert.ok(builtCode.includes('#deepsale-oss-root .filters button:focus-visible'))
  assert.ok(builtCode.includes('#deepsale-oss-root .btn.danger'))
  assert.ok(builtCode.includes('.ds-pref-grid .ds-field { flex: 0 0 auto; }'))
})

test('P0: PushView matches current DSH live compact rows for unpushed/sent/contacted and never spreads raw original text in the list', async () => {
  const fixturePhone = ['138', '0013', '8000'].join('')
  const rawTail =
    '这是一段非常长的原帖正文，绝不允许在待推送列表里整段铺开。'.repeat(8) +
    'UNIQUE_TAIL_P0_LIST_MUST_NOT_SHOW'
  const pendingFullText =
    `想找杭州设计团队做品牌升级。微信：wxid_p0_secret_001 电话：${fixturePhone} 链接：https://www.xiaohongshu.com/explore/x?xsec_token=P0SECRET ` +
    rawTail
  const items = [
    {
      lead_code: 'DS-P0-PENDING',
      status: 'awaiting_authorize',
      content_revision: 'rev-p0-1',
      task_id: 'task-p0',
      batch_id: 'batch-p0',
      title: '',
      summary: `想找杭州设计团队做品牌升级。微信：wxid_p0_secret_001 电话：${fixturePhone} 链接：https://www.xiaohongshu.com/explore/x?xsec_token=P0SECRET`,
      analysis: { reason: '想找杭州设计团队做品牌升级。' },
      text: pendingFullText,
      quote: pendingFullText,
      source_url: 'https://www.xiaohongshu.com/explore/x?xsec_token=P0SECRET',
      target: '',
      simulated: true,
      real_outbound: false,
      can_authorize: true,
      can_cancel: true,
      can_execute: false,
    },
    {
      lead_code: 'DS-P0-SENT',
      status: 'delivered',
      delivery_ref: 'delivery-p0-sent',
      target: 'simulated_local',
      content_revision: 'rev-p0-2',
      task_id: 'task-p0',
      title: '已推送待回执标题',
      summary: '已推送待回执摘要',
      text: '已推送待回执的样本内容。请等待回执。',
      quote: '已推送待回执的样本内容。请等待回执。',
      feedback: null,
      simulated: true,
      real_outbound: false,
      can_authorize: false,
      can_execute: false,
      can_cancel: false,
    },
    {
      lead_code: 'DS-P0-CONTACTED',
      status: 'delivered',
      delivery_ref: 'delivery-p0-contact',
      target: 'simulated_local',
      content_revision: 'rev-p0-3',
      task_id: 'task-p0',
      title: '已联系标题',
      text: '已联系样本内容',
      quote: '已联系样本内容',
      feedback: { reply: 'A', state: 'contacted' },
      simulated: true,
      real_outbound: false,
      can_authorize: false,
      can_execute: false,
      can_cancel: false,
    },
    {
      lead_code: 'DS-P0-FB-B',
      status: 'delivered',
      delivery_ref: 'delivery-p0-b',
      target: 'simulated_local',
      content_revision: 'rev-p0-4',
      task_id: 'task-p0',
      text: '回执 B 归档内容',
      quote: '回执 B 归档内容',
      feedback: { reply: 'B', state: 'not_contacted' },
      simulated: true,
      real_outbound: false,
    },
  ]
  const data = {
    packs: [
      { name: 'design', version: '1.0.0', display_name: '设计' },
      { name: 'travel', version: '1.0.0', display_name: '旅游' },
    ],
    runs: [{ task_id: 'task-p0', pack: { name: 'design', version: '1.0.0' } }],
    deliveries: { items, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
  }
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  harness.mount(client.PushView, {
    data,
    busy: false,
    loading: false,
    scopeKey: 'self-hosted/default',
    act: () => Promise.resolve(),
  })
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'unpushed')
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-FB-B').length, 0)
  // Current DSH live filters: 包 chips show all configured packs even when they have no rows;
  // 环节 chips carry sub-state counts.
  assert.equal(textOf(byTestId(harness.tree, 'push-pack-all')), '全部')
  assert.ok(byTestId(harness.tree, 'push-pack-filter-design'))
  assert.ok(byTestId(harness.tree, 'push-pack-filter-travel'))
  assert.equal(textOf(byTestId(harness.tree, 'push-pack-filter-travel')), '旅游')
  assert.ok(byTestId(harness.tree, 'push-pack-filter-aivideo'))
  assert.equal(textOf(byTestId(harness.tree, 'push-pack-filter-aivideo')), 'AI 视频')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-unpushed')), '待推送1')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-sent')), '已推送3')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-contacted')), '已联系1')
  // Choosing a pack with zero rows shows the live empty state; switching back restores rows.
  byTestId(harness.tree, 'push-pack-filter-travel').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-empty-unpushed').length, 1)
  assert.ok(textOf(byTestId(harness.tree, 'push-empty-unpushed')).includes('这一环节还没有线索'))
  byTestId(harness.tree, 'push-pack-filter-design').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-PENDING').length, 1)

  // 待推送列表可见文本绝不出现整篇原帖正文、联系方式或令牌。
  const listText = textOf(byTestId(harness.tree, 'push-list'))
  for (const forbidden of [rawTail, 'UNIQUE_TAIL_P0_LIST_MUST_NOT_SHOW', fixturePhone, 'wxid_p0_secret_001', 'P0SECRET']) {
    assert.equal(listText.includes(forbidden), false, forbidden)
  }
  assert.ok(listText.includes('联系方式已折叠'))

  const pendingRow = byTestId(harness.tree, 'push-DS-P0-PENDING')
  assert.ok(pendingRow)
  assert.equal(pendingRow.type, 'div')
  assert.ok(String(pendingRow.props.className).includes('row flow'))
  assert.ok(String(pendingRow.props.className).includes('ds-push-row'))
  const pendingRowText = textOf(pendingRow)
  assert.ok(pendingRowText.includes('DS-P0-PENDING'))
  assert.ok(pendingRowText.includes('设计'))
  // Current DSH live baseline: missing title shows （无标题）, body stays in the one-line summary.
  assert.equal(textOf(byTestId(harness.tree, 'push-title-DS-P0-PENDING')), '（无标题）')
  assert.ok(textOf(byTestId(harness.tree, 'push-summary-DS-P0-PENDING')).includes('想找杭州设计团队做品牌升级'))
  assert.equal(textOf(byTestId(harness.tree, 'push-status-DS-P0-PENDING')), '待推送')
  assert.equal(textOf(byTestId(harness.tree, 'push-next-DS-P0-PENDING')), '推送执行卡')
  assert.equal(byTestId(harness.tree, 'push-title-DS-P0-PENDING').type, 'b')
  const pendingSummary = byTestId(harness.tree, 'push-summary-DS-P0-PENDING')
  assert.ok(String(pendingSummary.props.className).includes('ds-flow-summary'))
  assert.ok(textOf(pendingSummary).length <= 81)
  let packDot = null
  let packName = null
  let chevText = ''
  let rowDetails = 0
  walk(pendingRow, (node) => {
    const cls = node.props && typeof node.props.className === 'string' ? node.props.className : ''
    if (cls === 'packdot') packDot = node
    if (cls === 'packname') packName = node
    if (cls === 'chev') chevText = textOf(node)
    if (node.type === 'details') rowDetails += 1
  })
  assert.ok(packDot && packDot.props['data-pack'] === 'design')
  assert.equal(textOf(packName), '设计')
  assert.equal(chevText, '›')
  assert.equal(rowDetails, 0)

  // Row click opens the old-style drawer; full original stays folded there, never in the list.
  pendingRow.props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 1)
  const drawer = byTestId(harness.tree, 'push-drawer')
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-status-DS-P0-PENDING')), '待推送')
  const drawerVisible = textOutsideDetails(drawer)
  for (const needle of ['原帖摘要', '来源', '流转进度', '下一步', '取消/撤出待推送', '推送执行卡', '已通过，停在「待推送」']) {
    assert.ok(drawerVisible.includes(needle), needle)
  }
  // Current DSH live drawer source/log sections: 入库时间, 评分, batch timeline step.
  for (const needle of ['入库时间', '评分', '批次 batch-p0', '等待回执']) {
    assert.ok(drawerVisible.includes(needle), needle)
  }
  assert.ok(byTestId(harness.tree, 'push-drawer-created-DS-P0-PENDING'))
  assert.ok(textOf(byTestId(harness.tree, 'push-drawer-summary-DS-P0-PENDING')).includes('联系方式已折叠'))
  assert.equal(drawerVisible.includes('UNIQUE_TAIL_P0_LIST_MUST_NOT_SHOW'), false)
  assert.equal(drawerVisible.includes('wxid_p0_secret_001'), false)
  assert.equal(drawerVisible.includes(fixturePhone), false)
  assert.equal(drawerVisible.includes('P0SECRET'), false)
  assert.ok(textOf(byTestId(harness.tree, 'push-original-text-DS-P0-PENDING')).includes('UNIQUE_TAIL_P0_LIST_MUST_NOT_SHOW'))
  assert.equal(textOf(byTestId(harness.tree, 'push-list')).includes('UNIQUE_TAIL_P0_LIST_MUST_NOT_SHOW'), false)
  byTestId(harness.tree, 'push-confirm-open-DS-P0-PENDING').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-P0-PENDING').length, 1)
  const confirmText = textOf(byTestId(harness.tree, 'push-confirm-summary-DS-P0-PENDING'))
  assert.equal(confirmText.includes('UNIQUE_TAIL_P0_LIST_MUST_NOT_SHOW'), false)
  assert.equal(confirmText.includes('wxid_p0_secret_001'), false)
  byTestId(harness.tree, 'push-confirm-cancel-DS-P0-PENDING').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-P0-PENDING').length, 0)
  byTestId(harness.tree, 'push-drawer-close').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)

  // 已推送 sub-state uses the single delivered-records panel with all delivered statuses.
  byTestId(harness.tree, 'push-filter-sent').props.onClick()
  harness.rerender()
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'sent')
  assert.equal(findByTestId(harness.tree, 'delivered-records-panel').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-list').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-empty-sent').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-SENT').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-PENDING').length, 0)
  for (const key of ['delivery-p0-sent', 'delivery-p0-contact', 'delivery-p0-b']) {
    assert.equal(findByTestId(harness.tree, 'delivered-record-' + key).length, 1, key)
  }
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-p0-sent')), '待反馈')
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-p0-contact')), 'A 已联系')
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-p0-b')), 'B 未联系')
  assert.equal(findByTestId(harness.tree, 'push-drawer').length, 0)
  for (const letter of ['A', 'B', 'C', 'D']) {
    assert.ok(byTestId(harness.tree, 'delivered-feedback-' + letter + '-delivery-p0-sent'), letter)
  }

  // 已联系 sub-state row: 已联系 badge + 已联系，跟进中; drawer shows receipt A in human label.
  byTestId(harness.tree, 'push-filter-contacted').props.onClick()
  harness.rerender()
  assert.equal(byTestId(harness.tree, 'push-panel').props['data-push-sub'], 'contacted')
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-CONTACTED').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'push-status-DS-P0-CONTACTED')), '已联系')
  assert.equal(textOf(byTestId(harness.tree, 'push-next-DS-P0-CONTACTED')), '已联系，跟进中')
  byTestId(harness.tree, 'push-DS-P0-CONTACTED').props.onClick()
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-status-DS-P0-CONTACTED')), '已联系')
  // 已联系 rows carry a title without a summary line (title-only row).
  assert.equal(findByTestId(harness.tree, 'push-summary-DS-P0-CONTACTED').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'push-title-DS-P0-CONTACTED')), '已联系标题')
  assert.ok(textOf(byTestId(harness.tree, 'push-drawer-hint-DS-P0-CONTACTED')).includes('已记回执：已联系'))
  assert.equal(textOf(byTestId(harness.tree, 'push-drawer-summary-DS-P0-CONTACTED')), '—')
  assert.ok(byTestId(harness.tree, 'feedback-A-DS-P0-CONTACTED'))
})

test('P0: ReviewView push list stays compact and task-filtered for mixed-task deliveries (F1 preserved)', async () => {
  const rawLong =
    '任务一的待推送长原文。' + '不得在列表整段铺开的原帖正文。'.repeat(10) + 'TAIL_T1_HIDDEN'
  const items = [
    {
      lead_code: 'DS-P0-T1-PENDING',
      task_id: 'task-1',
      status: 'awaiting_authorize',
      content_revision: 'r-t1-1',
      text: rawLong,
      quote: rawLong,
      source_url: '',
      target: '',
      can_authorize: true,
      can_cancel: true,
      can_execute: false,
    },
    {
      lead_code: 'DS-P0-T1-SENT',
      task_id: 'task-1',
      status: 'delivered',
      delivery_ref: 'd-t1-sent',
      content_revision: 'r-t1-2',
      text: '任务一已推送',
      quote: '任务一已推送',
      feedback: null,
      can_authorize: false,
      can_execute: false,
      can_cancel: false,
    },
    {
      lead_code: 'DS-P0-T1-CONTACTED',
      task_id: 'task-1',
      status: 'delivered',
      delivery_ref: 'd-t1-contacted',
      content_revision: 'r-t1-3',
      text: '任务一已联系',
      quote: '任务一已联系',
      feedback: { reply: 'A', state: 'contacted' },
      can_authorize: false,
      can_execute: false,
      can_cancel: false,
    },
    {
      lead_code: 'DS-P0-T2-PENDING',
      task_id: 'task-2',
      status: 'awaiting_authorize',
      content_revision: 'r-t2-1',
      text: '任务二待推送不应出现',
      quote: '任务二待推送不应出现',
      source_url: '',
      target: '',
      can_authorize: true,
      can_cancel: true,
      can_execute: false,
    },
    {
      lead_code: 'DS-P0-T2-SENT',
      task_id: 'task-2',
      status: 'delivered',
      delivery_ref: 'd-t2-sent',
      content_revision: 'r-t2-2',
      text: '任务二已推送不应出现',
      quote: '任务二已推送不应出现',
      feedback: null,
      can_authorize: false,
      can_execute: false,
      can_cancel: false,
    },
  ]
  const data = {
    packs: [],
    runs: [],
    queue: { queue: [], count: 0 },
    leadsPending: [],
    deliveries: { items, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
    status: {
      status: {
        funnel: {
          total_leads: 5,
          pending_review: 0,
          pending_push: 4,
          approved: 5,
          delivered_cards: 2,
          feedback: { A: 1, B: 0, C: 0, D: 0, pending_feedback: 1 },
        },
      },
    },
  }
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  harness.mount(client.ReviewView, {
    data,
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: () => Promise.resolve(),
    loading: false,
    taskFilter: 'task-1',
    onOpenLead: () => {},
  })
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.ok(textOf(byTestId(harness.tree, 'review-task-filter')).includes('仅显示所选任务的待推送/已推送/已联系线索（当前 3 条）'))
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-unpushed')), '待推送1')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-sent')), '已推送2')
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-contacted')), '已联系1')
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-T1-PENDING').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-T2-PENDING').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-T2-SENT').length, 0)
  const listText = textOf(byTestId(harness.tree, 'push-list'))
  assert.equal(listText.includes('任务二待推送不应出现'), false)
  assert.equal(listText.includes(rawLong), false)
  assert.equal(listText.includes('TAIL_T1_HIDDEN'), false)
  assert.ok(listText.includes('DS-P0-T1-PENDING'))
  assert.equal(textOf(byTestId(harness.tree, 'push-next-DS-P0-T1-PENDING')), '推送执行卡')

  byTestId(harness.tree, 'push-filter-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'delivered-record-d-t1-sent').length, 1)
  assert.equal(findByTestId(harness.tree, 'delivered-record-d-t1-contacted').length, 1)
  assert.equal(findByTestId(harness.tree, 'delivered-record-d-t2-sent').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-d-t1-sent')), '待反馈')

  byTestId(harness.tree, 'push-filter-contacted').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-T1-CONTACTED').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-P0-T2-CONTACTED').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'push-next-DS-P0-T1-CONTACTED')), '已联系，跟进中')
})

test('Round 2 focusbar: 只看跑过的批次 reads scope=ran (read-only 4 GETs incl. approved truth), recomputes pipeline/tabs/list, and restores all history', async () => {
  const calls = []
  const baseLead = {
    lead_id: 1,
    lead_code: 'DS-FB-ALL',
    task_id: 'task-1',
    state: 'pending_review',
    platform: 'xiaohongshu',
    pack_name: 'design',
    title: '全部历史待审核标题',
    summary: '全部历史待审核摘要',
    analysis: { reason: '全部历史待审核摘要' },
  }
  const baseItems = [
    {
      lead_code: 'DS-FB-PUSH',
      lead_id: 2,
      task_id: 'task-1',
      status: 'awaiting_authorize',
      content_revision: 'rev-ran',
      title: '待推送标题',
      summary: '待推送摘要',
      pack: { name: 'design', version: '1.0.0' },
      can_authorize: true,
      can_cancel: true,
      simulated: true,
      real_outbound: false,
    },
    {
      lead_code: 'DS-FB-CONTACTED',
      lead_id: 3,
      task_id: 'task-1',
      status: 'delivered',
      delivery_ref: 'd-c',
      content_revision: 'rev-ran',
      title: '已联系标题',
      summary: '已联系摘要',
      pack: { name: 'design', version: '1.0.0' },
      feedback: { reply: 'A', state: 'contacted' },
      simulated: true,
      real_outbound: false,
    },
  ]
  const baseData = {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    runs: [],
    queue: { queue: [], count: 0 },
    leadsPending: [baseLead],
    deliveries: { items: baseItems, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
    status: {
      status: {
        funnel: {
          total_leads: 10,
          pending_review: 1,
          pending_push: 1,
          rejected_human: 1,
          rejected_auto: 2,
          delivered_cards: 2,
          feedback: { A: 1, B: 0, C: 0, D: 1, pending_feedback: 0 },
        },
      },
    },
  }
  const ranFunnel = {
    total_leads: 5,
    pending_review: 0,
    pending_push: 1,
    rejected_human: 0,
    rejected_auto: 1,
    delivered_cards: 1,
    feedback: { A: 1, B: 0, C: 0, D: 0, pending_feedback: 0 },
  }
  let mismatch = false
  const fetchImpl = (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ url, method: (init && init.method) || 'GET' })
    const scope = url.searchParams.get('scope')
    if (scope === 'ran') {
      if (url.pathname === '/deepsale/api/v1/status') {
        return responseOf({
          ok: true,
          scope: 'ran',
          workspace: mismatch ? 'agency/other_client' : 'agency/client_alpha',
          client: mismatch ? 'other_client' : 'client_alpha',
          status: { funnel: ranFunnel },
        })
      }
      if (url.pathname === '/deepsale/api/v1/deliveries') {
        return responseOf({
          ok: true,
          workspace: 'agency/client_alpha',
          client: 'client_alpha',
          scope: 'ran',
          items: [baseItems[0]],
          targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
        })
      }
      if (url.pathname === '/deepsale/api/v1/leads') {
        return responseOf({
          ok: true,
          workspace: 'agency/client_alpha',
          client: 'client_alpha',
          scope: 'ran',
          leads: [],
        })
      }
    }
    if (url.pathname === '/deepsale/api/v1/leads') {
      return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha', leads: [] })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.ReviewView, {
    data: baseData,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: () => {},
  })
  // Default all-history focusbar; pipeline/tabs from funnel.
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：10 条')
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-collect')).includes('10'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-review')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-push')).includes('2'))
  assert.ok(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('4'))
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-FB-ALL').length, 1)

  byTestId(harness.tree, 'focusbar-toggle').props.onClick()
  await flush(harness)
  const ranGets = calls.filter((call) => call.url.searchParams.get('scope') === 'ran')
  assert.equal(ranGets.length, 4)
  assert.ok(ranGets.every((call) => call.method === 'GET'))
  assert.deepEqual(
    ranGets.map((call) => call.url.pathname).sort(),
    ['/deepsale/api/v1/deliveries', '/deepsale/api/v1/leads', '/deepsale/api/v1/leads', '/deepsale/api/v1/status'],
  )
  const leadsScopeCall = ranGets.find(
    (call) => call.url.pathname === '/deepsale/api/v1/leads' && call.url.searchParams.get('state') === 'pending_review',
  )
  assert.equal(leadsScopeCall.url.searchParams.get('limit'), '300')
  const approvedScopeCall = ranGets.find(
    (call) => call.url.pathname === '/deepsale/api/v1/leads' && call.url.searchParams.get('state') === 'approved',
  )
  assert.ok(approvedScopeCall)
  assert.equal(approvedScopeCall.url.searchParams.get('limit'), '500')
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：5 条（历史 10 条已隐藏）')
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '显示全部历史')
  assert.equal(findByTestId(harness.tree, 'focusbar-error').length, 0)
  // Pipeline, tabs, chips and list all recompute within the ran scope.
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-collect')).includes('5'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-audit')).includes('0'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('1'))
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-review')), '待审核0')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-push')), '跟进中1')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')), '已结束1')
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-FB-ALL').length, 0)
  assert.equal(findByTestId(harness.tree, 'review-empty').length, 1)
  assert.equal(byTestId(harness.tree, 'batch-pass').props.disabled, true)
  assert.ok(textOf(byTestId(harness.tree, 'review-filter-pending')).includes('0'))
  // Push tab uses the ran deliveries (only 1 pending card, the contacted item is out of scope).
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-DS-FB-PUSH').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-FB-CONTACTED').length, 0)

  // Restoring all history needs no extra request and brings the original counts/rows back.
  const before = calls.length
  byTestId(harness.tree, 'focusbar-toggle').props.onClick()
  await flush(harness)
  assert.equal(calls.length, before)
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：10 条')
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-collect')).includes('10'))
  byTestId(harness.tree, 'review-tab-review').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'flow-lead-DS-FB-ALL').length, 1)

  // Failure falls back to all history with an honest error (no stale ran counts left on screen).
  const failHarness = createHookHarness()
  const failClient = loadClient(
    (path) => {
      const url = new URL(path, 'http://local.invalid')
      if (url.searchParams.get('scope') === 'ran') return responseOf({ ok: false, error: 'engine_unavailable' }, 502)
      return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha', leads: [] })
    },
    failHarness.react,
  )
  failHarness.mount(failClient.ReviewView, {
    data: baseData,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: () => {},
  })
  byTestId(failHarness.tree, 'focusbar-toggle').props.onClick()
  await flush(failHarness)
  const failError = byTestId(failHarness.tree, 'focusbar-error')
  assert.ok(failError)
  assert.ok(textOf(failError).includes('只看跑过的批次读取失败'))
  assert.ok(textOf(failError).includes('已恢复显示全部历史'))
  assert.equal(textOf(byTestId(failHarness.tree, 'focusbar-text')), '正在显示全部历史：10 条')
  assert.ok(textOf(byTestId(failHarness.tree, 'pipeline-collect')).includes('10'))
  assert.equal(findByTestId(failHarness.tree, 'flow-lead-DS-FB-ALL').length, 1)

  // Scope mismatch is discarded fail-closed and also falls back to all history.
  mismatch = true
  const mismatchHarness = createHookHarness()
  const mismatchClient = loadClient(fetchImpl, mismatchHarness.react)
  mismatchHarness.mount(mismatchClient.ReviewView, {
    data: baseData,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: () => {},
  })
  byTestId(mismatchHarness.tree, 'focusbar-toggle').props.onClick()
  await flush(mismatchHarness)
  assert.match(textOf(byTestId(mismatchHarness.tree, 'focusbar-error')), /响应作用域不匹配，已丢弃并恢复显示全部历史/)
  assert.equal(textOf(byTestId(mismatchHarness.tree, 'focusbar-text')), '正在显示全部历史：10 条')
})

test('Round 2 focusbar live fallback: old engine without scope=ran verifies all leads in runs, accepts the scope=ran view and enriches truth fields', async () => {
  const calls = []
  const allLeads = [
    {
      lead_id: 1,
      lead_code: 'ALL-P',
      task_id: 'task-1',
      state: 'pending_review',
      pack_name: 'design',
      title: '待审真标题',
      summary: '待审真摘要',
      analysis: { reason: '待审真摘要' },
      batches: ['batch-1'],
      created_at: '2026-12-20T08:00:00+08:00',
    },
    {
      lead_id: 2,
      lead_code: 'ALL-P2',
      task_id: 'task-1',
      state: 'pending_review',
      pack_name: 'design',
      title: '待审二标题',
      summary: '待审二摘要',
      analysis: { reason: '待审二摘要' },
      batches: ['batch-2'],
      created_at: '2026-12-19T08:00:00+08:00',
    },
    {
      lead_id: 3,
      lead_code: 'ALL-AUTO-1',
      task_id: 'task-1',
      state: 'rejected_auto',
      pack_name: 'design',
      title: '自动拒绝一',
      reject_reason: { code: 'semantic_classification:noise' },
      batches: ['batch-1'],
      created_at: '2026-12-18T08:00:00+08:00',
    },
    {
      lead_id: 4,
      lead_code: 'ALL-AUTO-2',
      task_id: 'task-1',
      state: 'rejected_auto',
      pack_name: 'design',
      title: '自动拒绝二',
      reject_reason: { code: 'semantic_classification:noise' },
      batches: ['batch-2'],
      created_at: '2026-12-17T08:00:00+08:00',
    },
    {
      lead_id: 5,
      lead_code: 'ALL-HUMAN',
      task_id: 'task-1',
      state: 'rejected_human',
      pack_name: 'design',
      title: '人工拒绝',
      decision: { reason_text: '不相关' },
      batches: ['batch-2'],
      created_at: '2026-12-16T08:00:00+08:00',
    },
    {
      lead_id: 6,
      lead_code: 'ALL-PUSH',
      task_id: 'task-1',
      state: 'approved',
      pack_name: 'design',
      title: '待推送真标题',
      analysis: { reason: '待推送真实摘要' },
      delivery_count: 0,
      feedback_code: '',
      batches: ['batch-1'],
      created_at: '2026-12-15T08:00:00+08:00',
    },
    {
      lead_id: 7,
      lead_code: 'ALL-PUSH-2',
      task_id: 'task-1',
      state: 'approved',
      pack_name: 'design',
      title: '待推送二',
      analysis: { reason: '待推送二摘要' },
      delivery_count: 0,
      feedback_code: '',
      batches: ['batch-2'],
      created_at: '2026-12-14T08:00:00+08:00',
    },
    {
      lead_id: 8,
      lead_code: 'ALL-PUSHED',
      task_id: 'task-1',
      state: 'approved',
      pack_name: 'design',
      title: '已联系真标题',
      analysis: { reason: '已联系摘要' },
      delivery_count: 1,
      feedback_code: 'A',
      batches: ['batch-1'],
      created_at: '2026-12-13T08:00:00+08:00',
    },
  ]
  // Old engine /deliveries omits title/summary/analysis/pack: enrichment must recover truth
  // from the same-scope approved leads and never show a blank title.
  const deliveryItems = [
    {
      lead_code: 'ALL-PUSH',
      lead_id: 6,
      task_id: 'task-1',
      status: 'awaiting_authorize',
      content_revision: 'rev-6',
      can_authorize: true,
      can_cancel: true,
      simulated: true,
      real_outbound: false,
    },
    {
      lead_code: 'ALL-PUSH-2',
      lead_id: 7,
      task_id: 'task-1',
      status: 'awaiting_authorize',
      content_revision: 'rev-7',
      can_authorize: true,
      can_cancel: true,
      simulated: true,
      real_outbound: false,
    },
    {
      lead_code: 'ALL-PUSHED',
      lead_id: 8,
      task_id: 'task-1',
      status: 'delivered',
      delivery_ref: 'd-8',
      content_revision: 'rev-8',
      feedback: { reply: 'A', state: 'contacted' },
      simulated: true,
      real_outbound: false,
    },
  ]
  const allFunnel = {
    total_leads: 8,
    pending_review: 2,
    pending_push: 2,
    rejected_human: 1,
    rejected_auto: 2,
    approved: 3,
    delivered_cards: 1,
    feedback: { A: 1, B: 0, C: 0, D: 0, pending_feedback: 0 },
  }
  const baseData = {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    runs: [{ batch_id: 'batch-1' }, { batch_id: 'batch-2' }],
    queue: { queue: [], count: 0 },
    leadsPending: allLeads.filter((lead) => lead.state === 'pending_review'),
    deliveries: { items: deliveryItems, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
    status: { status: { funnel: allFunnel } },
  }
  const fetchImpl = (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ url, method: (init && init.method) || 'GET' })
    const base = { ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' }
    if (url.pathname === '/deepsale/api/v1/status') {
      // Old engine ignores ?scope=ran and never returns a top-level scope field.
      return responseOf(Object.assign({}, base, { status: { funnel: allFunnel } }))
    }
    if (url.pathname === '/deepsale/api/v1/deliveries') {
      if (url.searchParams.get('scope') === 'ran') {
        return responseOf(Object.assign({}, base, { scope: 'ran', items: deliveryItems, targets: [] }))
      }
      return responseOf(Object.assign({}, base, { items: deliveryItems, targets: [] }))
    }
    if (url.pathname === '/deepsale/api/v1/leads') {
      const state = url.searchParams.get('state') || ''
      if (state) {
        return responseOf(
          Object.assign({}, base, {
            scope: url.searchParams.get('scope') === 'ran' ? 'ran' : undefined,
            leads: allLeads.filter((lead) => lead.state === state),
          }),
        )
      }
      return responseOf(Object.assign({}, base, { leads: allLeads }))
    }
    if (url.pathname === '/deepsale/api/v1/runs') {
      return responseOf(Object.assign({}, base, { runs: [{ batch_id: 'batch-1' }, { batch_id: 'batch-2' }] }))
    }
    return responseOf(base)
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.ReviewView, {
    data: baseData,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: () => Promise.resolve(),
    loading: false,
    onOpenLead: () => {},
  })
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：8 条')
  byTestId(harness.tree, 'focusbar-toggle').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'focusbar-error').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：8 条（历史 8 条已隐藏）')
  assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '显示全部历史')
  // All 8 leads hit runs batches (batch-1/batch-2), so the scope=ran responses are
  // accepted as the ran view and pipeline/tabs/rows show the full ran set.
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-collect')).includes('8'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-audit')).includes('2'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-unpushed')).includes('2'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-sent')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-contacted')).includes('1'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('3'))
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-review')), '待审核2')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-push')), '跟进中3')
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')), '已结束3')
  assert.equal(findByTestId(harness.tree, 'flow-lead-ALL-P').length, 1)
  assert.equal(findByTestId(harness.tree, 'flow-lead-ALL-P2').length, 1)
  // The verification read GET /leads?limit=500 (no state, no scope, no library) and no POST happened.
  const allLeadReads = calls.filter(
    (call) =>
      call.url.pathname === '/deepsale/api/v1/leads' &&
      !call.url.searchParams.get('state') &&
      call.url.searchParams.get('limit') === '500',
  )
  assert.equal(allLeadReads.length, 1)
  assert.equal(allLeadReads[0].url.searchParams.get('scope'), null)
  assert.ok(calls.every((call) => call.method === 'GET'))
  assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/runs').length, 0)
  // Push tab uses accepted scope=ran deliveries enriched from approved leads (title never blank).
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'push-ALL-PUSH').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-ALL-PUSH-2').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'push-title-ALL-PUSH')), '待推送真标题')
  assert.equal(textOf(byTestId(harness.tree, 'push-title-ALL-PUSH-2')), '待推送二')
  assert.notEqual(textOf(byTestId(harness.tree, 'push-title-ALL-PUSH')), '（无标题）')
  assert.equal(textOf(byTestId(harness.tree, 'push-summary-ALL-PUSH')), '待推送真实摘要')
  assert.equal(textOf(byTestId(harness.tree, 'push-summary-ALL-PUSH-2')), '待推送二摘要')
  // Sent tab: old-engine archive calls ignore scope; all 3 rejected leads are in runs.
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'archive-lead-ALL-AUTO-1').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-ALL-AUTO-2').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-lead-ALL-HUMAN').length, 1)
  assert.ok(
    calls.some(
      (call) =>
        call.url.pathname === '/deepsale/api/v1/leads' &&
        call.url.searchParams.get('state') === 'rejected_auto' &&
        call.url.searchParams.get('scope') === 'ran',
    ),
  )

  // Old engine with no run rows at all: honest fallback, never invent a ran scope.
  {
    const noRunsCalls = []
    const noRunsHarness = createHookHarness()
    const noRunsClient = loadClient(
      (path) => {
        const url = new URL(path, 'http://local.invalid')
        noRunsCalls.push({ url, method: 'GET' })
        const base = { ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' }
        if (url.pathname === '/deepsale/api/v1/status') return responseOf(Object.assign({}, base, { status: { funnel: allFunnel } }))
        if (url.pathname === '/deepsale/api/v1/runs') return responseOf(Object.assign({}, base, { runs: [] }))
        if (url.pathname === '/deepsale/api/v1/deliveries') return responseOf(Object.assign({}, base, { items: [], targets: [] }))
        if (url.pathname === '/deepsale/api/v1/leads') return responseOf(Object.assign({}, base, { leads: [] }))
        return responseOf(base)
      },
      noRunsHarness.react,
    )
    noRunsHarness.mount(noRunsClient.ReviewView, {
      data: Object.assign({}, baseData, { runs: [] }),
      busy: false,
      switchingClient: false,
      scopeKey: 'agency/client_alpha::client_alpha',
      act: () => Promise.resolve(),
      loading: false,
      onOpenLead: () => {},
    })
    byTestId(noRunsHarness.tree, 'focusbar-toggle').props.onClick()
    await flush(noRunsHarness)
    const errorNode = byTestId(noRunsHarness.tree, 'focusbar-error')
    assert.ok(errorNode)
    assert.equal(
      textOf(errorNode),
      '当前引擎未提供「只看跑过的批次」范围（没有可用的运行批次），已恢复显示全部历史。',
    )
    assert.equal(textOf(byTestId(noRunsHarness.tree, 'focusbar-text')), '正在显示全部历史：8 条')
    assert.equal(noRunsCalls.filter((call) => call.url.pathname === '/deepsale/api/v1/runs').length, 1)
  }
})

test('Ran fallback verification (a): old engine without scope field accepts 131/131 leads in runs on ReviewView and LeadsView', async () => {
  const runs = []
  for (let index = 1; index <= 21; index += 1) runs.push({ batch_id: 'batch-' + index })
  const leads = []
  for (let index = 1; index <= 131; index += 1) {
    leads.push({
      lead_id: index,
      lead_code: 'ALL131-' + String(index).padStart(3, '0'),
      task_id: 'task-1',
      state: 'pending_review',
      pack_name: 'design',
      pack_version: '1.0.0',
      title: '全量标题 ' + index,
      summary: '全量摘要 ' + index,
      analysis: { reason: '全量摘要 ' + index },
      batches: ['batch-' + (((index - 1) % 21) + 1)],
      created_at: '2026-12-20T08:00:00+08:00',
    })
  }
  const funnel = {
    total_leads: 131,
    pending_review: 131,
    needs_rejudge: 0,
    unresolved: 0,
    rejected_auto: 0,
    rejected_human: 0,
    approved: 0,
    delivered_cards: 0,
    pending_push: 0,
    feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 },
  }
  const identity = { ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' }
  const makeFetch = (calls) => (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ url, method: (init && init.method) || 'GET' })
    if (url.pathname === '/deepsale/api/v1/status') {
      // Old engine ignores ?scope=ran and never returns a top-level scope field.
      return responseOf(Object.assign({}, identity, { status: { funnel } }))
    }
    if (url.pathname === '/deepsale/api/v1/deliveries') {
      return responseOf(Object.assign({}, identity, { items: [], targets: [] }))
    }
    if (url.pathname === '/deepsale/api/v1/leads') {
      const state = url.searchParams.get('state') || ''
      if (state === 'approved') return responseOf(Object.assign({}, identity, { leads: [] }))
      return responseOf(Object.assign({}, identity, { leads }))
    }
    if (url.pathname === '/deepsale/api/v1/runs') {
      return responseOf(Object.assign({}, identity, { runs }))
    }
    return responseOf(identity)
  }

  // ReviewView: verification sees 131/131 in runs -> enters ran view, no error.
  {
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(makeFetch(calls), harness.react)
    harness.mount(client.ReviewView, {
      data: {
        packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
        runs,
        queue: { queue: [], count: 0 },
        leadsPending: leads,
        deliveries: { items: [], targets: [] },
        status: { status: { funnel } },
      },
      busy: false,
      switchingClient: false,
      scopeKey: 'agency/client_alpha::client_alpha',
      act: () => Promise.resolve(),
      loading: false,
      onOpenLead: () => {},
    })
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：131 条')
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(findByTestId(harness.tree, 'focusbar-error').length, 0)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：131 条（历史 131 条已隐藏）')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '显示全部历史')
    assert.ok(textOf(byTestId(harness.tree, 'pipeline-collect')).includes('131'))
    assert.equal(textOf(byTestId(harness.tree, 'review-tab-review')), '待审核131')
    assert.equal(findByTestId(harness.tree, 'flow-lead-ALL131-001').length, 1)
    const verifyGets = calls.filter(
      (call) =>
        call.url.pathname === '/deepsale/api/v1/leads' &&
        !call.url.searchParams.get('state') &&
        call.url.searchParams.get('limit') === '500',
    )
    assert.equal(verifyGets.length, 1)
    assert.equal(verifyGets[0].url.searchParams.get('scope'), null)
    assert.ok(calls.every((call) => call.method === 'GET'))
    assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/runs').length, 0)
    const before = calls.length
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(calls.length, before)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：131 条')
  }

  // LeadsView: same old engine; verification passes -> focusbar enters ran view, no error.
  {
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(makeFetch(calls), harness.react)
    harness.mount(
      client.LeadsView,
      leadsProps({
        data: {
          packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
          runs,
          leads: [],
        },
      }),
    )
    await harness.settle(8)
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：131 条')
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(findByTestId(harness.tree, 'focusbar-error').length, 0)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '只看实际跑过的批次：131 条（历史 131 条已隐藏）')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '显示全部历史')
    const summary = textOf(byTestId(harness.tree, 'leads-summary'))
    assert.ok(summary.includes('库内 131 条'))
    assert.ok(summary.includes('当前筛选 131 条'))
    assert.equal(visibleLeadRowIds(harness.tree).length, 131)
    const verifyGets = calls.filter(
      (call) =>
        call.url.pathname === '/deepsale/api/v1/leads' &&
        !call.url.searchParams.get('library') &&
        !call.url.searchParams.get('state') &&
        call.url.searchParams.get('limit') === '500',
    )
    assert.equal(verifyGets.length, 1)
    assert.equal(verifyGets[0].url.searchParams.get('scope'), null)
    assert.ok(calls.every((call) => call.method === 'GET'))
    assert.equal(calls.filter((call) => call.url.pathname === '/deepsale/api/v1/runs').length, 0)
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：131 条')
  }
})

test('Ran fallback verification (b): a lead outside runs, missing batches or a 500-row truncated list falls back to all history with an error', async () => {
  const identity = { ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' }
  const makeLeads = (count, options) => {
    const opts = options || {}
    const list = []
    for (let index = 1; index <= count; index += 1) {
      list.push({
        lead_id: index,
        lead_code: 'OUT-' + String(index).padStart(3, '0'),
        task_id: 'task-1',
        state: 'pending_review',
        pack_name: 'design',
        pack_version: '1.0.0',
        title: '核查标题 ' + index,
        summary: '核查摘要 ' + index,
        analysis: { reason: '核查摘要 ' + index },
        batches: opts.onlyLastOutside && index === count ? ['batch-other'] : ['batch-1'],
        created_at: '2026-12-20T08:00:00+08:00',
      })
    }
    if (opts.missingBatchesAt) list[opts.missingBatchesAt - 1].batches = []
    return list
  }
  const funnelFor = (list) => ({
    total_leads: list.length,
    pending_review: list.length,
    needs_rejudge: 0,
    unresolved: 0,
    rejected_auto: 0,
    rejected_human: 0,
    approved: 0,
    delivered_cards: 0,
    pending_push: 0,
    feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 },
  })
  const makeFetch = (calls, list, runs) => (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ url, method: (init && init.method) || 'GET' })
    if (url.pathname === '/deepsale/api/v1/status') {
      return responseOf(Object.assign({}, identity, { status: { funnel: funnelFor(list) } }))
    }
    if (url.pathname === '/deepsale/api/v1/deliveries') {
      return responseOf(Object.assign({}, identity, { items: [], targets: [] }))
    }
    if (url.pathname === '/deepsale/api/v1/leads') {
      const state = url.searchParams.get('state') || ''
      if (state === 'approved') return responseOf(Object.assign({}, identity, { leads: [] }))
      return responseOf(Object.assign({}, identity, { leads: list }))
    }
    if (url.pathname === '/deepsale/api/v1/runs') {
      return responseOf(Object.assign({}, identity, { runs }))
    }
    return responseOf(identity)
  }
  const packs = [{ name: 'design', version: '1.0.0', display_name: '设计' }]

  // ReviewView: last lead is not in runs -> cannot verify -> all history + explicit error.
  {
    const list = makeLeads(6, { onlyLastOutside: true })
    const runs = [{ batch_id: 'batch-1' }]
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(makeFetch(calls, list, runs), harness.react)
    harness.mount(client.ReviewView, {
      data: {
        packs,
        runs,
        queue: { queue: [], count: 0 },
        leadsPending: list,
        deliveries: { items: [], targets: [] },
        status: { status: { funnel: funnelFor(list) } },
      },
      busy: false,
      switchingClient: false,
      scopeKey: 'agency/client_alpha::client_alpha',
      act: () => Promise.resolve(),
      loading: false,
      onOpenLead: () => {},
    })
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const errorNode = byTestId(harness.tree, 'focusbar-error')
    assert.ok(errorNode)
    assert.ok(textOf(errorNode).includes('无法确认全部线索都属于跑过的批次'))
    assert.ok(textOf(errorNode).endsWith('已恢复显示全部历史。'))
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：6 条')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')
    assert.equal(findByTestId(harness.tree, 'flow-lead-OUT-001').length, 1)
    assert.ok(calls.every((call) => call.method === 'GET'))
  }

  // LeadsView: a lead with missing batches -> cannot verify -> all history + error, all rows kept.
  {
    const list = makeLeads(6, { missingBatchesAt: 2 })
    const runs = [{ batch_id: 'batch-1' }]
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(makeFetch(calls, list, runs), harness.react)
    harness.mount(client.LeadsView, leadsProps({ data: { packs, runs, leads: [] } }))
    await harness.settle(8)
    await flush(harness)
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：6 条')
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const errorNode = byTestId(harness.tree, 'focusbar-error')
    assert.ok(errorNode)
    assert.ok(textOf(errorNode).includes('无法确认全部线索都属于跑过的批次'))
    assert.ok(textOf(errorNode).endsWith('已恢复显示全部历史。'))
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：6 条')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')
    assert.equal(visibleLeadRowIds(harness.tree).length, 6)
    assert.ok(calls.every((call) => call.method === 'GET'))
  }

  // ReviewView: a 500-row /leads list is truncated -> cannot verify -> all history + error.
  {
    const list = makeLeads(500)
    const runs = [{ batch_id: 'batch-1' }]
    const calls = []
    const harness = createHookHarness()
    const client = loadClient(makeFetch(calls, list, runs), harness.react)
    harness.mount(client.ReviewView, {
      data: {
        packs,
        runs,
        queue: { queue: [], count: 0 },
        leadsPending: [],
        deliveries: { items: [], targets: [] },
        status: { status: { funnel: funnelFor(list) } },
      },
      busy: false,
      switchingClient: false,
      scopeKey: 'agency/client_alpha::client_alpha',
      act: () => Promise.resolve(),
      loading: false,
      onOpenLead: () => {},
    })
    byTestId(harness.tree, 'focusbar-toggle').props.onClick()
    await flush(harness)
    const errorNode = byTestId(harness.tree, 'focusbar-error')
    assert.ok(errorNode)
    assert.ok(textOf(errorNode).includes('线索超过 500 条上限，无法完整自算'))
    assert.ok(textOf(errorNode).endsWith('已恢复显示全部历史。'))
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-text')), '正在显示全部历史：500 条')
    assert.equal(textOf(byTestId(harness.tree, 'focusbar-toggle')), '只看跑过的批次')
  }
})

test('Round 2 batch push: N = min(10, visible 待推送), first click only opens confirmation, confirm POSTs authorize only those N rows', async () => {
  const posts = []
  const notices = []
  const items = []
  for (let index = 1; index <= 12; index += 1) {
    items.push({
      lead_code: 'DS-BP-' + index,
      lead_id: 600 + index,
      task_id: 'task-bp',
      status: 'awaiting_authorize',
      content_revision: 'rev-bp-' + index,
      title: '批量待推送标题 ' + index,
      summary: '批量待推送摘要 ' + index,
      text: 'RAW-BATCH-TEXT-' + index,
      pack: { name: 'design', version: '1.0.0' },
      can_authorize: true,
      can_cancel: true,
      simulated: true,
      real_outbound: false,
    })
  }
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    if (method === 'POST') {
      posts.push({ path: String(path), body: init && typeof init.body === 'string' ? JSON.parse(init.body) : null })
      return responseOf({ ok: true, status: 'delivered' })
    }
    return responseOf({ ok: true, workspace: 'self-hosted/default', client: 'default', leads: [] })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  harness.mount(client.ReviewView, {
    data: {
      packs: [
        { name: 'design', version: '1.0.0', display_name: '设计' },
        { name: 'travel', version: '1.0.0', display_name: '旅游' },
      ],
      runs: [{ task_id: 'task-bp', pack: { name: 'design', version: '1.0.0' } }],
      queue: { queue: [], count: 0 },
      leadsPending: [],
      deliveries: { items, targets: [{ id: 'simulated_local', label: '本地模拟出口' }] },
      status: { status: { funnel: { total_leads: 12, pending_review: 0, pending_push: 12, rejected_human: 0, rejected_auto: 0, feedback: {} } } },
    },
    busy: false,
    switchingClient: false,
    scopeKey: 'self-hosted/default',
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => {
          notices.push(message(doc))
          return doc
        }),
    loading: false,
    onOpenLead: () => {},
  })
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'batch-push').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'batch-push')), '批量推送（最多 10 条）')
  assert.equal(byTestId(harness.tree, 'batch-push').props.className, 'btn primary')
  assert.equal(byTestId(harness.tree, 'batch-push').props['data-primary'], 'true')
  assert.equal(byTestId(harness.tree, 'batch-push').props.disabled, false)
  // All 12 rows are compact — title + summary + badge + next link; no raw text.
  assert.equal(findByTestId(harness.tree, 'push-DS-BP-1').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-DS-BP-12').length, 1)
  assert.equal(textOf(byTestId(harness.tree, 'push-list')).includes('RAW-BATCH-TEXT'), false)

  // First click only opens the second-step confirmation; no POST happens.
  byTestId(harness.tree, 'batch-push').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'batch-push-confirm').length, 1)
  assert.ok(textOf(byTestId(harness.tree, 'batch-push-confirm')).includes('二次确认：批量推送（仅本地模拟，无真实外发）'))
  assert.ok(textOf(byTestId(harness.tree, 'batch-push-confirm')).includes('前 10 条'))
  assert.equal(posts.length, 0)
  // Cancel closes the confirmation without writing anything.
  byTestId(harness.tree, 'batch-push-confirm-cancel').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'batch-push-confirm').length, 0)
  assert.equal(posts.length, 0)

  // Pack filter with zero rows hides the batch push button (live 46_push_empty_travel); no confirmation opens.
  byTestId(harness.tree, 'push-pack-filter-travel').props.onClick()
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'batch-push').length, 0)
  assert.equal(findByTestId(harness.tree, 'batch-push-confirm').length, 0)
  assert.equal(posts.length, 0)
  byTestId(harness.tree, 'push-pack-all').props.onClick()
  await flush(harness)
  assert.equal(textOf(byTestId(harness.tree, 'batch-push')), '批量推送（最多 10 条）')

  // Confirm posts authorize for exactly the first 10 visible rows; never the 11th/12th.
  byTestId(harness.tree, 'batch-push').props.onClick()
  await flush(harness)
  byTestId(harness.tree, 'batch-push-confirm-final').props.onClick()
  await flush(harness)
  await harness.settle(4)
  assert.equal(posts.length, 10)
  assert.ok(posts.every((call) => call.path.endsWith('/deliveries/authorize')))
  assert.deepEqual(posts.map((call) => call.body.lead_code), items.slice(0, 10).map((item) => item.lead_code))
  assert.ok(
    posts.every(
      (call) =>
        call.body.actor === 'human' &&
        call.body.confirm === true &&
        call.body.target === 'simulated_local' &&
        call.body.scope === 'im_card' &&
        call.body.content_revision === 'rev-bp-' + (posts.findIndex((entry) => entry.body.lead_code === call.body.lead_code) + 1),
    ),
  )
  assert.ok(notices.some((text) => text.includes('已批量本地模拟推送 10 条（无真实外发）')))
  assert.equal(findByTestId(harness.tree, 'batch-push-confirm').length, 0)
})

test('Round 4 D2-01/O-02/O-03: task detail action row wraps inside card, copy-path uses btn mini, query-plan-pack takes a full row', async () => {
  // --- D2-01 static CSS locks (source + built bundle) ---
  const jdActsBlock = sourceCode.slice(
    sourceCode.indexOf('#deepsale-oss-root .jd-acts {'),
    sourceCode.indexOf('\n', sourceCode.indexOf('#deepsale-oss-root .jd-acts {')),
  )
  assert.ok(jdActsBlock.includes('flex-wrap: wrap'))
  assert.ok(jdActsBlock.includes('min-width: 0'))
  assert.ok(jdActsBlock.includes('max-width: 100%'))
  assert.equal(jdActsBlock.includes('flex: 0 0 auto'), false)
  assert.equal(/\.jd-acts \{[^}]*flex-wrap:\s*nowrap/.test(sourceCode), false)
  const jdHeadBlock = sourceCode.slice(
    sourceCode.indexOf('#deepsale-oss-root .jd-h {'),
    sourceCode.indexOf('\n', sourceCode.indexOf('#deepsale-oss-root .jd-h {')),
  )
  assert.ok(jdHeadBlock.includes('flex-wrap: wrap'))
  assert.ok(jdHeadBlock.includes('min-width: 0'))
  assert.ok(sourceCode.includes('#deepsale-oss-root .ds-task-detail { gap: 12px; min-width: 0; }'))
  assert.ok(sourceCode.includes('#deepsale-oss-root .ds-task-right,\n#deepsale-oss-root .ds-task-split > * { min-width: 0; }'))
  const narrowContainer = sourceCode.slice(
    sourceCode.indexOf('@container dsroot (max-width: 1000px) {'),
    sourceCode.indexOf('@container dsroot (max-width: 900px) {'),
  )
  assert.ok(narrowContainer.includes('#deepsale-oss-root .jd-acts { flex: 1 1 100%; }'))
  assert.ok(narrowContainer.includes('#deepsale-oss-root .jd-acts > .btn.primary { flex: 1 1 100%; }'))
  const narrowMedia = sourceCode.slice(
    sourceCode.indexOf('@media (max-width: 1000px) {'),
    sourceCode.indexOf('@media (max-width: 820px) {'),
  )
  assert.ok(narrowMedia.includes('#deepsale-oss-root .jd-acts { flex: 1 1 100%; }'))
  assert.ok(narrowMedia.includes('#deepsale-oss-root .jd-acts > .btn.primary { flex: 1 1 100%; }'))

  // --- O-03 query-plan-pack full-row rule ---
  const queryPlanRule = sourceCode.slice(
    sourceCode.indexOf('#deepsale-oss-root .ds-card[data-testid="query-plan-panel"] .ds-row > select.ds-long-select {'),
    sourceCode.indexOf('#deepsale-oss-root .ds-field > select.ds-long-select {'),
  )
  assert.ok(queryPlanRule.includes('flex: 1 1 100%;'))
  assert.ok(queryPlanRule.includes('min-width: min(320px, 100%);'))
  assert.ok(queryPlanRule.includes('max-width: 100%;'))

  // --- O-02 copy-path class on the shared button ---
  assert.ok(sourceCode.includes("className: props.className || 'btn mini',"))
  assert.ok(sourceCode.includes("'data-testid': props.testId || 'copy-path',"))

  // --- built bundle carries the same CSS locks ---
  for (const needle of [
    'flex: 0 1 auto; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; min-width: 0; max-width: 100%; margin-left: auto;',
    '.ds-task-detail { gap: 12px; min-width: 0; }',
    '.ds-task-split > * { min-width: 0; }',
    '#deepsale-oss-root .jd-acts { flex: 1 1 100%; }',
    '#deepsale-oss-root .jd-acts > .btn.primary { flex: 1 1 100%; }',
    'min-width: min(320px, 100%);',
    "className: props.className || 'btn mini',",
  ]) {
    assert.ok(builtCode.includes(needle), needle)
  }

  // --- QueryPlanPanel keeps options/title/behaviour and exposes ds-long-select ---
  const planClient = loadClient()
  const planPacks = [
    { name: 'design', version: '1.0.0', display_name: '远程高客单专业设计外包', source: 'workspace' },
    { name: 'dental', version: '1.0.0', display_name: '本地口腔医院高客单正畸种植', source: 'builtin' },
  ]
  const planTree = planClient.QueryPlanPanel({
    packs: planPacks,
    selectedPackKey: 'dental@1.0.0',
    onSelectPackKey: () => {},
    busy: false,
    scopeKey: 'self-hosted/default',
    onDone: () => {},
  })
  const planPack = byTestId(planTree, 'query-plan-pack')
  assert.ok(planPack)
  assert.equal(planPack.props.className, 'ds-long-select')
  assert.ok(optionsOf(planPack).some((option) => textOf(option) === '本地口腔医院高客单正畸种植（dental@1.0.0）'))
  assert.ok(String(planPack.props.title).includes('本地口腔医院高客单正畸种植（dental@1.0.0）'))

  // --- O-02 settings copy-path renders the design-system button with unchanged testid/text/behaviour ---
  const settingsHarness = createHookHarness()
  const settingsClient = loadClient(null, settingsHarness.react)
  settingsHarness.mount(settingsClient.InsightsView, {
    data: {
      workspace: {
        storage: { mode: 'self-hosted', workspace: 'default', client: 'default', db_size_bytes: 4096 },
        paths: [],
        exports: [
          {
            export_id: 'exp-r4',
            kind: 'csv',
            relative_path: 'exports/leads-r4.csv',
            item_count: 3,
            size_bytes: 2048,
            exported_at: '2026-12-24T10:00:00+08:00',
          },
        ],
      },
      packs: planPacks,
      readiness: { sources: [], risk: {}, judge: {}, sinks: [] },
      status: { status: { funnel: { total_leads: 0 } } },
    },
    busy: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'self-hosted/default',
  })
  const settingsCopies = findByTestId(settingsHarness.tree, 'copy-path')
  assert.equal(settingsCopies.length, 1)
  assert.equal(settingsCopies[0].props.className, 'btn mini')
  assert.equal(textOf(settingsCopies[0]), '复制相对路径')
  assert.equal(settingsCopies[0].props.disabled, false)

  // --- D2-01 render contract for batch 22 and batch 20 detail cards (run-df8d613316bc1504) ---
  const runs = []
  for (let index = 1; index <= 22; index += 1) {
    const pad = String(index).padStart(2, '0')
    const is22 = index === 22
    const is20 = index === 20
    runs.push({
      run_id: is22 ? 'run-fda5dfb5bdd160fb' : is20 ? 'run-df8d613316bc1504' : 'run-r4-' + pad,
      task_id: 'task-r4',
      batch_id: 'batch-r4-' + pad,
      pack: { name: 'design', version: '1.0.0' },
      source: 'bsk',
      status: 'completed',
      stage: 'completed',
      goal: '远程高客单专业设计外包',
      created_at: '2026-12-24T10:' + pad + ':00+08:00',
      counts: { leads_total: is22 ? 4 : is20 ? 5 : 1, pending_review: 0 },
      plan: { queries: ['杭州 设计 外包'] },
      reject_reasons: [{ label: '同行广告', count: 3 }],
    })
  }
  const mountDetail = (runId) => {
    const harness = createHookHarness()
    const client = loadClient(null, harness.react)
    harness.mount(client.TasksView, {
      data: { packs: planPacks, runs, leads: [], leadsPending: [], readiness: { sources: [], risk: {} } },
      busy: false,
      act: () => Promise.resolve(),
      loading: false,
      nonce: 0,
      setNotice: () => {},
      selectedPackKey: 'design@1.0.0',
      onSelectPackKey: () => {},
      scopeKey: 'self-hosted/default',
      selectedTaskId: 'task-r4',
      selectedRunId: runId,
      onOpenReview: () => {},
      onOpenBatch: () => {},
    })
    return harness
  }
  for (const scenario of [
    { runId: 'run-fda5dfb5bdd160fb', batchLabel: '第 22 批', primary: '查看本批线索 · 4 条' },
    { runId: 'run-df8d613316bc1504', batchLabel: '第 20 批', primary: '查看本批线索 · 5 条' },
  ]) {
    const harness = mountDetail(scenario.runId)
    const detail = byTestId(harness.tree, 'run-' + scenario.runId)
    assert.ok(detail, scenario.runId)
    assert.ok(String(detail.props.className).includes('ds-task-detail'))
    assert.ok(textOf(detail).includes(scenario.batchLabel))
    const acts = findByType(detail, 'div').find((node) => node.props && node.props.className === 'jd-acts')
    assert.ok(acts, 'jd-acts container')
    const buttons = findByType(acts, 'button')
    assert.equal(buttons.length, 5)
    assert.deepEqual(
      buttons.map((button) => button.props['data-testid']),
      ['schedule-task', 'open-batch', 'rerun-same', 'rerun-task', 'requery-task'],
    )
    assert.equal(textOf(buttons[0]), '定时任务')
    assert.equal(buttons[0].props.disabled, false)
    assert.equal(typeof buttons[0].props.onClick, 'function')
    assert.ok(String(buttons[0].props.title).includes('定时任务'))
    assert.equal(textOf(buttons[1]), scenario.primary)
    assert.ok(String(buttons[1].props.className).includes('btn primary'))
    assert.equal(buttons[1].props['data-primary'], 'true')
    assert.equal(Boolean(buttons[1].props.disabled), false)
    assert.equal(textOf(buttons[2]), '开跑第 23 批')
    assert.equal(Boolean(buttons[2].props.disabled), false)
    assert.equal(textOf(buttons[3]), '改需求再跑')
    assert.equal(buttons[4].props['data-testid'], 'requery-task')
    assert.equal(textOf(buttons[4]), '换词再跑')
    assert.ok(String(buttons[4].props.title).includes('不伪造新词'))
  }
})

test('Round 5 D5-01: view switches reset .ds-main scrollTop to 0; same-view updates and drawer open/close never reset', async () => {
  // --- static locks: source + built bundle ---
  for (const [label, code] of [
    ['source', sourceCode],
    ['built', builtCode],
  ]) {
    const start = code.indexOf('function DeepSalePanel()')
    assert.ok(start >= 0, label + ' DeepSalePanel')
    const panel = code.slice(start)
    assert.ok(panel.includes('const mainRef = React.useRef ? React.useRef(null) : { current: null }'), label + ' mainRef')
    assert.ok(panel.includes("{ ref: mainRef, className: 'ds-main', 'data-testid': 'ds-main' },"), label + ' main ref')
    assert.ok(panel.includes('const resetMainScroll = () => {'), label + ' resetMainScroll')
    assert.ok(panel.includes('if (node) node.scrollTop = 0'), label + ' scrollTop zero')
    assert.ok(panel.includes('const goView = (next) => {'), label + ' goView')
    assert.ok(panel.includes('resetMainScroll()\n    setView(next)'), label + ' goView resets before setView')
    assert.equal((panel.match(/scrollTop/g) || []).length, 1, label + ' scrollTop only in resetMainScroll (no data/refresh effect)')
    assert.equal((panel.match(/setView\(/g) || []).length, 1, label + ' all DeepSalePanel view changes go through goView')
    assert.equal((panel.match(/goView\(/g) || []).length, 7, label + ' 7 view-entry handlers call goView')
    assert.ok(panel.includes('goView(next)'), label + ' switchView')
    assert.equal((panel.match(/goView\('review'\)/g) || []).length, 4, label + ' openReview/openBatch/showAll/gotoPush')
    assert.ok(panel.includes("goView('tasks')"), label + ' backToTasks')
    assert.ok(panel.includes("goView('insights')"), label + ' gotoInsights')
  }

  // --- behaviour with real DeepSalePanel handlers (hook harness + fake main node) ---
  const pendingLead = Object.assign({}, REVIEW_LEAD, {
    lead_id: 61,
    lead_code: 'DS-R5-OBJ',
    task_id: 'task-r5',
  })
  const rejectedLead = Object.assign({}, REVIEW_LEAD, {
    lead_id: 62,
    lead_code: 'DS-R5-REJ',
    task_id: 'task-r5',
    state: 'rejected_human',
    decision: { reason_text: '同行广告' },
  })
  const router = panelRouter([pendingLead, rejectedLead], {
    funnel: { pending_review: 1, pending_push: 0, approved: 0, delivered_cards: 0, feedback: {} },
    runs: [
      {
        run_id: 'run-r5-1',
        task_id: 'task-r5',
        batch_id: 'batch-r5',
        pack: { name: 'design', version: '1.0.0' },
        source: 'bsk',
        status: 'completed',
        stage: 'completed',
        created_at: '2026-12-24T10:00:00+08:00',
        counts: { leads_total: 1, pending_review: 1 },
        plan: { queries: ['杭州 设计 外包'] },
        reject_reasons: [],
      },
    ],
  })
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  await harness.settle(8)
  const mainNode = () => findByType(harness.tree, 'main').find((node) => node.props && node.props['data-testid'] === 'ds-main')
  assert.ok(mainNode(), 'ds-main rendered')
  assert.ok(mainNode().props.ref && typeof mainNode().props.ref === 'object', 'ds-main carries mainRef')
  const fakeMain = { scrollTop: 0 }
  mainNode().props.ref.current = fakeMain

  // Scrolled 线索库 bottom -> nav to 数据看板: resets to 0 and the new view renders.
  fakeMain.scrollTop = 131
  byTestId(harness.tree, 'tab-leads').props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(findByTestId(harness.tree, 'view-leads').length, 1)
  assert.equal(fakeMain.scrollTop, 0)
  assert.equal(byTestId(harness.tree, 'tab-leads').props['aria-current'], 'page')

  // Same-view refresh must NOT reset the scroll position.
  fakeMain.scrollTop = 123
  byTestId(harness.tree, 'refresh-all').props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(findByTestId(harness.tree, 'view-leads').length, 1)
  assert.equal(fakeMain.scrollTop, 123)

  // Same-view pack filter must NOT reset the scroll position (nor does switching back).
  fakeMain.scrollTop = 111
  const travelChip = byTestId(harness.tree, 'leads-pack-travel')
  assert.ok(travelChip, 'leads pack filter chip')
  travelChip.props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(fakeMain.scrollTop, 111)
  byTestId(harness.tree, 'leads-pack-all').props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(fakeMain.scrollTop, 111)

  // Opening and closing the lead drawer must NOT reset the scroll position.
  fakeMain.scrollTop = 99
  const pendingRow = byTestId(harness.tree, 'lead-row-DS-R5-OBJ')
  assert.ok(pendingRow, 'pending lead row')
  pendingRow.props.onClick()
  await harness.settle(6)
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 1)
  assert.equal(fakeMain.scrollTop, 99)
  byTestId(harness.tree, 'lead-drawer-close').props.onClick()
  await harness.settle(6)
  assert.equal(findByTestId(harness.tree, 'lead-drawer').length, 0)
  assert.equal(fakeMain.scrollTop, 99)

  // Drawer "查看调词与偏好" (gotoInsights) resets to 0.
  fakeMain.scrollTop = 66
  const rejectedRow = byTestId(harness.tree, 'lead-row-DS-R5-REJ')
  assert.ok(rejectedRow, 'rejected lead row')
  rejectedRow.props.onClick()
  await harness.settle(6)
  const tuningButton = byTestId(harness.tree, 'drawer-goto-tuning-DS-R5-REJ')
  assert.ok(tuningButton, 'drawer goto tuning button')
  assert.equal(fakeMain.scrollTop, 66)
  tuningButton.props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(findByTestId(harness.tree, 'view-insights').length, 1)
  assert.equal(fakeMain.scrollTop, 0)

  // Nav back to 任务 resets again.
  fakeMain.scrollTop = 55
  byTestId(harness.tree, 'tab-tasks').props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(findByTestId(harness.tree, 'view-tasks').length, 1)
  assert.equal(fakeMain.scrollTop, 0)

  // 打开本批线索 (openBatchForTask) resets to 0; 返回任务 (backToTasks) resets to 0.
  fakeMain.scrollTop = 77
  const batchLeads = byTestId(harness.tree, 'batch-leads-run-r5-1')
  assert.ok(batchLeads, 'batch leads button')
  batchLeads.props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(findByTestId(harness.tree, 'view-review').length, 1)
  assert.equal(findByTestId(harness.tree, 'batch-focus').length, 1)
  assert.equal(fakeMain.scrollTop, 0)
  fakeMain.scrollTop = 88
  byTestId(harness.tree, 'batch-back').props.onClick()
  await harness.settle(12)
  await harness.settle(8)
  assert.equal(findByTestId(harness.tree, 'view-tasks').length, 1)
  assert.equal(fakeMain.scrollTop, 0)

  // openReviewForTask ("去线索处理" on an empty workspace) resets to 0.
  const emptyRouter = panelRouter([], {})
  const emptyHarness = createHookHarness()
  const emptyClient = loadClient(emptyRouter.fetchImpl, emptyHarness.react)
  emptyHarness.mount(emptyClient.DeepSalePanel, {})
  await emptyHarness.settle(12)
  await emptyHarness.settle(8)
  const emptyMain = findByType(emptyHarness.tree, 'main').find((node) => node.props && node.props['data-testid'] === 'ds-main')
  const emptyFake = { scrollTop: 0 }
  emptyMain.props.ref.current = emptyFake
  const gotoReview = findByType(emptyHarness.tree, 'button').find((node) => textOf(node) === '去线索处理')
  assert.ok(gotoReview, '去线索处理 button')
  emptyFake.scrollTop = 55
  gotoReview.props.onClick()
  await emptyHarness.settle(12)
  await emptyHarness.settle(8)
  assert.equal(findByTestId(emptyHarness.tree, 'view-review').length, 1)
  assert.equal(emptyFake.scrollTop, 0)
})

test('Round 5 D5-02: archive auto-reject note counts only pack-filtered rows (travel 0 hides note; design/all keep 121)', async () => {
  // --- static lock: filtered branch uses archivePackFiltered, not archiveBaseRows ---
  const wrongBranch =
    "packFilter !== 'all'\n      ? archiveBaseRows.filter((lead) => lead && lead.state === 'rejected_auto').length"
  const fixedBranch =
    "packFilter !== 'all'\n      ? archivePackFiltered.filter((lead) => lead && lead.state === 'rejected_auto').length"
  assert.equal(sourceCode.includes(wrongBranch), false, 'source no longer counts unfiltered rows')
  assert.ok(sourceCode.includes(fixedBranch), 'source counts pack-filtered rows')
  assert.equal(builtCode.includes(wrongBranch), false, 'bundle no longer counts unfiltered rows')
  assert.ok(builtCode.includes(fixedBranch), 'bundle counts pack-filtered rows')

  // --- behaviour: 121 design rejected_auto leads; 旅游 0 hides the note, 设计/全部 keep 121 ---
  const autoLeads = []
  for (let index = 1; index <= 121; index += 1) {
    autoLeads.push({
      lead_id: 'auto-' + index,
      lead_code: 'DS-AUTO-' + index,
      task_id: 'task-r5',
      state: 'rejected_auto',
      pack_name: 'design',
      pack_version: '1.0.0',
      reject_reason: { code: 'semantic_classification:noise', text: 'noise' },
      text: '自动拒绝线索 ' + index,
    })
  }
  const calls = []
  const fetchImpl = (path) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push(url)
    if (url.pathname === '/deepsale/api/v1/leads') {
      const state = url.searchParams.get('state')
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: state === 'rejected_auto' ? autoLeads : [],
      })
    }
    return responseOf({ ok: true, workspace: 'agency/client_alpha', client: 'client_alpha' })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const props = archiveReviewProps({
    data: {
      packs: [
        { name: 'design', version: '1.0.0', display_name: '设计' },
        { name: 'travel', version: '1.0.0', display_name: '旅游' },
        { name: 'aivideo', version: '1.0.0', display_name: 'AI 视频' },
      ],
      queue: { queue: [], count: 0 },
      leadsPending: [],
      deliveries: { items: [], targets: [] },
      status: {
        status: {
          funnel: { pending_review: 0, rejected_human: 0, rejected_auto: 121, feedback: {} },
        },
      },
    },
  })
  harness.mount(client.ReviewView, props)
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  await flush(harness)
  const noteText = '本页含 121 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。'
  const rowsOf = (tree) => {
    const rows = []
    walk(tree, (node) => {
      const id = node.props && node.props['data-testid']
      if (typeof id === 'string' && id.startsWith('archive-lead-')) rows.push(id)
    })
    return rows
  }
  assert.equal(rowsOf(harness.tree).length, 121)
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), noteText)

  // 旅游: 0 rows -> empty state and the note must be hidden.
  byTestId(harness.tree, 'pack-filter-travel').props.onClick()
  await flush(harness)
  assert.equal(rowsOf(harness.tree).length, 0)
  assert.equal(findByTestId(harness.tree, 'archive-empty').length, 1)
  assert.equal(findByTestId(harness.tree, 'archive-machine-note').length, 0)
  assert.equal(textOf(harness.tree).includes('机器初筛未通过'), false)
  assert.equal(textOf(harness.tree).includes('121 条机器初筛未通过'), false)

  // 设计: 121 rows -> note shows 121 again.
  byTestId(harness.tree, 'pack-filter-design').props.onClick()
  await flush(harness)
  assert.equal(rowsOf(harness.tree).length, 121)
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), noteText)

  // 全部: 121 rows -> note still shows 121.
  byTestId(harness.tree, 'pack-filter-all').props.onClick()
  await flush(harness)
  assert.equal(rowsOf(harness.tree).length, 121)
  assert.equal(textOf(byTestId(harness.tree, 'archive-machine-note')), noteText)
  assert.equal(calls.filter((url) => url.searchParams.get('state') === 'rejected_auto').length >= 1, true)
})
