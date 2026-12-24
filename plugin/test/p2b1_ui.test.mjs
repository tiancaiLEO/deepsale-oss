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
  assert.match(textarea.props.placeholder, /自然语言/)
  assert.match(textarea.props.placeholder, /选填/)
  assert.doesNotMatch(textarea.props.placeholder, /同行广告/)
  const passButton = byTestId(tree, 'review-pass')
  const rejectButton = byTestId(tree, 'review-reject')
  assert.equal(textOf(passButton), '通过')
  assert.equal(textOf(rejectButton), '拒绝')
  assert.equal(sourceCode.includes('QUICK_REJECT_REASONS'), false)
  // Only the two human review buttons exist; no preset quick-reject reason chips.
  const buttons = findByType(tree, 'button')
  assert.equal(buttons.some((node) => /快速拒绝|快捷拒因|一键拒绝/.test(textOf(node))), false)
  assert.equal(findByTestId(tree, 'quick-reject').length, 0)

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
  assert.equal(textOf(anchors[0]), '打开原帖')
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
            funnel: {
              pending_review: state.leads.filter((lead) => lead.state === 'pending_review').length,
              pending_push: 0,
              rejected_human: state.leads.filter((lead) => lead.state === 'rejected_human').length,
              feedback: {},
            },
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
          items: [],
          targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
        }),
      )
    }
    if (endpoint === '/leads') {
      return responseOf(
        Object.assign({}, identity(), {
          leads: state.leads.filter((lead) => lead.state === 'pending_review'),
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
  return (path, init) => {
    const url = new URL(path, 'http://local.invalid')
    calls.push({ path, init, url })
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
      const filtered = LEADS_DATA.filter((lead) => {
        if (state && lead.state !== state) return false
        if (task && lead.task_id !== task) return false
        if (pack && lead.pack_name + '@' + lead.pack_version !== pack) return false
        return true
      })
      return responseOf({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        leads: filtered,
      })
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

test('LeadsView local search, scope note, filters, relative-only export history and scope reset', async () => {
  const calls = []
  const copied = []
  const harness = createHookHarness()
  const client = loadClient(leadsFetch(calls), harness.react, {
    navigator: {
      clipboard: {
        writeText: (value) => {
          copied.push(value)
          return Promise.resolve()
        },
      },
    },
  })
  const props = leadsProps()
  harness.mount(client.LeadsView, props)
  await harness.settle()
  const initialCalls = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads')
  assert.equal(initialCalls.length, 1)
  assert.equal(initialCalls[0].url.searchParams.get('limit'), '500')
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-C3').length, 1)
  const scopeNode = byTestId(harness.tree, 'leads-search-scope')
  assert.match(textOf(scopeNode), /已载入的 3 条/)
  assert.match(textOf(scopeNode), /500/)
  const stateSelect = byTestId(harness.tree, 'leads-state-filter')
  assert.ok(optionsOf(stateSelect).some((option) => option.props.value === 'unresolved' && textOf(option) === '未判定/中止'))
  const taskSelect = byTestId(harness.tree, 'leads-task-filter')
  assert.ok(optionsOf(taskSelect).some((option) => option.props.value === 'task-1' && textOf(option) === '找杭州口腔诊所客户'))
  const packSelect = byTestId(harness.tree, 'leads-pack-filter')
  assert.ok(optionsOf(packSelect).some((option) => option.props.value === 'travel@1.0.0' && textOf(option) === '旅行（1.0.0）'))

  // Local search over loaded rows: keyword, reject reason, mapped task goal.
  const search = byTestId(harness.tree, 'leads-search-input')
  search.props.onChange({ target: { value: '牙科' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 0)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '同行广告' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  const unsafeRowText = textOf(byTestId(harness.tree, 'lead-row-DS-B2'))
  assert.ok(unsafeRowText.includes('原帖链接不可用'))
  assert.equal(unsafeRowText.includes('javascript:alert(1)'), false)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '旅行社合作' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '' } })
  await flush(harness)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-C3').length, 1)

  // Server-side filters still request the matching query; search stays local.
  byTestId(harness.tree, 'leads-state-filter').props.onChange({ target: { value: 'unresolved' } })
  await flush(harness)
  const stateCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(stateCall.url.searchParams.get('state'), 'unresolved')
  assert.equal(stateCall.url.searchParams.get('limit'), '500')
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-C3').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  byTestId(harness.tree, 'leads-state-filter').props.onChange({ target: { value: '' } })
  await flush(harness)
  byTestId(harness.tree, 'leads-pack-filter').props.onChange({ target: { value: 'travel@1.0.0' } })
  await flush(harness)
  const packCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(packCall.url.searchParams.get('pack'), 'travel@1.0.0')
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  byTestId(harness.tree, 'leads-pack-filter').props.onChange({ target: { value: '' } })
  await flush(harness)
  byTestId(harness.tree, 'leads-task-filter').props.onChange({ target: { value: 'task-2' } })
  await flush(harness)
  const taskCall = calls.filter((call) => call.url.pathname === '/deepsale/api/v1/leads').pop()
  assert.equal(taskCall.url.searchParams.get('task_id'), 'task-2')
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-B2').length, 1)
  assert.equal(findByTestId(harness.tree, 'lead-row-DS-A1').length, 0)
  byTestId(harness.tree, 'leads-task-filter').props.onChange({ target: { value: '' } })
  await flush(harness)

  // Export notice/list use relative paths only.
  const exportScope = textOf(byTestId(harness.tree, 'export-scope-label'))
  assert.ok(exportScope.includes('固定导出全工作区已通过项，不受上方状态/任务/包筛选影响'))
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
  copyPaths[0].props.onClick()
  await harness.settle(2)
  assert.deepEqual(copied, ['exports/leads-test.csv'])

  // Scope change clears local search and filters.
  byTestId(harness.tree, 'leads-search-input').props.onChange({ target: { value: '牙科' } })
  await flush(harness)
  harness.props = Object.assign({}, props, { scopeKey: 'agency/client_beta::client_beta' })
  await flush(harness)
  assert.equal(byTestId(harness.tree, 'leads-search-input').props.value, '')
  assert.equal(byTestId(harness.tree, 'leads-state-filter').props.value, '')
  assert.equal(byTestId(harness.tree, 'leads-task-filter').props.value, '')
  assert.equal(byTestId(harness.tree, 'leads-pack-filter').props.value, '')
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
  for (const heading of ['连接与工作区', '抓取来源与安全状态', '模型与付费源', '本机数据与导出历史', '行业包与客户偏好']) {
    assert.ok(text.includes(heading), heading)
  }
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
  assert.ok(text.includes('2C 接入'))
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

test('ReviewView push tab is local-simulation only and sent tab is an honest 2C placeholder', async () => {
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
  assert.equal(textOf(byTestId(harness.tree, 'review-tab-sent')).includes('已推送'), true)
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-panel').length, 1)
  assert.match(textOf(harness.tree), /不会调用企微\/飞书或任何外部服务，没有真实外发/)
  byTestId(harness.tree, 'review-tab-sent').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-sent-placeholder').length, 1)
  assert.match(textOf(harness.tree), /已推送 · 2C 阶段接入/)
  assert.match(textOf(harness.tree), /当前不展示、不伪造任何推送记录/)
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
  assert.ok(rowText.includes('非买家需求（噪声）'))
  assert.equal(rowText.includes('Semantic classification'), false)
  assert.equal(rowText.includes('buyer_active'), false)
  assert.equal(rowText.includes('rejected_auto'), false)
  byTestId(leadsHarness.tree, 'leads-search-input').props.onChange({ target: { value: '噪声' } })
  await flush(leadsHarness)
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-R9').length, 1)
  byTestId(leadsHarness.tree, 'leads-search-input').props.onChange({ target: { value: 'buyer_active' } })
  await flush(leadsHarness)
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-R9').length, 0)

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
  assert.ok(tasksText.includes('待审核（当前）'))
  assert.ok(tasksText.includes('跑批时快照待审核 16 条，当前实际待审核 13 条'))
  assert.ok(tasksText.includes('去审核 13 条'))
  assert.equal(tasksText.includes('去审核 16 条'), false)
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
  assert.ok(reviewText.includes('仅显示任务 task-new 的待审核线索（当前 2 条）'))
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
