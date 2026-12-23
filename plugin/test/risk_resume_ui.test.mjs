/**
 * Offline Node UX regressions for cross-source risk-wall labeling and the
 * explicit human "人工解除熔断" button.
 *
 * Loads the committed browser bundle through the same minimal module-loader and
 * pure React stub used by tests/plugin_ux_regressions.mjs. No DOM, network or
 * external package is used; every response is synthetic.
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

const root = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
const clientPath = join(root, 'plugin', 'lib', 'client.js')
const sourcePath = join(root, 'plugin', 'src', 'client', 'index.js')
const builtCode = readFileSync(clientPath, 'utf8')
const sourceCode = readFileSync(sourcePath, 'utf8')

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
    async settle(rounds = 8) {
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

function loadClient(fetchImpl, reactImpl) {
  const registrations = []
  const sandbox = {
    window: { __ModuleLoader__: { load: (entry) => registrations.push(entry) } },
    console,
    fetch: fetchImpl,
    setInterval: () => 0,
    clearInterval: () => {},
  }
  sandbox.globalThis = sandbox
  vm.createContext(sandbox)
  vm.runInContext(builtCode, sandbox)
  assert.equal(registrations.length, 1)
  return registrations[0].factory((name) => {
    if (name !== 'react') throw new Error('unexpected require ' + name)
    return reactImpl
  })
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

function optionsOf(select) {
  return (select.children || []).filter((child) => child && child.type === 'option')
}

const WALLED_RISK = {
  wall: true,
  walled: true,
  tripped: true,
  wall_reason: 'environment_error:bsk_cli_exit',
  blocked_reason: 'wall',
  can_resume: true,
  can_start_round: false,
  abnormal: false,
  risk_hits: 3,
  rounds_today: 2,
  daily_limit: 10,
  cooldown_s: 0,
}

const CLEARED_RISK = {
  wall: false,
  walled: false,
  tripped: false,
  wall_reason: null,
  blocked_reason: null,
  can_resume: false,
  can_start_round: true,
  abnormal: false,
  risk_hits: 3,
  rounds_today: 2,
  daily_limit: 10,
  cooldown_s: 0,
}

function readinessDocs(walled) {
  return {
    sources: [
      { id: 'sample', label: '离线样例（合成素材）', available: true, configured: true, status: 'ready' },
      {
        id: 'bsk',
        label: 'BSK 免费只读线',
        available: !walled,
        configured: true,
        status: walled ? 'risk_wall' : 'ready',
        limits: {
          max_searches_per_round: 3,
          max_details_per_round: 15,
          max_comments: 10,
          min_batch_interval_s: 45,
          max_daily_loads: 120,
          loads_today: 0,
          max_round_loads: 25,
          explicit_total_cap: false,
          max_total_loads: 120,
          loads_used: 0,
          loads_remaining: 120,
          batch_cooldown_remaining_s: 0,
        },
      },
      {
        id: 'tikhub',
        label: 'TikHub 付费只读线',
        available: true,
        configured: true,
        enabled: true,
        status: 'ready',
        cost_cents: 1,
        budget: { budget_cents: 42, budget_usd: '0.42', spent_usd: '0.00', available_usd: '0.42' },
        limits: {
          batch_max_requests: 200,
          small_trial: {
            max_queries: 1,
            max_notes: 2,
            max_pages: 1,
            include_comments: true,
            max_comments: 20,
            max_requests: 5,
            max_retries: 0,
            estimated_max_cost_cents: 5,
          },
        },
        trial: { active: false },
      },
    ],
    risk: walled ? WALLED_RISK : CLEARED_RISK,
    judge: { available: true, real_model_ready: false },
    sinks: [],
    real_integrations_ready: true,
  }
}

test('TasksView labels and blocks every source while risk.wall is active, then recovers on refresh', async () => {
  const fetchCalls = []
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    fetchCalls.push({ path, init })
    return Promise.resolve({
      ok: true,
      status: 200,
      json: () =>
        Promise.resolve({
          ok: true,
          run_id: 'run-ui-check',
          run: { task_id: 'task-ui-check', status: 'queued' },
          source: 'tikhub',
        }),
    })
  }, harness.react)
  const notices = []
  const packs = [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }]
  const walledProps = {
    data: { packs, runs: [], readiness: readinessDocs(true) },
    busy: false,
    act: (operation, message) =>
      Promise.resolve(operation()).then((doc) => {
        if (typeof message === 'function') message(doc)
        return doc
      }),
    loading: false,
    nonce: 0,
    setNotice: (notice) => notices.push(notice),
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  }
  harness.mount(client.TasksView, walledProps)
  let tree = harness.tree
  let select = findByTestId(tree, 'source-select')[0]
  const walledOptions = optionsOf(select)
  assert.equal(walledOptions.length, 3)
  for (const option of walledOptions) {
    assert.match(textOf(option), /风控熔断（需人工恢复）/, textOf(option))
    assert.doesNotMatch(textOf(option), /可用/)
    assert.equal(option.props.disabled, true)
  }
  assert.equal(select.props.disabled, true)
  const startButton = findByTestId(tree, 'start-run')[0]
  assert.equal(startButton.props.disabled, true)
  assert.match(textOf(startButton), /风控熔断（需人工恢复）/)
  fetchCalls.length = 0
  startButton.props.onClick()
  assert.equal(fetchCalls.length, 0)
  assert.match(notices[notices.length - 1].text, /风控熔断（需人工恢复）/)
  assert.match(notices[notices.length - 1].text, /人工解除熔断/)

  // Switch source selection while walled: no cross-source "available" leak.
  select.props.onChange({ target: { value: 'tikhub' } })
  tree = harness.rerender()
  select = findByTestId(tree, 'source-select')[0]
  assert.equal(select.props.value, 'tikhub')
  assert.ok(optionsOf(select).every((option) => textOf(option).includes('风控熔断（需人工恢复）')))
  assert.match(textOf(findByTestId(tree, 'source-hint')[0]), /风控熔断（需人工恢复）/)

  // Refresh clears the wall: the same selected TikHub option becomes usable
  // again from fresh readiness data, with no stale wall label.
  harness.props = {
    ...walledProps,
    data: { packs, runs: [], readiness: readinessDocs(false) },
  }
  tree = harness.rerender()
  select = findByTestId(tree, 'source-select')[0]
  assert.equal(select.props.value, 'tikhub')
  assert.equal(select.props.disabled, false)
  assert.match(textOf(optionsOf(select).find((option) => option.props.value === 'tikhub')), /TikHub 付费只读线（可用）/)
  const clearedStart = findByTestId(tree, 'start-run')[0]
  assert.equal(clearedStart.props.disabled, false)
  fetchCalls.length = 0
  clearedStart.props.onClick()
  await new Promise((resolve) => setImmediate(resolve))
  const runPost = fetchCalls.find((call) => call.path.endsWith('/runs'))
  assert.ok(runPost)
  assert.equal(runPost.init.method, 'POST')
  assert.equal(JSON.parse(runPost.init.body).source, 'tikhub')
})

test('InsightsView exposes risk-resume-btn, uniform wall labels and posts actor=human', async () => {
  const fetchCalls = []
  const harness = createHookHarness()
  const resumeNotice = '人工解除熔断清除熔断墙并重置环境失败计数/冷却；已用额度、当日计数、累计命中与加载计数保持不变。'
  const client = loadClient((path, init) => {
    fetchCalls.push({
      path,
      method: (init && init.method) || 'GET',
      body: init && typeof init.body === 'string' ? JSON.parse(init.body) : null,
    })
    return Promise.resolve({
      ok: true,
      status: 200,
      json: () =>
        Promise.resolve({
          ok: true,
          changed: true,
          risk: CLEARED_RISK,
          notice: resumeNotice,
        }),
    })
  }, harness.react)
  let captured = null
  const act = (operation, message) =>
    Promise.resolve(operation()).then((doc) => {
      captured = typeof message === 'function' ? message(doc) : message
      return doc
    })
  harness.mount(client.InsightsView, {
    data: {
      workspace: { paths: [], exports: [] },
      readiness: readinessDocs(true),
      status: { status: { funnel: {} } },
    },
    busy: false,
    act,
    nonce: 0,
    setNotice: () => {},
  })
  const tree = harness.tree
  assert.match(textOf(findByTestId(tree, 'risk-wall-banner')[0]), /风控熔断（需人工恢复）/)
  const tikhubStatus = findByTestId(tree, 'source-status-tikhub')[0]
  const tikhubHead = tikhubStatus.children[0]
  assert.match(textOf(tikhubHead), /风控熔断（需人工恢复）/)
  assert.doesNotMatch(textOf(tikhubHead), /可用/)
  const button = findByTestId(tree, 'risk-resume-btn')[0]
  assert.ok(button)
  assert.equal(textOf(button), '人工解除熔断')
  assert.equal(findByTestId(tree, 'risk-resume').length, 0)
  fetchCalls.length = 0
  button.props.onClick()
  await new Promise((resolve) => setImmediate(resolve))
  const post = fetchCalls.find((call) => call.path.endsWith('/risk/resume'))
  assert.deepEqual(post, {
    path: '/deepsale/api/v1/risk/resume',
    method: 'POST',
    body: { actor: 'human' },
  })
  assert.ok(captured)
  assert.equal(captured.riskChanged, true)
  assert.ok(captured.text.includes(resumeNotice))
  for (const term of ['已用额度', '当日计数', '累计命中', '加载计数']) {
    assert.ok(captured.text.includes(term), term)
  }
  assert.ok(sourceCode.includes("'data-testid': 'risk-resume-btn'"))
  assert.ok(builtCode.includes("'data-testid': 'risk-resume-btn'"))
})

function makePanelRouter(options) {
  const state = { walled: options.walled !== false, calls: [] }
  const identity = { instance_id: 'inst-ui', workspace: 'self-hosted/default', client: 'default' }
  const response = (status, document) =>
    Promise.resolve({
      ok: status >= 200 && status < 300,
      status,
      json: () => Promise.resolve(document),
    })
  const route = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    state.calls.push({ path, method, body })
    const clean = String(path).split('?')[0]
    const endpoint = clean.startsWith('/deepsale/api/v1') ? clean.slice('/deepsale/api/v1'.length) : clean
    if (endpoint === '/risk/resume' && method === 'POST') {
      if (options.failure === 'unauthorized_actor') {
        return response(403, { ok: false, error: 'unauthorized_actor' })
      }
      if (options.failure === 'risk_state_abnormal') {
        return response(409, { ok: false, error: 'risk_state_abnormal' })
      }
      state.walled = false
      return response(200, {
        ok: true,
        changed: true,
        risk: CLEARED_RISK,
        notice: '人工解除熔断清除熔断墙并重置环境失败计数/冷却；已用额度、当日计数、累计命中与加载计数保持不变。',
      })
    }
    if (endpoint === '/status') {
      return response(200, Object.assign({}, identity, { status: { funnel: { feedback: {} } } }))
    }
    if (endpoint === '/packs') {
      return response(200, Object.assign({}, identity, {
        packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
      }))
    }
    if (endpoint === '/runs') {
      return response(200, Object.assign({}, identity, { runs: [] }))
    }
    if (endpoint === '/rejudge/queue') {
      return response(200, Object.assign({}, identity, { queue: [], count: 0 }))
    }
    if (endpoint === '/deliveries') {
      return response(200, Object.assign({}, identity, {
        items: [],
        targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
      }))
    }
    if (endpoint === '/leads') {
      return response(200, Object.assign({}, identity, { leads: [] }))
    }
    if (endpoint === '/workspace') {
      return response(200, Object.assign({}, identity, {
        storage: { mode: 'self-hosted', workspace: identity.workspace, client: identity.client },
        paths: [],
        exports: [],
      }))
    }
    if (endpoint === '/readiness') {
      return response(200, Object.assign({}, identity, readinessDocs(state.walled)))
    }
    return response(200, { ok: false, error: 'unexpected_path', detail: endpoint })
  }
  return { state, fetch: route }
}

test('DeepSalePanel human resume refreshes readiness/sources/runs and shows backend notice', async () => {
  const router = makePanelRouter({ walled: true })
  const harness = createHookHarness()
  const client = loadClient(router.fetch, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle()
  const insightsTab = findByTestId(harness.tree, 'tab-insights')[0]
  insightsTab.props.onClick()
  await harness.settle()
  let button = findByTestId(harness.tree, 'risk-resume-btn')[0]
  assert.ok(button)
  assert.match(textOf(byTestId(harness.tree, 'source-status-tikhub')), /风控熔断（需人工恢复）/)
  router.state.calls.length = 0
  button.props.onClick()
  await harness.settle(12)
  const post = router.state.calls.find((call) => call.path.endsWith('/risk/resume'))
  assert.equal(post.method, 'POST')
  assert.deepEqual(post.body, { actor: 'human' })
  const postIndex = router.state.calls.indexOf(post)
  for (const endpoint of ['/readiness', '/runs']) {
    assert.ok(
      router.state.calls.slice(postIndex + 1).some((call) => call.path.split('?')[0].endsWith(endpoint)),
      'expected refreshed ' + endpoint,
    )
  }
  const notice = textOf(findByTestId(harness.tree, 'notice')[0])
  assert.match(notice, /人工解除熔断清除熔断墙并重置环境失败计数\/冷却/)
  assert.match(notice, /已用额度、当日计数、累计命中与加载计数保持不变/)
  assert.equal(findByTestId(harness.tree, 'risk-resume-btn').length, 0)
  assert.match(
    textOf(byTestId(harness.tree, 'source-status-tikhub').children[0]),
    /可用/,
  )
  const tasksTab = findByTestId(harness.tree, 'tab-tasks')[0]
  tasksTab.props.onClick()
  await harness.settle()
  const select = findByTestId(harness.tree, 'source-select')[0]
  assert.equal(select.props.disabled, false)
  assert.ok(optionsOf(select).some((option) => textOf(option).includes('TikHub 付费只读线（可用）')))
  assert.ok(sourceCode.includes('riskWallActive') && builtCode.includes('riskWallActive'))
})

function byTestId(tree, testid) {
  return findByTestId(tree, testid)[0]
}

test('DeepSalePanel clear failure notices for non-human and abnormal resume responses', async () => {
  for (const failure of ['unauthorized_actor', 'risk_state_abnormal']) {
    const router = makePanelRouter({ walled: true, failure })
    const harness = createHookHarness()
    const client = loadClient(router.fetch, harness.react)
    harness.mount(client.DeepSalePanel, {})
    await harness.settle()
    findByTestId(harness.tree, 'tab-insights')[0].props.onClick()
    await harness.settle()
    const button = byTestId(harness.tree, 'risk-resume-btn')
    assert.ok(button)
    router.state.calls.length = 0
    button.props.onClick()
    await harness.settle(12)
    const notice = textOf(byTestId(harness.tree, 'notice'))
    assert.match(notice, /^操作失败：/)
    assert.equal(notice.includes(failure), false)
    if (failure === 'unauthorized_actor') {
      assert.match(notice, /仅人工显式操作/)
    } else {
      assert.match(notice, /风险状态异常/)
    }
    // The wall remains visible after a refused/failed resume.
    assert.ok(byTestId(harness.tree, 'risk-resume-btn'))
    assert.match(textOf(byTestId(harness.tree, 'source-status-tikhub')), /风控熔断（需人工恢复）/)
  }
})

function noopFetch() {
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve({ ok: true }),
  })
}

function insightsProps(readiness, overrides) {
  return Object.assign(
    {
      data: {
        workspace: { paths: [], exports: [] },
        readiness,
        status: { status: { funnel: {} } },
      },
      busy: false,
      switchingClient: false,
      act: () => Promise.resolve(),
      nonce: 0,
      setNotice: () => {},
    },
    overrides || {},
  )
}

test('InsightsView hides risk-resume-btn for abnormal and non-resumable risk states', () => {
  const harness = createHookHarness()
  const client = loadClient(noopFetch, harness.react)
  const abnormalRisk = {
    wall: true,
    walled: true,
    tripped: true,
    wall_reason: 'state_abnormal',
    blocked_reason: 'state_abnormal',
    can_resume: false,
    can_start_round: false,
    abnormal: true,
    risk_hits: 0,
    rounds_today: 0,
    daily_limit: 10,
    cooldown_s: 0,
  }
  harness.mount(
    client.InsightsView,
    insightsProps(Object.assign({}, readinessDocs(true), { risk: abnormalRisk })),
  )
  let tree = harness.tree
  assert.equal(findByTestId(tree, 'risk-resume-btn').length, 0)
  assert.equal(findByTestId(tree, 'risk-wall-banner').length, 0)
  const abnormalText = textOf(tree)
  assert.ok(abnormalText.includes('风险状态异常：按不放行处理，不会自动清理。'))
  assert.ok(!abnormalText.includes('请确认后点击「人工解除熔断」'))

  const dailyLimitRisk = {
    wall: false,
    walled: false,
    tripped: false,
    wall_reason: null,
    blocked_reason: 'daily_limit',
    can_resume: false,
    can_start_round: false,
    abnormal: false,
    risk_hits: 0,
    rounds_today: 10,
    daily_limit: 10,
    cooldown_s: 0,
  }
  harness.props = insightsProps(Object.assign({}, readinessDocs(false), { risk: dailyLimitRisk }))
  tree = harness.rerender()
  assert.equal(findByTestId(tree, 'risk-resume-btn').length, 0)
  const dailyLimitText = textOf(tree)
  assert.ok(dailyLimitText.includes('已阻断：今日轮次限额已用尽'))
  assert.ok(dailyLimitText.includes('阻断原因：今日轮次限额已用尽'))
  assert.equal(dailyLimitText.includes('daily_limit'), false)
})

test('InsightsView disables risk-resume-btn and sends zero requests while switchingClient', async () => {
  const fetchCalls = []
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    fetchCalls.push({ path, init })
    return noopFetch()
  }, harness.react)
  const actCalls = []
  harness.mount(
    client.InsightsView,
    insightsProps(readinessDocs(true), {
      switchingClient: true,
      act: (operation, message) => {
        actCalls.push({ operation, message })
        return Promise.resolve(operation()).then((doc) => {
          if (typeof message === 'function') message(doc)
          return doc
        })
      },
    }),
  )
  const button = byTestId(harness.tree, 'risk-resume-btn')
  assert.ok(button)
  assert.equal(button.props.disabled, true)
  fetchCalls.length = 0
  button.props.onClick()
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(actCalls.length, 0)
  assert.equal(fetchCalls.length, 0)
})

test('synchronous double click on risk-resume-btn sends one POST before rerender', async () => {
  const router = makePanelRouter({ walled: true })
  const harness = createHookHarness()
  const client = loadClient(router.fetch, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle()
  findByTestId(harness.tree, 'tab-insights')[0].props.onClick()
  await harness.settle()
  const button = byTestId(harness.tree, 'risk-resume-btn')
  assert.ok(button)
  router.state.calls.length = 0
  button.props.onClick()
  button.props.onClick()
  await harness.settle(12)
  const posts = router.state.calls.filter(
    (call) => call.path.split('?')[0].endsWith('/risk/resume') && call.method === 'POST',
  )
  assert.equal(posts.length, 1)
  assert.deepEqual(posts[0].body, { actor: 'human' })

  // The InsightsView resumeRisk guard also blocks a synchronous duplicate before
  // its own act prop is invoked.
  const directFetchCalls = []
  const directHarness = createHookHarness()
  const directClient = loadClient((path, init) => {
    directFetchCalls.push({ path, init })
    return Promise.resolve({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ ok: true, changed: true, risk: CLEARED_RISK, notice: 'ok' }),
    })
  }, directHarness.react)
  let directActCalls = 0
  directHarness.mount(
    directClient.InsightsView,
    insightsProps(readinessDocs(true), {
      act: (operation, message) =>
        Promise.resolve(operation()).then((doc) => {
          directActCalls += 1
          if (typeof message === 'function') message(doc)
          return doc
        }),
    }),
  )
  const directButton = byTestId(directHarness.tree, 'risk-resume-btn')
  assert.ok(directButton)
  directFetchCalls.length = 0
  directButton.props.onClick()
  directButton.props.onClick()
  await new Promise((resolve) => setImmediate(resolve))
  await new Promise((resolve) => setImmediate(resolve))
  assert.equal(directActCalls, 1)
  assert.equal(
    directFetchCalls.filter((call) => call.path.split('?')[0].endsWith('/risk/resume')).length,
    1,
  )
})

function makeSwitchableRouter() {
  const state = {
    client: 'client_alpha',
    calls: [],
    pendingResume: [],
  }
  const identity = () => ({
    instance_id: 'inst-ui',
    workspace: 'self-hosted/default',
    client: state.client,
  })
  const response = (status, document) =>
    Promise.resolve({
      ok: status >= 200 && status < 300,
      status,
      json: () => Promise.resolve(document),
    })
  const route = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    state.calls.push({ path, method, body })
    const clean = String(path).split('?')[0]
    const endpoint = clean.startsWith('/deepsale/api/v1')
      ? clean.slice('/deepsale/api/v1'.length)
      : clean
    if (endpoint === '/risk/resume' && method === 'POST') {
      return new Promise((resolve) => {
        state.pendingResume.push({ resolve, client: state.client })
      })
    }
    if (endpoint === '/status') {
      return response(200, Object.assign({}, identity(), { status: { funnel: { feedback: {} } } }))
    }
    if (endpoint === '/packs') {
      return response(
        200,
        Object.assign({}, identity(), {
          packs: [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }],
        }),
      )
    }
    if (endpoint === '/runs') {
      return response(200, Object.assign({}, identity(), { runs: [] }))
    }
    if (endpoint === '/rejudge/queue') {
      return response(200, Object.assign({}, identity(), { queue: [], count: 0 }))
    }
    if (endpoint === '/deliveries') {
      return response(
        200,
        Object.assign({}, identity(), {
          items: [],
          targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
        }),
      )
    }
    if (endpoint === '/leads') {
      return response(200, Object.assign({}, identity(), { leads: [] }))
    }
    if (endpoint === '/workspace') {
      return response(
        200,
        Object.assign({}, identity(), {
          storage: {
            mode: 'self-hosted',
            workspace: identity().workspace,
            client: identity().client,
          },
          paths: [],
          exports: [],
        }),
      )
    }
    if (endpoint === '/readiness') {
      return response(200, Object.assign({}, identity(), readinessDocs(true)))
    }
    return response(200, { ok: false, error: 'unexpected_path', detail: endpoint })
  }
  return { state, fetch: route }
}

test('in-flight resume from client_alpha never writes client_beta notice on delayed success or failure', async () => {
  for (const outcome of ['success', 'risk_state_abnormal']) {
    const router = makeSwitchableRouter()
    const harness = createHookHarness()
    const client = loadClient(router.fetch, harness.react)
    harness.mount(client.DeepSalePanel, {})
    await harness.settle()
    findByTestId(harness.tree, 'tab-insights')[0].props.onClick()
    await harness.settle()
    assert.ok(textOf(harness.tree).includes('client_alpha'))
    const button = byTestId(harness.tree, 'risk-resume-btn')
    assert.ok(button)
    button.props.onClick()
    await harness.settle(1)
    assert.equal(router.state.pendingResume.length, 1)
    assert.equal(router.state.pendingResume[0].client, 'client_alpha')

    router.state.client = 'client_beta'
    findByTestId(harness.tree, 'tab-insights')[0].props.onClick()
    await harness.settle(12)
    assert.ok(textOf(harness.tree).includes('client_beta'))
    assert.equal(byTestId(harness.tree, 'notice'), undefined)

    const pending = router.state.pendingResume.shift()
    if (outcome === 'success') {
      pending.resolve({
        ok: true,
        status: 200,
        json: () =>
          Promise.resolve({
            ok: true,
            changed: true,
            risk: CLEARED_RISK,
            notice:
              '人工解除熔断清除熔断墙并重置环境失败计数/冷却；已用额度、当日计数、累计命中与加载计数保持不变。',
          }),
      })
    } else {
      pending.resolve({
        ok: false,
        status: 409,
        json: () => Promise.resolve({ ok: false, error: 'risk_state_abnormal' }),
      })
    }
    await harness.settle(12)
    assert.equal(byTestId(harness.tree, 'notice'), undefined)
    const betaText = textOf(harness.tree)
    assert.ok(!betaText.includes('人工解除熔断清除熔断墙并重置'))
    assert.ok(!betaText.includes('risk_state_abnormal'))
    assert.ok(!betaText.includes('操作失败：risk_state_abnormal'))
    const betaButton = byTestId(harness.tree, 'risk-resume-btn')
    assert.ok(betaButton)
    assert.equal(betaButton.props.disabled, false)
  }
})

test('configureTikhub does not report available status while risk wall is active', () => {
  const harness = createHookHarness()
  const client = loadClient(noopFetch, harness.react)
  const actCalls = []
  harness.mount(
    client.InsightsView,
    insightsProps(readinessDocs(true), {
      act: (operation, message) => {
        actCalls.push({ operation, message })
        return Promise.resolve()
      },
    }),
  )
  const openButton = byTestId(harness.tree, 'tikhub-open')
  assert.ok(openButton)
  assert.equal(openButton.props.disabled, false)
  openButton.props.onClick()
  assert.equal(actCalls.length, 1)
  const doc = {
    ok: true,
    source: 'tikhub',
    enabled: true,
    available: true,
    status: 'ready',
    budget: { budget_usd: '0.42' },
  }
  const message = actCalls[0].message(doc)
  assert.match(message, /当前状态 风控熔断（需人工恢复）/)
  assert.doesNotMatch(message, /当前状态 可用/)
})

test('BSK source hint renders dynamic limits instead of toy 40-minute copy', () => {
  const harness = createHookHarness()
  const client = loadClient(noopFetch, harness.react)
  const packs = [{ name: 'design', version: '1.0.0', display_name: '设计', source: 'builtin' }]
  harness.mount(client.TasksView, {
    data: { packs, runs: [], readiness: readinessDocs(false) },
    busy: false,
    act: (operation) => Promise.resolve(operation()),
    loading: false,
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  })
  findByTestId(harness.tree, 'source-select')[0].props.onChange({ target: { value: 'bsk' } })
  harness.rerender()
  const hint = textOf(findByTestId(harness.tree, 'source-hint')[0])
  assert.match(hint, /每轮至多 3 次搜索/)
  assert.match(hint, /15 篇详情/)
  assert.match(hint, /10 条首屏评论/)
  assert.match(hint, /批间间隔 45s/)
  assert.match(hint, /每日上限 120 次加载/)
  assert.doesNotMatch(hint, /40 分钟/)
  assert.doesNotMatch(sourceCode, /批间冷却中（≥40 分钟）/)
  assert.doesNotMatch(sourceCode, /每轮仅 1 次搜索/)
})
