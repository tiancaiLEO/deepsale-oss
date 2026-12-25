/**
 * Phase 2C-3 regressions: Node proxy 2C whitelist, platform display across all
 * four surfaces, push intelligence-card preview/regenerate/real-target confirm,
 * delivered multi-stage feedback sync, Feishu 3-step wizard, WeCom dual tiers,
 * workspace schedule panel, feedback-weighted query plan and cross-scope resets.
 *
 * Pure offline Node harness: no DOM, network or external package.
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

import * as ops from '../lib/ops.js'
import * as serviceModule from '../lib/index.js'

const root = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
const builtCode = readFileSync(join(root, 'plugin', 'lib', 'client.js'), 'utf8')
const sourceCode = readFileSync(join(root, 'plugin', 'src', 'client', 'index.js'), 'utf8')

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
                // deterministic stub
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
              // deterministic stub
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
    fetch:
      fetchImpl ||
      (() => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true }) })),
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

function responseOf(document, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(document),
  })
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

function endpointOf(path) {
  const clean = String(path || '').split('?')[0]
  const prefix = '/deepsale/api/v1'
  return clean.startsWith(prefix) ? clean.slice(prefix.length) : clean
}

function invokeProxy(handler, { url, method = 'GET', headers = {}, body = undefined } = {}) {
  return new Promise((done) => {
    let status = 200
    const responseHeaders = {}
    const chunks = []
    const res = {
      get statusCode() {
        return status
      },
      set statusCode(value) {
        status = value
      },
      setHeader(name, value) {
        responseHeaders[String(name).toLowerCase()] = value
      },
      end(data) {
        if (data !== undefined) chunks.push(Buffer.isBuffer(data) ? data : Buffer.from(String(data), 'utf8'))
        const text = Buffer.concat(chunks).toString('utf8')
        let json = null
        try {
          json = JSON.parse(text)
        } catch (error) {
          json = null
        }
        done({ status, headers: responseHeaders, json, text })
      },
    }
    const req = {
      url,
      method,
      headers: Object.fromEntries(Object.entries(headers).map(([name, value]) => [name.toLowerCase(), value])),
      on(event, listener) {
        if (event === 'data' && body !== undefined) queueMicrotask(() => listener(Buffer.from(String(body), 'utf8')))
        if (event === 'end') queueMicrotask(() => listener())
      },
    }
    Promise.resolve(handler(req, res)).catch((error) =>
      done({ status: 0, json: null, error: String((error && error.message) || error) }),
    )
  })
}

// ---------------------------------------------------------------------------
// 1. Node proxy: 2C routes, PATCH/DELETE whitelist and security boundaries
// ---------------------------------------------------------------------------

test('Node proxy ops.js permits every 2C whitelisted route and rejects other PATCH/DELETE/PUT routes', async () => {
  const allowed = [
    ['GET', '/api/v1/leads/DS-000001/copy'],
    ['GET', '/api/v1/settings/sinks'],
    ['GET', '/api/v1/sinks/feishu/chats'],
    ['GET', '/api/v1/schedules'],
    ['POST', '/api/v1/leads/DS-000001/copy'],
    ['POST', '/api/v1/settings/sinks'],
    ['POST', '/api/v1/sinks/feishu/ws'],
    ['POST', '/api/v1/sinks/test'],
    ['POST', '/api/v1/schedules'],
    ['POST', '/api/v1/schedules/sch-abc123'],
    ['POST', '/api/v1/schedules/sch-abc123/trigger'],
    ['PATCH', '/api/v1/schedules/sch-abc123'],
    ['DELETE', '/api/v1/schedules/sch-abc123'],
  ]
  for (const [method, path] of allowed) {
    const answer = await ops.call(path, { method, env: {} })
    assert.equal(answer.ok, false, method + ' ' + path)
    assert.notEqual(answer.code, 'route_not_allowed', method + ' ' + path + ' was blocked')
    assert.notEqual(answer.code, 'method_not_allowed', method + ' ' + path + ' method blocked')
    assert.equal(answer.code, 'workspace_unconfigured', method + ' ' + path)
  }
  for (const [method, path, code] of [
    ['GET', '/api/v1/shutdown', 'route_not_allowed'],
    ['POST', '/api/v1/shutdown', 'route_not_allowed'],
    ['PATCH', '/api/v1/status', 'route_not_allowed'],
    ['DELETE', '/api/v1/schedules', 'route_not_allowed'],
    ['PATCH', '/api/v1/schedules/bad%20id', 'route_not_allowed'],
    ['DELETE', '/api/v1/leads/DS-1', 'route_not_allowed'],
    ['POST', '/api/v1/schedules/sch-abc123/unknown', 'route_not_allowed'],
    ['PUT', '/api/v1/schedules/sch-abc123', 'method_not_allowed'],
    ['HEAD', '/api/v1/status', 'method_not_allowed'],
  ]) {
    const answer = await ops.call(path, { method, env: {} })
    assert.equal(answer.ok, false, method + ' ' + path)
    assert.equal(answer.code, code, method + ' ' + path)
  }
  assert.equal(typeof ops.leadCopy, 'function')
  assert.equal(typeof ops.saveSinks, 'function')
  assert.equal(typeof ops.feishuWs, 'function')
  assert.equal(typeof ops.testSink, 'function')
  assert.equal(typeof ops.updateSchedule, 'function')
  assert.equal(typeof ops.deleteSchedule, 'function')
  assert.equal(typeof ops.triggerSchedule, 'function')
})

test('Node proxy index.js forwards PATCH/DELETE only for schedule rules, validates PATCH JSON and keeps shutdown blocked', async () => {
  const calls = []
  const spyOps = {
    resolveConnection: () => ({
      ok: true,
      workspace: 'self-hosted/proxy-demo',
      client: 'default',
      mode: 'self-hosted',
      instanceId: 'inst-proxy-demo',
    }),
    call: (path, options) => {
      calls.push({ path, method: options && options.method, body: options && options.body })
      return Promise.resolve({ ok: true, status: 200, body: { ok: true, echo: path } })
    },
  }
  const proxy = serviceModule.createProxyHandler({ ops: spyOps, env: {} })

  const getSchedules = await invokeProxy(proxy, { url: '/deepsale/api/v1/schedules', method: 'GET' })
  assert.equal(getSchedules.status, 200)
  assert.deepEqual(calls[0], { path: '/api/v1/schedules', method: 'GET', body: undefined })

  const patch = await invokeProxy(proxy, {
    url: '/deepsale/api/v1/schedules/sch-abc123',
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ actor: 'human', enabled: false }),
  })
  assert.equal(patch.status, 200)
  assert.deepEqual(calls[1], {
    path: '/api/v1/schedules/sch-abc123',
    method: 'PATCH',
    body: { actor: 'human', enabled: false },
  })

  const deleteCall = await invokeProxy(proxy, {
    url: '/deepsale/api/v1/schedules/sch-abc123',
    method: 'DELETE',
  })
  assert.equal(deleteCall.status, 200)
  assert.deepEqual(calls[2], { path: '/api/v1/schedules/sch-abc123', method: 'DELETE', body: undefined })

  const beforeInvalid = calls.length
  const badBody = await invokeProxy(proxy, {
    url: '/deepsale/api/v1/schedules/sch-abc123',
    method: 'PATCH',
    headers: { 'content-type': 'application/json' },
    body: '[1,2]',
  })
  assert.equal(badBody.status, 400)
  assert.equal(badBody.json.error, 'body_must_be_an_object')
  assert.equal(calls.length, beforeInvalid)

  for (const [url, method, status, error] of [
    ['/deepsale/api/v1/shutdown', 'PATCH', 403, 'route_not_allowed'],
    ['/deepsale/api/v1/shutdown', 'DELETE', 403, 'route_not_allowed'],
    ['/deepsale/api/v1/status', 'PATCH', 403, 'route_not_allowed'],
    ['/deepsale/api/v1/schedules', 'DELETE', 403, 'route_not_allowed'],
    ['/deepsale/api/v1/leads/DS-1', 'DELETE', 403, 'route_not_allowed'],
    ['/deepsale/api/v1/schedules/sch-abc123', 'PUT', 405, 'method_not_allowed'],
  ]) {
    const refused = await invokeProxy(proxy, { url, method })
    assert.equal(refused.status, status, method + ' ' + url)
    assert.equal(refused.json.error, error, method + ' ' + url)
  }
  assert.equal(calls.length, beforeInvalid)
  assert.equal(sourceCode.includes("'打开小红书原文'"), false)
  const proxySource = readFileSync(join(root, 'plugin', 'src', 'node', 'index.js'), 'utf8')
  assert.ok(proxySource.includes('SCHEDULE_WRITE_PATH'))
  assert.ok(proxySource.includes("req.method === 'POST' || req.method === 'PATCH'"))
})

// ---------------------------------------------------------------------------
// 2. Platform name display across drawer / push / delivered / library
// ---------------------------------------------------------------------------

const PLATFORM_LEADS = [
  {
    lead_id: 301,
    lead_code: 'DS-BOSS-1',
    task_id: 'task-boss',
    content_revision: 'rev-boss',
    state: 'approved',
    platform: 'boss',
    platform_label: 'BOSS直聘',
    pack_name: 'design',
    pack_version: '1.0.0',
    title: '招聘远程视觉设计师',
    summary: '需要品牌视觉与电商设计支持',
    text: 'RAW-BOSS-BODY-NEVER-SHOW',
    source_url: 'https://example.invalid/boss/job/1?token=DEMO',
    delivery_count: 0,
  },
  {
    lead_id: 302,
    lead_code: 'DS-FORUM-1',
    task_id: 'task-forum',
    content_revision: 'rev-forum',
    state: 'approved',
    platform: 'custom_forum',
    platform_label: 'custom_forum',
    pack_name: 'travel',
    pack_version: '1.0.0',
    title: '论坛发帖找合作',
    summary: '寻找长期设计合作伙伴',
    text: 'RAW-FORUM-BODY-NEVER-SHOW',
    source_url: '',
    delivery_count: 0,
  },
]

test('来源平台 is displayed dynamically in drawer, push card, delivered records and leads library with zero hardcoded platform', async () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  // Helper mapping + safe fallbacks.
  assert.equal(client.platformDisplayLabel('boss'), 'BOSS直聘')
  assert.equal(client.platformDisplayLabel('boss_zhipin'), 'BOSS直聘')
  assert.equal(client.platformDisplayLabel('zhihu'), '知乎')
  assert.equal(client.platformDisplayLabel('custom_forum'), 'custom_forum')
  assert.equal(client.platformDisplayLabel('custom_forum', '内部论坛'), '内部论坛')
  assert.equal(client.platformDisplayLabel(''), '未知平台')
  assert.equal(sourceCode.includes('打开小红书原文'), false)

  // 1) Review drawer: platform row + dynamic link wording, non-comment platform.
  const bossLead = PLATFORM_LEADS[0]
  harness.mount(client.LeadDrawer, {
    lead: bossLead,
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    busy: false,
    onClose: () => {},
    onReview: () => {},
  })
  let drawerText = textOf(harness.tree)
  assert.equal(textOf(byTestId(harness.tree, 'lead-drawer-platform-DS-BOSS-1')), '平台：BOSS直聘')
  assert.ok(drawerText.includes('打开BOSS直聘原文'))
  assert.equal(drawerText.includes('小红书'), false)
  const anchors = findByType(harness.tree, 'a')
  assert.equal(anchors.length, 1)
  assert.equal(anchors[0].props.rel, 'noopener noreferrer')
  assert.ok(anchors[0].props.href.includes('token=DEMO'))
  assert.equal(textOf(anchors[0]).includes('token=DEMO'), false)

  // Unknown platform without URL gets the safe disabled wording.
  const forumLead = PLATFORM_LEADS[1]
  harness.props = {
    lead: forumLead,
    packs: [{ name: 'travel', version: '1.0.0', display_name: '旅游' }],
    busy: false,
    onClose: () => {},
    onReview: () => {},
  }
  harness.rerender()
  drawerText = textOf(harness.tree)
  assert.equal(textOf(byTestId(harness.tree, 'lead-drawer-platform-DS-FORUM-1')), '平台：custom_forum')
  assert.ok(drawerText.includes('原文链接不可用'))
  assert.equal(drawerText.includes('小红书'), false)
  assert.equal(findByType(harness.tree, 'a').length, 0)

  // 2) LeadsView table: explicit platform column, platform search, no raw body.
  const calls = []
  const leadsHarness = createHookHarness()
  const leadsClient = loadClient((path, init) => {
    calls.push({ path: String(path), method: (init && init.method) || 'GET' })
    if (endpointOf(path) === '/status') {
      return responseOf({
        ok: true,
        status: { funnel: { total_leads: 2, pending_review: 0, rejected_human: 0, rejected_auto: 0, feedback: {} } },
      })
    }
    if (endpointOf(path) === '/leads') {
      return responseOf({ ok: true, leads: PLATFORM_LEADS, library: null })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpointOf(path) })
  }, leadsHarness.react)
  leadsHarness.mount(leadsClient.LeadsView, {
    data: { packs: [], runs: [], leads: PLATFORM_LEADS },
    busy: false,
    act: () => Promise.resolve(),
    loading: false,
    nonce: 0,
    setNotice: () => {},
    scopeKey: 'agency/client_alpha::client_alpha',
    onOpenLead: () => {},
  })
  await leadsHarness.settle(8)
  assert.deepEqual(findByType(leadsHarness.tree, 'th').map((node) => textOf(node)), [
    '编号',
    '包',
    '平台',
    '标题',
    '摘要',
    '状态',
    '入库时间',
  ])
  assert.equal(textOf(byTestId(leadsHarness.tree, 'lead-platform-DS-BOSS-1')), 'BOSS直聘')
  assert.equal(textOf(byTestId(leadsHarness.tree, 'lead-platform-DS-FORUM-1')), 'custom_forum')
  const leadsText = textOf(leadsHarness.tree)
  assert.equal(leadsText.includes('小红书'), false)
  assert.equal(leadsText.includes('RAW-BOSS-BODY-NEVER-SHOW'), false)
  const searchInput = byTestId(leadsHarness.tree, 'leads-search-input')
  searchInput.props.onChange({ target: { value: 'BOSS直聘' } })
  leadsHarness.rerender()
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-BOSS-1').length, 1)
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-FORUM-1').length, 0)
  byTestId(leadsHarness.tree, 'leads-search-input').props.onChange({ target: { value: 'custom_forum' } })
  leadsHarness.rerender()
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-FORUM-1').length, 1)
  assert.equal(findByTestId(leadsHarness.tree, 'lead-row-DS-BOSS-1').length, 0)

  // Static 2C-0 review closeout: scope switch clears allStatus and filterError.
  const scopeEffectStart = sourceCode.indexOf('// 作用域切换：清空本地搜索、包/复选筛选与导出列表')
  assert.ok(scopeEffectStart > 0)
  const scopeEffectBlock = sourceCode.slice(scopeEffectStart, scopeEffectStart + 1200)
  assert.ok(scopeEffectBlock.includes('setAllStatus(null)'))
  assert.ok(scopeEffectBlock.includes('setFilterError(null)'))
})

// ---------------------------------------------------------------------------
// 3. Push card: intelligence preview, regenerate, target selection, real push gates
// ---------------------------------------------------------------------------

const BOSS_COPY = {
  platform: 'boss',
  platform_label: 'BOSS直聘',
  first_touch_label: '首触达话术',
  supports_comment: false,
  comment_label: null,
  source_link_label: '打开BOSS直聘原文',
  source_url: 'https://example.invalid/boss/job/1?token=DEMO',
  lead_code: 'DS-PUSH-BOSS',
  title: '招聘远程视觉设计师',
  value_headline: '【高意向】· 品牌视觉 · 今日 · 远程',
  post_summary: '招聘方正在找可远程合作的设计团队，预算与周期待确认。',
  who: '品牌方用人负责人，决策人直接发帖',
  what: '需要品牌视觉与电商设计支持，档期待确认',
  approach: '先附同类项目节奏并问清首期交付范围',
  first_touch: '看到你们在招远程视觉设计，我们做过同类品牌视觉项目，想先了解首期最想解决哪块？',
  comment: '',
  generation_mode: 'fallback',
  fallback_reason: '未配置可用的模型网关，已使用本地模板生成',
  material_hash: 'hash-first-0001',
}

function pushItem(overrides) {
  return Object.assign(
    {
      lead_code: 'DS-PUSH-BOSS',
      lead_id: 401,
      task_id: 'task-push',
      batch_id: 'batch-push',
      content_revision: 'rev-push',
      status: 'awaiting_authorize',
      platform: 'boss',
      platform_label: 'BOSS直聘',
      title: '招聘远程视觉设计师',
      summary: '需要品牌视觉与电商设计支持',
      text: 'RAW-PUSH-SECRET-BODY-MUST-STAY-FOLDED',
      quote: 'RAW-PUSH-SECRET-BODY-MUST-STAY-FOLDED',
      source_url: 'https://example.invalid/boss/job/1?token=DEMO',
      target: '',
      can_authorize: true,
      can_cancel: true,
      can_execute: false,
      simulated: true,
      real_outbound: false,
    },
    overrides || {},
  )
}

const REAL_TARGETS = [
  { id: 'simulated_local', label: '本地模拟出口（无真实外发）' },
  { id: 'feishu_im', label: '飞书执行反馈卡（长连接 Card 2.0）' },
  { id: 'wecom_webhook', label: '企业微信群机器人 Webhook' },
  { id: 'wecom_app', label: '企业微信自建应用模板卡片' },
]

const SINKS_CONFIGURED = {
  ok: true,
  feishu: {
    enabled: true,
    chat_id: 'chat-demo',
    chat_type: 'p2p',
    bound_open_id: 'operator-demo',
    allowed_operators: ['operator-demo'],
  },
  wecom: { enabled: true, mode: 'webhook', corp_id: '', agent_id: '', touser: '@all' },
  credentials: {
    feishu: { app_id_configured: true, app_secret_configured: true, configured: true, app_id_masked: 'app***', app_secret_masked: 'sec***' },
    wecom: { webhook_configured: true, secret_configured: false, configured: true, webhook_masked: 'hook***', secret_masked: '' },
  },
  config: {
    feishu: { enabled: true, chat_id: 'chat-demo', chat_type: 'p2p', bound_open_id: 'operator-demo', allowed_operators: ['operator-demo'] },
    wecom: { enabled: true, mode: 'webhook', corp_id: '', agent_id: '', touser: '@all' },
  },
}

test('PushCard loads full intelligence preview, hides comment for non-comment platform, regenerates copy and runs real verify-gated push', async () => {
  const calls = []
  let mode = 'fallback'
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body })
    const endpoint = endpointOf(path)
    if (endpoint === '/leads/DS-PUSH-BOSS/copy' && method === 'GET') {
      return responseOf({ ok: true, copy: Object.assign({}, BOSS_COPY, { material_hash: 'hash-first-0001' }) })
    }
    if (endpoint === '/leads/DS-PUSH-BOSS/copy' && method === 'POST') {
      mode = 'llm'
      return responseOf({
        ok: true,
        copy: Object.assign({}, BOSS_COPY, {
          first_touch: '看到你们在招远程视觉设计，我们做过三个同类项目，你最想先推进哪部分？',
          generation_mode: 'llm',
          fallback_reason: '',
          material_hash: 'hash-regen-0002',
        }),
      })
    }
    if (endpoint === '/settings/sinks') return responseOf(SINKS_CONFIGURED)
    if (endpoint === '/deliveries/authorize' && method === 'POST') {
      if (!body || body.confirm_unverified !== true) {
        return responseOf({ ok: false, error: 'verification_required', detail: 'needs confirm' }, 409)
      }
      return responseOf({
        ok: true,
        status: 'delivered',
        real_outbound: true,
        simulated: false,
        delivery_ref: 'delivery-9',
        notice: '真实出口：已按工作区配置向外部通道发送；请以平台回执为准。',
      })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }, harness.react)
  const notices = []
  const act = (operation, message) =>
    Promise.resolve()
      .then(operation)
      .then((doc) => {
        if (typeof message === 'function') notices.push(message(doc))
        return doc
      })
  const item = pushItem()
  harness.mount(client.PushCard, {
    item,
    targets: REAL_TARGETS,
    previewOpen: true,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act,
  })
  await harness.settle(8)
  const preview = byTestId(harness.tree, 'push-copy-preview-DS-PUSH-BOSS')
  assert.ok(preview)
  const previewText = textOf(preview)
  assert.ok(previewText.includes('【高意向】· 品牌视觉 · 今日 · 远程'))
  assert.ok(previewText.includes('招聘方正在找可远程合作的设计团队'))
  assert.ok(previewText.includes('平台：BOSS直聘'))
  assert.ok(previewText.includes('服务'))
  assert.ok(previewText.includes('谁'))
  assert.ok(previewText.includes('要什么'))
  assert.ok(previewText.includes('建议打法'))
  assert.ok(previewText.includes('首触达话术'))
  assert.equal(previewText.includes('评论'), false)
  assert.ok(previewText.includes('打开BOSS直聘原文'))
  assert.ok(textOf(byTestId(harness.tree, 'push-copy-fallback-note-DS-PUSH-BOSS')).includes('本地模板兜底'))
  assert.equal(textOutsideDetails(harness.tree).includes('RAW-PUSH-SECRET-BODY-MUST-STAY-FOLDED'), false)
  assert.equal(textOf(byTestId(harness.tree, 'push-card-platform-DS-PUSH-BOSS')), '来源平台：BOSS直聘')

  // Regenerate refreshes copy + material hash and invalidates any pending confirm.
  byTestId(harness.tree, 'push-regenerate-DS-PUSH-BOSS').props.onClick()
  await harness.settle(8)
  const regenCall = calls.find((call) => endpointOf(call.path) === '/leads/DS-PUSH-BOSS/copy' && call.method === 'POST')
  assert.ok(regenCall)
  assert.deepEqual(regenCall.body, { actor: 'human', regenerate: true, task_id: 'task-push' })
  assert.ok(textOf(byTestId(harness.tree, 'push-copy-preview-DS-PUSH-BOSS')).includes('你最想先推进哪部分？'))
  assert.equal(findByTestId(harness.tree, 'push-copy-fallback-note-DS-PUSH-BOSS').length, 0)
  assert.ok(textOf(byTestId(harness.tree, 'push-copy-notice-DS-PUSH-BOSS')).includes('已重新生成话术'))

  // Dynamic target selector; ready real target selected explicitly.
  const select = byTestId(harness.tree, 'target-select-DS-PUSH-BOSS')
  assert.deepEqual(optionsOf(select).map((option) => option.props.value), [
    'simulated_local',
    'feishu_im',
    'wecom_webhook',
    'wecom_app',
  ])
  assert.equal(select.props.value, 'simulated_local')
  select.props.onChange({ target: { value: 'feishu_im' } })
  harness.rerender()
  assert.ok(textOf(byTestId(harness.tree, 'push-target-hint-DS-PUSH-BOSS')).includes('飞书通道已配置并绑定'))
  assert.ok(textOf(byTestId(harness.tree, 'push-target-hint-DS-PUSH-BOSS')).includes('真实通道'))

  // First confirmation: body includes human confirm/hash/revision, backend asks for unverified confirm.
  byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.onClick()
  harness.rerender()
  assert.ok(textOf(byTestId(harness.tree, 'push-confirm-summary-DS-PUSH-BOSS')).includes('实际目标：飞书执行反馈卡（长连接 Card 2.0）'))
  assert.ok(textOf(byTestId(harness.tree, 'push-confirm-summary-DS-PUSH-BOSS')).includes('内容版本：rev-push'))
  assert.ok(textOf(byTestId(harness.tree, 'push-confirm-summary-DS-PUSH-BOSS')).includes('情报卡校验：hash-regen-0'))
  byTestId(harness.tree, 'push-confirm-final-DS-PUSH-BOSS').props.onClick()
  await harness.settle(8)
  let authorizeCalls = calls.filter((call) => endpointOf(call.path) === '/deliveries/authorize')
  assert.equal(authorizeCalls.length, 1)
  assert.deepEqual(authorizeCalls[0].body, {
    actor: 'human',
    confirm: true,
    lead_code: 'DS-PUSH-BOSS',
    target: 'feishu_im',
    scope: 'im_card',
    content_revision: 'rev-push',
    card_material_hash: 'hash-regen-0002',
  })
  assert.ok(byTestId(harness.tree, 'push-verify-unverified-DS-PUSH-BOSS'))
  assert.ok(textOf(byTestId(harness.tree, 'push-verify-reason-DS-PUSH-BOSS')).includes('不会自动绕过验活'))
  assert.equal(textOf(harness.tree).includes('verification_required'), false)
  assert.equal(notices.length, 0)

  // Cancel leaves nothing sent; reopening + explicit unverified confirm sends once.
  byTestId(harness.tree, 'push-verify-cancel-DS-PUSH-BOSS').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'push-verify-unverified-DS-PUSH-BOSS').length, 0)
  byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-final-DS-PUSH-BOSS').props.onClick()
  await harness.settle(8)
  byTestId(harness.tree, 'push-verify-confirm-DS-PUSH-BOSS').props.onClick()
  await harness.settle(10)
  authorizeCalls = calls.filter((call) => endpointOf(call.path) === '/deliveries/authorize')
  assert.equal(authorizeCalls.length, 3)
  assert.equal(authorizeCalls[2].body.confirm_unverified, true)
  assert.equal(authorizeCalls[2].body.card_material_hash, 'hash-regen-0002')
  assert.ok(
    notices.some((text) =>
      String(text).includes(
        '已通过飞书通道发送执行反馈卡（本次经人工确认跳过验活），请以平台回执为准',
      ),
    ),
  )
  assert.equal(notices.some((text) => String(text).includes('执行反馈卡发送执行反馈卡')), false)
  assert.equal(findByTestId(harness.tree, 'push-verify-unverified-DS-PUSH-BOSS').length, 0)
})

test('PushCard blocks source_unavailable and explains unconfigured Feishu target with a settings hint', async () => {
  const calls = []
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body })
    const endpoint = endpointOf(path)
    if (endpoint === '/leads/DS-PUSH-BOSS/copy' && method === 'GET') {
      return responseOf({
        ok: true,
        copy: Object.assign({}, BOSS_COPY, {
          source_url: '',
          source_link_text: '原文链接不可用',
          material_hash: 'hash-source-0001',
        }),
      })
    }
    if (endpoint === '/settings/sinks') {
      return responseOf({
        ok: true,
        feishu: { enabled: false, chat_id: '', chat_type: '' },
        wecom: { enabled: false, mode: 'webhook' },
        credentials: {
          feishu: { app_id_configured: false, app_secret_configured: false, configured: false },
          wecom: { webhook_configured: false, secret_configured: false, configured: false },
        },
      })
    }
    if (endpoint === '/deliveries/authorize' && method === 'POST') {
      return responseOf({ ok: false, error: 'source_unavailable', detail: 'note_deleted' }, 409)
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }, harness.react)
  harness.mount(client.PushCard, {
    item: pushItem({ source_url: '' }),
    targets: REAL_TARGETS,
    previewOpen: true,
    busy: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => (typeof message === 'function' ? message(doc) : doc)),
  })
  await harness.settle(8)
  assert.ok(textOf(byTestId(harness.tree, 'push-copy-source-DS-PUSH-BOSS')).includes('原文链接不可用'))
  const select = byTestId(harness.tree, 'target-select-DS-PUSH-BOSS')
  select.props.onChange({ target: { value: 'feishu_im' } })
  harness.rerender()
  const hint = textOf(byTestId(harness.tree, 'push-target-hint-DS-PUSH-BOSS'))
  assert.ok(hint.includes('设置 → 推送通道设置'))
  assert.ok(hint.includes('3 步向导'))
  assert.equal(byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.disabled, true)

  // Configured channel but stale source must be blocked in Chinese with zero verify prompt.
  byTestId(harness.tree, 'target-select-DS-PUSH-BOSS').props.onChange({ target: { value: 'simulated_local' } })
  harness.rerender()
  assert.equal(byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.disabled, false)
  // Switch directly to a configured real target through a fresh item to exercise source_unavailable.
  const sourceHarness = createHookHarness()
  const sourceClient = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    if (endpointOf(path) === '/leads/DS-PUSH-BOSS/copy' && method === 'GET') {
      return responseOf({ ok: true, copy: Object.assign({}, BOSS_COPY, { material_hash: 'hash-source-0001' }) })
    }
    if (endpointOf(path) === '/settings/sinks') return responseOf(SINKS_CONFIGURED)
    if (endpointOf(path) === '/deliveries/authorize' && method === 'POST') {
      return responseOf({ ok: false, error: 'source_unavailable', detail: 'note_deleted' }, 409)
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpointOf(path) })
  }, sourceHarness.react)
  sourceHarness.mount(sourceClient.PushCard, {
    item: pushItem(),
    targets: REAL_TARGETS,
    previewOpen: true,
    busy: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => (typeof message === 'function' ? message(doc) : doc)),
  })
  await sourceHarness.settle(8)
  byTestId(sourceHarness.tree, 'target-select-DS-PUSH-BOSS').props.onChange({ target: { value: 'feishu_im' } })
  sourceHarness.rerender()
  byTestId(sourceHarness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.onClick()
  sourceHarness.rerender()
  byTestId(sourceHarness.tree, 'push-confirm-final-DS-PUSH-BOSS').props.onClick()
  await sourceHarness.settle(8)
  const blocked = textOf(byTestId(sourceHarness.tree, 'push-action-error-DS-PUSH-BOSS'))
  assert.ok(blocked.includes('原帖已删除或失效'))
  assert.ok(blocked.includes('不会发卡'))
  assert.equal(blocked.includes('note_deleted'), false)
  assert.equal(findByTestId(sourceHarness.tree, 'push-verify-unverified-DS-PUSH-BOSS').length, 0)
  assert.equal(calls.filter((call) => endpointOf(call.path) === '/deliveries/authorize').length, 0)
})

// ---------------------------------------------------------------------------
// 4. Delivered records real list + multi-stage A→D + degraded card sync
// ---------------------------------------------------------------------------

function deliveredRouter() {
  const state = {
    workspace: 'agency/client_alpha',
    client: 'client_alpha',
    calls: [],
    feedback: null,
    funnel: {
      total_leads: 3,
      pending_review: 0,
      pending_push: 0,
      approved: 1,
      delivered_cards: 1,
      feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 1 },
    },
  }
  const identity = () => ({ workspace: state.workspace, client: state.client })
  const item = {
    lead_code: 'DS-DELIVER-BOSS',
    lead_id: 501,
    task_id: 'task-deliver',
    batch_id: 'batch-deliver',
    status: 'delivered',
    delivery_ref: 'delivery-1',
    target: 'feishu_im',
    target_label: '飞书执行反馈卡（长连接 Card 2.0）',
    platform: 'boss',
    platform_label: 'BOSS直聘',
    title: '招聘远程视觉设计师',
    summary: '需要品牌视觉与电商设计支持',
    text: 'RAW-DELIVERED-BODY-MUST-NOT-LEAK',
    quote: 'RAW-DELIVERED-BODY-MUST-NOT-LEAK',
    content_revision: 'rev-deliver',
    delivered_at: '2026-12-20T10:00:00+08:00',
    feedback: null,
  }
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    state.calls.push({ path: String(path), method, body })
    const endpoint = endpointOf(path)
    if (endpoint === '/status') {
      return responseOf(Object.assign({}, identity(), { status: { funnel: state.funnel } }))
    }
    if (endpoint === '/packs') {
      return responseOf(Object.assign({}, identity(), { packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }] }))
    }
    if (endpoint === '/runs') return responseOf(Object.assign({}, identity(), { runs: [] }))
    if (endpoint === '/rejudge/queue') return responseOf(Object.assign({}, identity(), { queue: [], count: 0 }))
    if (endpoint === '/deliveries' && method === 'GET') {
      return responseOf(
        Object.assign({}, identity(), {
          items: [Object.assign({}, item, { feedback: state.feedback })],
          deliveries: [Object.assign({}, item, { feedback: state.feedback })],
          delivery_records: [
            {
              delivery_id: 1,
              delivery_ref: 'delivery-1',
              lead_code: 'DS-DELIVER-BOSS',
              lead_id: 501,
              task_id: 'task-deliver',
              target: 'feishu_im',
              channel: 'im_card',
              delivered_at: '2026-12-20T10:00:00+08:00',
              content_revision: 'rev-deliver',
              batch_id: 'batch-deliver',
              feedback: state.feedback,
            },
          ],
          targets: [{ id: 'simulated_local', label: '本地模拟出口（无真实外发）' }],
          real_targets: REAL_TARGETS.slice(1),
        }),
      )
    }
    if (endpoint === '/leads') return responseOf(Object.assign({}, identity(), { leads: [] }))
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
          judge: { available: true, real_model_ready: false },
          sinks: [],
          real_integrations_ready: false,
        }),
      )
    }
    if (endpoint === '/settings/sinks' && method === 'GET') {
      return responseOf(
        Object.assign({}, identity(), {
          ok: true,
          feishu: { enabled: true, chat_id: 'chat-demo', chat_type: 'p2p' },
          wecom: { enabled: false, mode: 'webhook' },
          credentials: SINKS_CONFIGURED.credentials,
        }),
      )
    }
    if (endpoint === '/deliveries/delivery-1/feedback' && method === 'POST') {
      const reply = String(body && body.reply || '').toUpperCase()
      const stateMap = { A: 'contacted', B: 'not_contacted', C: 'not_interested', D: 'deal' }
      state.feedback = {
        reply,
        state: stateMap[reply] || 'contacted',
        recorded_at: '2026-12-21T09:00:00+08:00',
        updated_at: '2026-12-21T09:00:00+08:00',
        operator_id: body && body.operator_id,
        source: body && body.source,
      }
      state.funnel.feedback = { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 }
      state.funnel.feedback[reply] = 1
      return responseOf(
        Object.assign({}, identity(), {
          ok: true,
          feedback: { recorded: true, reply, state: stateMap[reply], operator_id: body && body.operator_id },
          funnel: state.funnel,
          card_sync: { synced: false, degraded: true, reason: 'feishu_card_update_expired_14d' },
          notice: '回执已登记到本工作区（A 已联系不计为成交，仅 D 计为成交）。',
        }),
      )
    }
    return responseOf(Object.assign({}, identity(), { ok: false, error: 'unexpected_path', detail: endpoint }))
  }
  return { state, fetchImpl }
}

test('ReviewView delivered records list shows platform/channel/operator/time and syncs multi-stage A→D with degraded card notice', async () => {
  const router = deliveredRouter()
  const harness = createHookHarness()
  const client = loadClient(router.fetchImpl, harness.react)
  harness.mount(client.DeepSalePanel, {})
  await harness.settle(12)
  byTestId(harness.tree, 'tab-review').props.onClick()
  await harness.settle(4)
  byTestId(harness.tree, 'review-tab-push').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'pipeline-sent').props.onClick()
  await harness.settle(10)
  await harness.settle(10)

  const panel = byTestId(harness.tree, 'delivered-records-panel')
  assert.ok(panel)
  assert.equal(findByTestId(harness.tree, 'push-list').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-empty-sent').length, 0)
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-sent')), '已推送1')
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-sent')).includes('1'))
  assert.equal(findByTestId(harness.tree, 'delivered-record-delivery-1').length, 1)
  const record = byTestId(harness.tree, 'delivered-record-delivery-1')
  assert.ok(record)
  const recordText = textOf(record)
  assert.ok(recordText.includes('DS-DELIVER-BOSS'))
  assert.ok(recordText.includes('来源平台：BOSS直聘'))
  assert.ok(recordText.includes('通道：飞书单聊'))
  assert.ok(recordText.includes('推送时间：2026-12-20 10:00:00+08:00'))
  assert.ok(recordText.includes('待反馈'))
  assert.equal(recordText.includes('RAW-DELIVERED-BODY-MUST-NOT-LEAK'), false)
  assert.equal(textOf(harness.tree).includes('小红书'), false)
  for (const letter of ['A', 'B', 'C', 'D']) {
    assert.ok(byTestId(harness.tree, 'delivered-feedback-' + letter + '-delivery-1'), letter)
  }

  byTestId(harness.tree, 'delivered-feedback-A-delivery-1').props.onClick()
  await harness.settle(14)
  let feedbackPosts = router.state.calls.filter(
    (call) => endpointOf(call.path) === '/deliveries/delivery-1/feedback' && call.method === 'POST',
  )
  assert.equal(feedbackPosts.length, 1)
  assert.deepEqual(feedbackPosts[0].body, {
    actor: 'human',
    reply: 'A',
    source: 'sidebar',
    operator_id: '本机侧栏操作人',
  })
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-1')), 'A 已联系')
  assert.ok(textOf(byTestId(harness.tree, 'delivered-operator-delivery-1')).includes('本机侧栏操作人'))
  assert.ok(textOf(byTestId(harness.tree, 'delivered-updated-delivery-1')).includes('2026-12-21 09:00:00+08:00'))
  const noticeA = textOf(byTestId(harness.tree, 'notice'))
  assert.ok(noticeA.includes('A 已联系'))
  assert.ok(noticeA.includes('本地状态已更新；飞书卡片超过主动更新时效已自动降级留痕'))
  assert.equal(noticeA.includes('feishu_card_update_expired_14d'), false)
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-contacted')).includes('1'))

  byTestId(harness.tree, 'delivered-feedback-D-delivery-1').props.onClick()
  await harness.settle(14)
  feedbackPosts = router.state.calls.filter(
    (call) => endpointOf(call.path) === '/deliveries/delivery-1/feedback' && call.method === 'POST',
  )
  assert.equal(feedbackPosts.length, 2)
  assert.equal(feedbackPosts[1].body.reply, 'D')
  assert.equal(textOf(byTestId(harness.tree, 'delivered-feedback-state-delivery-1')), 'D 已成单')
  assert.ok(textOf(byTestId(harness.tree, 'notice')).includes('D 已成单'))
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-archive')).includes('1'))
  // Even with feedback D the 已推送 count stays 1 and the single panel stays mounted (no duplicate list).
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-sent')), '已推送1')
  assert.ok(textOf(byTestId(harness.tree, 'pipeline-sent')).includes('1'))
  assert.equal(findByTestId(harness.tree, 'delivered-record-delivery-1').length, 1)
  assert.equal(findByTestId(harness.tree, 'push-list').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-empty-sent').length, 0)
})

// ---------------------------------------------------------------------------
// 5. Settings: Feishu 3-step wizard + WeCom dual tiers + scope draft reset
// ---------------------------------------------------------------------------

function insightsData(scope) {
  const client = scope === 'beta' ? 'client_beta' : 'client_alpha'
  const workspace = 'agency/' + client
  return {
    workspace: {
      storage: { mode: 'agency', workspace, client, db_size_bytes: 4096 },
      paths: [],
      exports: [],
    },
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    readiness: { sources: [], risk: {}, judge: { available: true, real_model_ready: false }, sinks: [] },
    status: { status: { funnel: { total_leads: 0 } } },
  }
}

test('Settings push-channel wizard saves Feishu credentials without echo, controls WS/binding/chats/whitelist/test card and WeCom dual tiers', async () => {
  const calls = []
  const state = {
    feishu: {
      enabled: false,
      chat_id: '',
      chat_type: '',
      chat_name: '',
      bound_open_id: '',
      allowed_operators: [],
      auto_bind_p2p: true,
    },
    wecom: { enabled: false, mode: 'webhook', corp_id: '', agent_id: '', touser: '@all' },
    feishuConfigured: false,
    wecomWebhookConfigured: false,
    wecomSecretConfigured: false,
    p2pBound: false,
    testFail: false,
    testDetail: 'feishu_code_999',
  }
  const doc = () => ({
    ok: true,
    feishu: Object.assign({}, state.feishu),
    wecom: Object.assign({}, state.wecom),
    config: { feishu: Object.assign({}, state.feishu), wecom: Object.assign({}, state.wecom) },
    credentials: {
      feishu: {
        app_id_configured: state.feishuConfigured,
        app_secret_configured: state.feishuConfigured,
        configured: state.feishuConfigured,
        app_id_masked: state.feishuConfigured ? 'app***' : '',
        app_secret_masked: state.feishuConfigured ? 'sec***' : '',
      },
      wecom: {
        webhook_configured: state.wecomWebhookConfigured,
        secret_configured: state.wecomSecretConfigured,
        configured: state.wecomWebhookConfigured || state.wecomSecretConfigured,
        webhook_masked: state.wecomWebhookConfigured ? 'hook***' : '',
        secret_masked: state.wecomSecretConfigured ? 'wsec***' : '',
      },
    },
  })
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body })
    const endpoint = endpointOf(path)
    if (endpoint === '/settings/sinks' && method === 'GET') {
      if (state.p2pBound) {
        state.feishu = Object.assign({}, state.feishu, {
          chat_id: 'chat-p2p-demo',
          chat_type: 'p2p',
          chat_name: '单聊',
        })
      }
      return responseOf(doc())
    }
    if (endpoint === '/settings/sinks' && method === 'POST') {
      if (body && body.credentials && body.credentials.DEEPSALE_FEISHU_APP_ID) state.feishuConfigured = true
      if (body && body.credentials && body.credentials.DEEPSALE_WECOM_WEBHOOK) state.wecomWebhookConfigured = true
      if (body && body.credentials && body.credentials.DEEPSALE_WECOM_SECRET) state.wecomSecretConfigured = true
      if (body && body.feishu) state.feishu = Object.assign({}, state.feishu, body.feishu)
      if (body && body.wecom) state.wecom = Object.assign({}, state.wecom, body.wecom)
      return responseOf(doc())
    }
    if (endpoint === '/sinks/feishu/ws' && method === 'POST') {
      if (body.action === 'start') {
        return responseOf({ ok: true, status: 'running', running: true, error: null, app_id_masked: 'app***' })
      }
      if (body.action === 'stop') {
        return responseOf({ ok: true, status: 'stopped', running: false, error: null })
      }
      return responseOf({ ok: true, status: 'stopped', running: false })
    }
    if (endpoint === '/sinks/feishu/chats' && method === 'GET') {
      return responseOf({
        ok: true,
        chats: [{ chat_id: 'group-demo', name: '演示群聊', chat_type: 'group', chat_mode: 'group' }],
        has_more: false,
      })
    }
    if (endpoint === '/sinks/test' && method === 'POST') {
      if (state.testFail) {
        return responseOf({ ok: false, target: body.target, status: 'failed', detail: state.testDetail })
      }
      return responseOf({
        ok: true,
        target: body.target,
        status: 'success',
        test_card: body.target === 'feishu_im',
        business_leads: 0,
        notice: '仅发送纯连通测试卡片，不包含任何业务线索或客户数据。',
      })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const notices = []
  harness.mount(client.InsightsView, {
    data: insightsData('alpha'),
    scopeKey: 'agency/client_alpha::client_alpha',
    busy: false,
    switchingClient: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: (notice) => notices.push(notice),
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  })
  await harness.settle(8)
  const tree = harness.tree
  for (const [failure, expected] of [
    [{ code: 'http_200', detail: 'wecom_ip_not_trusted' }, '企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试'],
    [{ code: 'wecom_errcode_60020' }, '企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试'],
    [{ code: 'wecom_errcode_93000' }, '企业微信接口拒绝请求（业务码 93000）'],
    [{ code: 'wecom_send_http_500' }, '企业微信群机器人发送失败'],
    [{ code: 'wecom_token_invalid' }, '企业微信应用鉴权失败'],
    [{ code: 'feishu_ws_start_failed' }, '飞书长连接启动失败'],
    [{ code: 'client_missing' }, '当前工作区未正确绑定'],
  ]) {
    const label = client.sinkFailureLabel(failure)
    assert.ok(label.includes(expected), failure.code + ' -> ' + label)
    assert.equal(label.includes('本地服务暂时不可用'), false)
    for (const raw of ['wecom_ip_not_trusted', 'wecom_errcode_', 'wecom_send_', 'wecom_token_', 'feishu_ws_', 'client_missing']) {
      assert.equal(label.includes(raw), false, failure.code + ' leaked ' + raw)
    }
  }
  assert.ok(textOf(tree).includes('推送通道设置'))
  assert.ok(textOf(tree).includes('Tier 1 · 飞书机器人（推荐 · 零域名零服务器长连接）'))
  assert.ok(textOf(byTestId(tree, 'feishu-credentials-state')).includes('App ID 未配置'))
  const permissions = byTestId(tree, 'feishu-permissions-guide')
  assert.ok(permissions)
  const permissionsText = textOf(permissions)
  for (const scope of [
    'im:message',
    'im:message:send_as_bot',
    'im:message:readonly',
    'im:chat:readonly',
    'im:message:p2p_msg:readonly',
    'card.action.trigger',
    'im.message.receive_v1',
  ]) {
    assert.ok(permissionsText.includes(scope), scope)
  }
  assert.ok(textOf(byTestId(tree, 'feishu-p2p-box')).includes('在飞书中给机器人发一句「你好」即可自动绑定单聊，无需手抄 ID'))

  // Step 1: save credentials; secret never echoed; masked state returned.
  byTestId(tree, 'feishu-app-id').props.onChange({ target: { value: 'example-app-id' } })
  byTestId(tree, 'feishu-app-secret').props.onChange({ target: { value: 'example-app-secret' } })
  harness.rerender()
  byTestId(harness.tree, 'feishu-save-credentials').props.onClick()
  await harness.settle(8)
  const saveCall = calls.find((call) => endpointOf(call.path) === '/settings/sinks' && call.method === 'POST')
  assert.ok(saveCall)
  assert.equal(saveCall.body.actor, 'human')
  assert.equal(saveCall.body.confirm, true)
  assert.equal(saveCall.body.credentials.DEEPSALE_FEISHU_APP_ID, 'example-app-id')
  assert.equal(saveCall.body.credentials.DEEPSALE_FEISHU_APP_SECRET, 'example-app-secret')
  assert.equal(saveCall.body.feishu.enabled, true)
  assert.equal(byTestId(harness.tree, 'feishu-app-id').props.value, '')
  assert.equal(byTestId(harness.tree, 'feishu-app-secret').props.value, '')
  assert.ok(textOf(byTestId(harness.tree, 'feishu-credentials-state')).includes('App ID 已配置（app***）'))
  assert.ok(textOf(byTestId(harness.tree, 'feishu-credentials-state')).includes('App Secret 已配置（sec***）'))
  assert.equal(textOf(harness.tree).includes('example-app-secret'), false)
  // Saving with blank credential inputs preserves the existing secrets (no overwrite).
  byTestId(harness.tree, 'feishu-save-credentials').props.onClick()
  await harness.settle(6)
  const blankSave = calls
    .filter((call) => endpointOf(call.path) === '/settings/sinks' && call.method === 'POST')
    .pop()
  assert.equal(blankSave.body.credentials, undefined)
  assert.ok(textOf(byTestId(harness.tree, 'push-channels-message')).includes('保留既有'))
  assert.ok(textOf(byTestId(harness.tree, 'feishu-credentials-state')).includes('App ID 已配置'))

  // Step 2: WS start/stop + status badge Chinese states.
  assert.equal(textOf(byTestId(harness.tree, 'feishu-ws-status')), '长连接：未启动')
  byTestId(harness.tree, 'feishu-ws-start').props.onClick()
  await harness.settle(8)
  assert.equal(textOf(byTestId(harness.tree, 'feishu-ws-status')), '长连接：已连接')
  byTestId(harness.tree, 'feishu-ws-stop').props.onClick()
  await harness.settle(8)
  assert.equal(textOf(byTestId(harness.tree, 'feishu-ws-status')), '长连接：未启动')
  const wsCalls = calls.filter((call) => endpointOf(call.path) === '/sinks/feishu/ws')
  assert.deepEqual(wsCalls[0].body, { actor: 'human', action: 'start' })
  assert.deepEqual(wsCalls[1].body, { actor: 'human', action: 'stop' })

  // Single-chat refresh bind state + group list/selection/whitelist save.
  state.p2pBound = true
  byTestId(harness.tree, 'feishu-refresh-bind').props.onClick()
  await harness.settle(8)
  assert.ok(textOf(byTestId(harness.tree, 'feishu-p2p-status')).includes('已绑定单聊'))
  // allowed_operators can be saved independently in single-chat mode without touching the binding.
  byTestId(harness.tree, 'feishu-allowed-operators').props.onChange({
    target: { value: 'operator-solo\n' },
  })
  harness.rerender()
  assert.ok(byTestId(harness.tree, 'feishu-operators-box'))
  byTestId(harness.tree, 'feishu-save-operators').props.onClick()
  await harness.settle(8)
  const soloSave = calls
    .filter((call) => endpointOf(call.path) === '/settings/sinks' && call.method === 'POST')
    .pop()
  assert.deepEqual(soloSave.body.feishu, { allowed_operators: ['operator-solo'] })
  assert.ok(textOf(byTestId(harness.tree, 'push-channels-message')).includes('不改变当前单聊/群聊绑定'))
  byTestId(harness.tree, 'feishu-load-chats').props.onClick()
  await harness.settle(8)
  const chatSelect = byTestId(harness.tree, 'feishu-chat-select')
  assert.ok(chatSelect)
  assert.equal(optionsOf(chatSelect)[0].props.value, 'group-demo')
  assert.ok(textOf(optionsOf(chatSelect)[0]).includes('演示群聊'))
  byTestId(harness.tree, 'feishu-allowed-operators').props.onChange({
    target: { value: 'operator-one\n operator-two \n' },
  })
  harness.rerender()
  byTestId(harness.tree, 'feishu-save-group').props.onClick()
  await harness.settle(8)
  const groupSave = calls
    .filter((call) => endpointOf(call.path) === '/settings/sinks' && call.method === 'POST')
    .pop()
  assert.equal(groupSave.body.feishu.chat_id, 'group-demo')
  assert.equal(groupSave.body.feishu.chat_type, 'group')
  assert.deepEqual(groupSave.body.feishu.allowed_operators, ['operator-one', 'operator-two'])
  assert.ok(textOf(byTestId(harness.tree, 'feishu-chats-note')).includes('已拉取 1 个群聊'))
  assert.ok(textOf(byTestId(harness.tree, 'push-channels-message')).includes('群聊模式'))

  // Step 3: pure connectivity test card (success then Chinese failure).
  byTestId(harness.tree, 'feishu-test-card').props.onClick()
  await harness.settle(8)
  let testCalls = calls.filter((call) => endpointOf(call.path) === '/sinks/test')
  assert.deepEqual(testCalls[testCalls.length - 1].body, { actor: 'human', target: 'feishu_im' })
  assert.ok(textOf(byTestId(harness.tree, 'feishu-test-result')).includes('仅发纯连通测试卡片，不含任何业务线索'))
  state.testFail = true
  byTestId(harness.tree, 'feishu-test-card').props.onClick()
  await harness.settle(8)
  const failureText = textOf(byTestId(harness.tree, 'feishu-test-result'))
  assert.ok(failureText.includes('业务码 999'))
  assert.equal(failureText.includes('feishu_code_999'), false)
  state.testFail = false

  // WeCom Tier 2: app gate, app save/test, webhook save/test.
  byTestId(harness.tree, 'wecom-mode-app').props.onClick()
  harness.rerender()
  const gateText = textOf(byTestId(harness.tree, 'wecom-app-gate'))
  assert.ok(gateText.includes('需在企微后台配置企业可信 IP（否则易触发 60020）'))
  assert.ok(gateText.includes('公网 HTTPS 回调域名'))
  assert.ok(gateText.includes('当前可在侧栏登记回执'))
  byTestId(harness.tree, 'wecom-corp-id').props.onChange({ target: { value: 'corp-demo' } })
  byTestId(harness.tree, 'wecom-agent-id').props.onChange({ target: { value: '10001' } })
  byTestId(harness.tree, 'wecom-secret').props.onChange({ target: { value: 'example-wecom-secret' } })
  byTestId(harness.tree, 'wecom-touser').props.onChange({ target: { value: 'operator-demo' } })
  harness.rerender()
  byTestId(harness.tree, 'wecom-save-app').props.onClick()
  await harness.settle(8)
  const appSave = calls
    .filter((call) => endpointOf(call.path) === '/settings/sinks' && call.method === 'POST')
    .pop()
  assert.equal(appSave.body.credentials.DEEPSALE_WECOM_SECRET, 'example-wecom-secret')
  assert.equal(appSave.body.wecom.mode, 'app')
  assert.equal(appSave.body.wecom.enabled, true)
  assert.equal(appSave.body.wecom.corp_id, 'corp-demo')
  assert.equal(appSave.body.wecom.agent_id, '10001')
  assert.equal(appSave.body.wecom.touser, 'operator-demo')
  assert.equal(byTestId(harness.tree, 'wecom-secret').props.value, '')
  assert.equal(textOf(harness.tree).includes('example-wecom-secret'), false)
  byTestId(harness.tree, 'wecom-test-app').props.onClick()
  await harness.settle(8)
  testCalls = calls.filter((call) => endpointOf(call.path) === '/sinks/test')
  assert.deepEqual(testCalls[testCalls.length - 1].body, { actor: 'human', target: 'wecom_app' })
  assert.ok(textOf(byTestId(harness.tree, 'wecom-test-result')).includes('回执在左侧「已推送」登记'))
  // WeCom 60020 / business-code failures map to Chinese guidance and notify exactly like Feishu.
  state.testFail = true
  state.testDetail = 'wecom_ip_not_trusted'
  byTestId(harness.tree, 'wecom-test-app').props.onClick()
  await harness.settle(8)
  const wecomGateFailure = textOf(byTestId(harness.tree, 'wecom-test-result'))
  assert.ok(wecomGateFailure.includes('企业可信 IP 未配置（60020）'))
  assert.ok(wecomGateFailure.includes('添加本机出口 IP'))
  assert.equal(wecomGateFailure.includes('wecom_ip_not_trusted'), false)
  assert.equal(wecomGateFailure.includes('本地服务暂时不可用'), false)
  const lastNotice = notices[notices.length - 1]
  assert.ok(lastNotice && lastNotice.kind === 'error')
  assert.ok(lastNotice.text.includes('企业可信 IP 未配置（60020）'))
  assert.equal(lastNotice.text.includes('wecom_ip_not_trusted'), false)
  state.testFail = false
  state.testDetail = 'feishu_code_999'

  byTestId(harness.tree, 'wecom-mode-webhook').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'wecom-webhook-input').props.onChange({ target: { value: 'example-hook-value' } })
  harness.rerender()
  byTestId(harness.tree, 'wecom-save-webhook').props.onClick()
  await harness.settle(8)
  const hookSave = calls
    .filter((call) => endpointOf(call.path) === '/settings/sinks' && call.method === 'POST')
    .pop()
  assert.equal(hookSave.body.credentials.DEEPSALE_WECOM_WEBHOOK, 'example-hook-value')
  assert.equal(hookSave.body.wecom.mode, 'webhook')
  assert.equal(hookSave.body.wecom.enabled, true)
  assert.equal(byTestId(harness.tree, 'wecom-webhook-input').props.value, '')
  byTestId(harness.tree, 'wecom-test-webhook').props.onClick()
  await harness.settle(8)
  testCalls = calls.filter((call) => endpointOf(call.path) === '/sinks/test')
  assert.deepEqual(testCalls[testCalls.length - 1].body, { actor: 'human', target: 'wecom_webhook' })
  assert.ok(textOf(byTestId(harness.tree, 'wecom-test-result')).includes('回执在左侧「已推送」登记'))

  // Cross-client scope switch clears every Feishu/WeCom draft and result.
  byTestId(harness.tree, 'feishu-app-id').props.onChange({ target: { value: 'draft-app-alpha' } })
  byTestId(harness.tree, 'feishu-app-secret').props.onChange({ target: { value: 'draft-secret-alpha' } })
  byTestId(harness.tree, 'feishu-allowed-operators').props.onChange({ target: { value: 'alpha-operator' } })
  byTestId(harness.tree, 'wecom-webhook-input').props.onChange({ target: { value: 'alpha-hook-draft' } })
  harness.rerender()
  // Client beta is a fresh workspace with no saved sink configuration.
  state.feishuConfigured = false
  state.wecomWebhookConfigured = false
  state.wecomSecretConfigured = false
  state.feishu = {
    enabled: false,
    chat_id: '',
    chat_type: '',
    chat_name: '',
    bound_open_id: '',
    allowed_operators: [],
    auto_bind_p2p: true,
  }
  state.wecom = { enabled: false, mode: 'webhook', corp_id: '', agent_id: '', touser: '@all' }
  harness.props = Object.assign({}, harness.props, {
    data: insightsData('beta'),
    scopeKey: 'agency/client_beta::client_beta',
  })
  harness.rerender()
  await harness.settle(8)
  assert.equal(byTestId(harness.tree, 'feishu-app-id').props.value, '')
  assert.equal(byTestId(harness.tree, 'feishu-app-secret').props.value, '')
  assert.equal(byTestId(harness.tree, 'feishu-allowed-operators').props.value, '')
  assert.equal(byTestId(harness.tree, 'wecom-webhook-input').props.value, '')
  assert.equal(findByTestId(harness.tree, 'feishu-test-result').length, 0)
  assert.equal(findByTestId(harness.tree, 'wecom-test-result').length, 0)
  assert.equal(textOf(harness.tree).includes('draft-secret-alpha'), false)
  assert.equal(textOf(harness.tree).includes('alpha-hook-draft'), false)
})

// ---------------------------------------------------------------------------
// 6. Schedule panel in TasksView
// ---------------------------------------------------------------------------

test('TasksView schedule panel loads rules, highlights risk auto-pause and supports create/toggle/trigger/delete', async () => {
  const calls = []
  const state = {
    rules: [
      {
        id: 'sch-risk001',
        name: 'design daily',
        schedule_type: 'daily',
        time: '09:30',
        timezone: '+08:00',
        pack: { name: 'design', version: '1.0.0' },
        source: 'sample',
        goal: '找装修客户',
        city: '杭州',
        enabled: false,
        last_status: 'risk_wall',
        next_run_at: null,
        auto_paused_reason: 'risk_wall',
        paused_at: '2026-12-20T10:00:00+08:00',
      },
      {
        id: 'sch-run002',
        name: 'design hourly',
        schedule_type: 'every_1h',
        timezone: '+08:00',
        pack: { name: 'design', version: '1.0.0' },
        source: 'sample',
        goal: '找品牌客户',
        city: '',
        enabled: true,
        last_status: 'skipped_busy',
        next_run_at: '2026-12-22T10:00:00+08:00',
        auto_paused_reason: null,
      },
    ],
  }
  const fetchImpl = (path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body })
    const endpoint = endpointOf(path)
    if (endpoint === '/schedules' && method === 'GET') {
      return responseOf({
        ok: true,
        schedules: state.rules,
        rules: state.rules,
        count: state.rules.length,
        scheduler_running: true,
      })
    }
    if (endpoint === '/schedules' && method === 'POST') {
      const created = {
        id: 'sch-new003',
        name: 'created rule',
        schedule_type: body.schedule_type,
        time: body.time || null,
        run_at: body.run_at || null,
        timezone: body.timezone,
        pack: body.pack,
        source: body.source,
        goal: body.goal || null,
        city: body.city || null,
        enabled: true,
        last_status: null,
        next_run_at: body.schedule_type === 'once' ? body.run_at : '2026-12-22T12:00:00+08:00',
        auto_paused_reason: null,
      }
      state.rules = state.rules.concat([created])
      return responseOf({ ok: true, schedule: created, rule: created, notice: '规则已保存至本工作区 schedules/；默认不自动授权或外发。' })
    }
    if (endpoint.startsWith('/schedules/sch-') && method === 'PATCH') {
      const id = endpoint.slice('/schedules/'.length)
      const current = state.rules.find((rule) => rule.id === id)
      const updated = Object.assign({}, current, { enabled: Boolean(body && body.enabled) })
      state.rules = state.rules.map((rule) => (rule.id === id ? updated : rule))
      return responseOf({ ok: true, schedule: updated, rule: updated, notice: '规则已更新；真实安全验证墙未解除时拒绝重新启用。' })
    }
    if (endpoint.startsWith('/schedules/sch-') && endpoint.endsWith('/trigger') && method === 'POST') {
      const id = endpoint.slice('/schedules/'.length, -'/trigger'.length)
      const current = state.rules.find((rule) => rule.id === id)
      return responseOf({
        ok: true,
        triggered: true,
        status: 'completed',
        run_id: 'run-demo',
        schedule: current,
        rule: current,
        notice: '立即试跑一次：同样走工作区互斥锁、熔断与冷却约束，0 自动推卡。',
      })
    }
    if (endpoint.startsWith('/schedules/sch-') && method === 'DELETE') {
      const id = endpoint.slice('/schedules/'.length)
      state.rules = state.rules.filter((rule) => rule.id !== id)
      return responseOf({ ok: true, deleted: true, notice: '规则已删除；已产生的运行记录保持不变。' })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }
  const harness = createHookHarness()
  const client = loadClient(fetchImpl, harness.react)
  const notices = []
  const props = {
    data: {
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      runs: [],
      readiness: { sources: [{ id: 'sample', label: '离线样例', available: true }], risk: {} },
    },
    busy: false,
    switchingClient: false,
    act: () => Promise.resolve(),
    loading: false,
    nonce: 0,
    setNotice: (notice) => notices.push(notice),
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'agency/client_alpha::client_alpha',
  }
  harness.mount(client.TasksView, props)
  assert.equal(calls.length, 0)
  assert.ok(findByTestId(harness.tree, 'schedule-banner').length === 1)
  assert.ok(textOf(byTestId(harness.tree, 'schedule-banner')).includes('仅工作区进程内调度，不写 Windows 计划任务；定时严禁自动推卡'))
  byTestId(harness.tree, 'schedule-load').props.onClick()
  await harness.settle(8)
  assert.equal(calls.filter((call) => endpointOf(call.path) === '/schedules' && call.method === 'GET').length, 1)
  const ruleRisk = textOf(byTestId(harness.tree, 'schedule-rule-sch-risk001'))
  assert.ok(ruleRisk.includes('设计'))
  assert.ok(ruleRisk.includes('找装修客户'))
  assert.ok(ruleRisk.includes('周期：每日 09:30'))
  assert.ok(ruleRisk.includes('时区：+08:00'))
  assert.ok(ruleRisk.includes('上次运行：风控熔断已暂停'))
  const paused = textOf(byTestId(harness.tree, 'schedule-risk-paused-sch-risk001'))
  assert.ok(paused.includes('因真实安全验证墙已自动暂停本规则（不会自动复活）'))
  assert.ok(paused.includes('请先在「设置 → 抓取来源与安全状态」人工解除熔断'))
  const ruleBusy = textOf(byTestId(harness.tree, 'schedule-rule-sch-run002'))
  assert.ok(ruleBusy.includes('上次运行：已有运行中批次，本次跳过'))
  assert.equal(textOf(harness.tree).includes('skipped_busy'), false)
  assert.equal(textOf(harness.tree).includes('risk_wall'), false)
  assert.ok(textOf(byTestId(harness.tree, 'schedule-create-note')).includes('仅工作区进程内调度，不写 Windows 计划任务；定时严禁自动推卡'))

  // Create a daily rule with explicit timezone.
  byTestId(harness.tree, 'schedule-goal-input').props.onChange({ target: { value: '找新客户' } })
  byTestId(harness.tree, 'schedule-city-input').props.onChange({ target: { value: '上海' } })
  byTestId(harness.tree, 'schedule-cadence').props.onChange({ target: { value: 'daily' } })
  harness.rerender()
  byTestId(harness.tree, 'schedule-time-input').props.onChange({ target: { value: '09:30' } })
  byTestId(harness.tree, 'schedule-timezone-input').props.onChange({ target: { value: '-05:30' } })
  harness.rerender()
  byTestId(harness.tree, 'schedule-create').props.onClick()
  await harness.settle(8)
  const createCall = calls.find((call) => endpointOf(call.path) === '/schedules' && call.method === 'POST')
  assert.ok(createCall)
  assert.equal(createCall.body.actor, 'human')
  assert.equal(createCall.body.schedule_type, 'daily')
  assert.equal(createCall.body.time, '09:30')
  assert.equal(createCall.body.timezone, '-05:30')
  assert.deepEqual(createCall.body.pack, { name: 'design', version: '1.0.0' })
  assert.equal(createCall.body.goal, '找新客户')
  assert.equal(createCall.body.city, '上海')
  assert.equal(createCall.body.source, 'sample')
  assert.equal(createCall.body.enabled, true)
  assert.ok(byTestId(harness.tree, 'schedule-rule-sch-new003'))

  // Toggle, trigger and delete rule.
  byTestId(harness.tree, 'schedule-toggle-sch-new003').props.onClick()
  await harness.settle(8)
  const patchCall = calls.find((call) => endpointOf(call.path) === '/schedules/sch-new003' && call.method === 'PATCH')
  assert.ok(patchCall)
  assert.deepEqual(patchCall.body, { actor: 'human', enabled: false })
  assert.ok(textOf(byTestId(harness.tree, 'schedule-rule-sch-new003')).includes('已停用'))
  byTestId(harness.tree, 'schedule-trigger-sch-run002').props.onClick()
  await harness.settle(8)
  const triggerCall = calls.find((call) => endpointOf(call.path) === '/schedules/sch-run002/trigger')
  assert.ok(triggerCall)
  assert.deepEqual(triggerCall.body, { actor: 'human' })
  assert.ok(textOf(byTestId(harness.tree, 'schedule-message')).includes('0 自动推卡'))
  assert.equal(textOf(byTestId(harness.tree, 'schedule-message')).includes('completed'), false)
  byTestId(harness.tree, 'schedule-delete-sch-risk001').props.onClick()
  await harness.settle(2)
  assert.equal(
    calls.filter((call) => endpointOf(call.path) === '/schedules/sch-risk001' && call.method === 'DELETE').length,
    0,
  )
  assert.ok(byTestId(harness.tree, 'schedule-delete-confirm-box-sch-risk001'))
  byTestId(harness.tree, 'schedule-delete-cancel-sch-risk001').props.onClick()
  harness.rerender()
  assert.equal(findByTestId(harness.tree, 'schedule-delete-confirm-box-sch-risk001').length, 0)
  byTestId(harness.tree, 'schedule-delete-sch-risk001').props.onClick()
  harness.rerender()
  assert.ok(byTestId(harness.tree, 'schedule-delete-confirm-box-sch-risk001'))
  byTestId(harness.tree, 'schedule-delete-confirm-sch-risk001').props.onClick()
  await harness.settle(8)
  const deleteCall = calls.find((call) => endpointOf(call.path) === '/schedules/sch-risk001' && call.method === 'DELETE')
  assert.ok(deleteCall)
  assert.equal(findByTestId(harness.tree, 'schedule-rule-sch-risk001').length, 0)

  // Once cadence exposes run_at and sends it; scope switch clears the draft.
  byTestId(harness.tree, 'schedule-cadence').props.onChange({ target: { value: 'once' } })
  harness.rerender()
  assert.ok(byTestId(harness.tree, 'schedule-run-at-input'))
  byTestId(harness.tree, 'schedule-run-at-input').props.onChange({ target: { value: '2026-12-31T09:00' } })
  byTestId(harness.tree, 'schedule-goal-input').props.onChange({ target: { value: 'alpha-only-goal' } })
  harness.rerender()
  harness.props = Object.assign({}, props, {
    data: Object.assign({}, props.data),
    scopeKey: 'agency/client_beta::client_beta',
  })
  state.rules = []
  harness.rerender()
  await harness.settle(4)
  assert.equal(findByTestId(harness.tree, 'schedule-rule-sch-run002').length, 0)
  byTestId(harness.tree, 'schedule-load').props.onClick()
  await harness.settle(6)
  assert.equal(byTestId(harness.tree, 'schedule-goal-input').props.value, '')
  byTestId(harness.tree, 'schedule-cadence').props.onChange({ target: { value: 'once' } })
  harness.rerender()
  assert.equal(byTestId(harness.tree, 'schedule-run-at-input').props.value, '')
})

// ---------------------------------------------------------------------------
// 7. QueryPlan feedback weighting
// ---------------------------------------------------------------------------

test('QueryPlanPanel renders feedback_weighting boosts, suppresses and the workspace-only source-file note', async () => {
  const harness = createHookHarness()
  const client = loadClient((path) => {
    if (endpointOf(path) === '/query-plan') {
      return responseOf({
        ok: true,
        plan: {
          pack: { name: 'design', version: '1.0.0' },
          goal: '找设计客户',
          city: '杭州',
          base_queries: ['品牌设计'],
          queries: ['品牌视觉 外包', '装修 设计', '低价 模板'],
          tuning: [],
          reject_histogram: {},
          min_tuning_count: 2,
          early_stop: {},
          word_audit: {},
          feedback_weighting: {
            preferred_services: ['品牌视觉'],
            suppressed_services: ['低价模板'],
            service_scores: { 品牌视觉: 2, 低价模板: -2 },
            boosted_queries: ['品牌视觉 外包'],
            demoted_queries: ['低价 模板'],
            applied: true,
            note: '依据本工作区执行反馈',
          },
        },
      })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpointOf(path) })
  }, harness.react)
  harness.mount(client.QueryPlanPanel, {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    busy: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    onDone: () => {},
  })
  byTestId(harness.tree, 'query-plan-goal').props.onChange({ target: { value: '找设计客户' } })
  harness.rerender()
  byTestId(harness.tree, 'query-plan-preview').props.onClick()
  await harness.settle(8)
  const block = byTestId(harness.tree, 'query-plan-feedback-weighting')
  assert.ok(block)
  const preferredText = textOf(byTestId(harness.tree, 'query-plan-preferred'))
  assert.ok(preferredText.includes('品牌视觉'))
  assert.ok(preferredText.includes('品牌视觉 外包'))
  const suppressedText = textOf(byTestId(harness.tree, 'query-plan-suppressed'))
  assert.ok(suppressedText.includes('低价模板'))
  assert.ok(suppressedText.includes('低价 模板'))
  assert.ok(textOf(byTestId(harness.tree, 'query-plan-weighting-note')).includes('仅影响本工作区搜索词排序，绝不改写行业包源文件'))
})

test('TasksView detail header 定时任务 button is a real control that prefills the schedule panel from the current task', async () => {
  const calls = []
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    calls.push({ path: String(path), method })
    if (endpointOf(path) === '/schedules' && method === 'GET') {
      return responseOf({ ok: true, schedules: [], rules: [], count: 0, scheduler_running: true })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpointOf(path) })
  }, harness.react)
  harness.mount(client.TasksView, {
    data: {
      packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
      runs: [
        {
          run_id: 'run-task',
          task_id: 'task-1',
          batch_id: 'batch-1',
          pack: { name: 'design', version: '1.0.0' },
          source: 'sample',
          status: 'completed',
          stage: 'completed',
          goal: '找装修客户',
          city: '杭州',
          created_at: '2026-12-20T10:00:00+08:00',
          counts: { pending_review: 1, leads_total: 1 },
        },
      ],
      leads: [],
      leadsPending: [],
      readiness: {
        sources: [{ id: 'sample', label: '离线样例', available: true }],
        risk: {},
      },
    },
    busy: false,
    switchingClient: false,
    act: () => Promise.resolve(),
    loading: false,
    nonce: 0,
    setNotice: () => {},
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
    scopeKey: 'self-hosted/default',
  })
  const button = byTestId(harness.tree, 'schedule-task')
  assert.ok(button)
  assert.equal(button.props.disabled, false)
  assert.equal(typeof button.props.onClick, 'function')
  assert.ok(String(button.props.title).includes('预填'))
  button.props.onClick()
  await harness.settle(8)
  await harness.settle(8)
  assert.equal(calls.filter((call) => endpointOf(call.path) === '/schedules' && call.method === 'GET').length, 1)
  assert.ok(byTestId(harness.tree, 'schedule-panel'))
  assert.equal(byTestId(harness.tree, 'schedule-pack-select').props.value, 'design@1.0.0')
  assert.equal(byTestId(harness.tree, 'schedule-goal-input').props.value, '找装修客户')
  assert.equal(byTestId(harness.tree, 'schedule-city-input').props.value, '杭州')
  assert.ok(textOf(byTestId(harness.tree, 'schedule-message')).includes('预填'))
  assert.equal(sourceCode.includes("'data-testid': 'schedule-task',\n                  disabled: true"), false)
  assert.equal(builtCode.includes("'data-testid': 'schedule-task',\n                  disabled: true"), false)
})

test('已推送 tab has one delivered-records panel and shows a concise empty state only when truly zero delivered records', async () => {
  const awaiting = {
    lead_code: 'DS-ONLY-PENDING',
    lead_id: 701,
    task_id: 'task-empty-sent',
    status: 'awaiting_authorize',
    delivery_ref: '',
    title: '待推送标题',
    summary: '待推送摘要',
    text: '待推送正文',
    quote: '待推送正文',
    target: '',
    can_authorize: true,
    can_cancel: true,
  }
  const data = {
    packs: [{ name: 'design', version: '1.0.0', display_name: '设计' }],
    runs: [],
    deliveries: { items: [awaiting], targets: [{ id: 'simulated_local', label: '本地模拟输出' }] },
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
  byTestId(harness.tree, 'push-filter-sent').props.onClick()
  harness.rerender()
  assert.equal(textOf(byTestId(harness.tree, 'push-filter-sent')), '已推送0')
  assert.equal(findByTestId(harness.tree, 'delivered-records-panel').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-list').length, 0)
  assert.equal(findByTestId(harness.tree, 'push-empty-sent').length, 1)
  assert.ok(textOf(byTestId(harness.tree, 'push-empty-sent')).includes('还没有推送记录'))
})

// ---------------------------------------------------------------------------
// 8. Cross-scope push preview/confirm isolation
// ---------------------------------------------------------------------------

test('PushCard scope switch clears intelligence preview and pending confirm and drops late responses from the old client', async () => {
  let deferredCopy = null
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    const endpoint = endpointOf(path)
    if (endpoint === '/leads/DS-PUSH-BOSS/copy' && method === 'GET') {
      if (!deferredCopy) {
        deferredCopy = {}
        deferredCopy.promise = new Promise((resolve) => {
          deferredCopy.resolve = resolve
        })
        return deferredCopy.promise
      }
      return responseOf({
        ok: true,
        workspace: 'agency/client_beta',
        client: 'client_beta',
        copy: Object.assign({}, BOSS_COPY, { value_headline: 'BETA-CLIENT-ONLY', material_hash: 'hash-beta' }),
      })
    }
    if (endpoint === '/settings/sinks') return responseOf(SINKS_CONFIGURED)
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }, harness.react)
  let actCalls = 0
  const props = {
    item: pushItem(),
    targets: REAL_TARGETS,
    previewOpen: true,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act: () => {
      actCalls += 1
      return Promise.resolve(null)
    },
  }
  harness.mount(client.PushCard, props)
  await harness.settle(2)
  assert.ok(deferredCopy)
  harness.props = Object.assign({}, props, {
    scopeKey: 'agency/client_beta::client_beta',
    item: pushItem({ platform: 'boss', platform_label: 'BOSS直聘' }),
  })
  harness.rerender()
  // Resolve the alpha response after switching to beta; it must be ignored.
  deferredCopy.resolve({
    ok: true,
    workspace: 'agency/client_alpha',
    client: 'client_alpha',
    json: () =>
      Promise.resolve({
        ok: true,
        workspace: 'agency/client_alpha',
        client: 'client_alpha',
        copy: Object.assign({}, BOSS_COPY, { value_headline: 'ALPHA-LATE-LEAK', material_hash: 'hash-alpha' }),
      }),
  })
  await harness.settle(8)
  assert.equal(textOf(harness.tree).includes('ALPHA-LATE-LEAK'), false)
  assert.ok(textOf(harness.tree).includes('BETA-CLIENT-ONLY'))
  byTestId(harness.tree, 'target-select-DS-PUSH-BOSS').props.onChange({ target: { value: 'feishu_im' } })
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.onClick()
  harness.rerender()
  assert.ok(byTestId(harness.tree, 'push-confirm-panel-DS-PUSH-BOSS'))
  harness.props = Object.assign({}, harness.props, { scopeKey: 'agency/client_alpha::client_alpha' })
  harness.rerender()
  await harness.settle(4)
  assert.equal(findByTestId(harness.tree, 'push-confirm-panel-DS-PUSH-BOSS').length, 0)
  assert.equal(actCalls, 0)
})

test('legacy 2B simulated push compatibility remains exact when no copy/hash is present', async () => {
  const calls = []
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    const body = init && typeof init.body === 'string' ? JSON.parse(init.body) : null
    calls.push({ path: String(path), method, body })
    if (endpointOf(path) === '/deliveries/authorize' && method === 'POST') {
      return responseOf({ ok: true, status: 'delivered' })
    }
    return responseOf({ ok: true })
  }, harness.react)
  let lastMessage = ''
  harness.mount(client.PushCard, {
    item: pushItem({
      lead_code: 'DS-LEGACY-PUSH',
      source_url: 'https://example.invalid/legacy',
      platform: 'xiaohongshu',
      platform_label: '小红书',
    }),
    targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    busy: false,
    act: (operation, message) =>
      Promise.resolve()
        .then(operation)
        .then((doc) => {
          lastMessage = typeof message === 'function' ? message(doc) : message
          return doc
        }),
  })
  await harness.settle(2)
  const visible = textOutsideDetails(harness.tree)
  assert.ok(visible.includes('本地模拟出口 · 无真实外发'))
  assert.ok(visible.includes('取消/撤出待推送'))
  assert.ok(visible.includes('不会发生任何外发'))
  assert.equal(visible.includes('加载情报卡预览'), true)
  byTestId(harness.tree, 'push-confirm-open-DS-LEGACY-PUSH').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-final-DS-LEGACY-PUSH').props.onClick()
  await harness.settle(6)
  const post = calls.find((call) => endpointOf(call.path) === '/deliveries/authorize')
  assert.ok(post)
  assert.deepEqual(post.body, {
    actor: 'human',
    confirm: true,
    lead_code: 'DS-LEGACY-PUSH',
    target: 'simulated_local',
    scope: 'im_card',
    content_revision: 'rev-push',
  })
  assert.ok(lastMessage.includes('无真实外发'))
})

test('P2 review cleanup: stale stage wording removed, narrow platform badge retained, secondary affordances present', () => {
  for (const text of [sourceCode, builtCode]) {
    assert.equal(text.includes('2B 阶段'), false)
    assert.equal(text.includes('2C 阶段'), false)
    assert.equal(text.includes('2B 仅'), false)
    assert.equal(text.includes('未接入（2B'), false)
    assert.equal(text.includes('已通过飞书执行反馈卡发送执行反馈卡'), false)
    assert.ok(text.includes('暂未接入 · 当前仅在本机工作区运行'))
    assert.ok(text.includes('不预置固定模板'))
    assert.ok(text.includes('当前版本未接入'))
    assert.ok(text.includes('@media (max-width: 760px)'))
    assert.ok(text.includes('.row.flow.ds-push-row > .cell.ds-flow-platform'))
    assert.ok(text.includes("'data-testid': 'schedule-delete-confirm-box-'"))
    assert.ok(text.includes("'data-testid': 'feishu-save-operators'"))
    assert.ok(text.includes('wecom_ip_not_trusted'))
    assert.ok(text.includes('企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试'))
  }
})

// ---------------------------------------------------------------------------
// 8. 2C-4 Layer B live-host fixes: drawer copy card layout + precise channel errors
// ---------------------------------------------------------------------------

test('2C-4 drawer intelligence card copy kv overrides drawer grid and wraps horizontally', () => {
  for (const text of [sourceCode, builtCode]) {
    const baseKv = text.indexOf('#deepsale-oss-root .ds-drawer .kv {')
    const drawerCopyKv = text.indexOf('#deepsale-oss-root .ds-drawer .kv.ds-copy-kv {')
    assert.ok(baseKv >= 0)
    assert.ok(drawerCopyKv >= 0)
    assert.ok(drawerCopyKv > baseKv, 'drawer copy override must win by specificity')
    assert.ok(
      text.includes(
        '#deepsale-oss-root .ds-drawer .kv.ds-copy-kv { display: flex; flex-direction: column; gap: 8px; margin: 0; }',
      ),
    )
    assert.ok(text.includes('grid-template-columns: 76px minmax(0, 1fr); gap: 8px; align-items: start;'))
    assert.ok(text.includes('word-break: break-word; white-space: normal;'))
    assert.ok(text.includes("className: 'kv ds-copy-kv'"))
  }
})

test('2C-4 sink test HTTP 200 ok:false detail shows Feishu token transport failure, never HTTP 200', async () => {
  const calls = []
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    const endpoint = endpointOf(path)
    calls.push({ path: String(path), method })
    if (endpoint === '/settings/sinks' && method === 'GET') {
      return responseOf({
        ok: true,
        feishu: {
          enabled: true,
          chat_id: 'chat-demo',
          chat_type: 'p2p',
          chat_name: '单聊',
          bound_open_id: 'operator-demo',
          allowed_operators: [],
          auto_bind_p2p: true,
        },
        wecom: { enabled: false, mode: 'webhook', corp_id: '', agent_id: '', touser: '@all' },
        credentials: {
          feishu: {
            app_id_configured: true,
            app_secret_configured: true,
            configured: true,
            app_id_masked: 'app***',
            app_secret_masked: 'sec***',
          },
          wecom: { webhook_configured: false, secret_configured: false, configured: false, webhook_masked: '', secret_masked: '' },
        },
        config: {
          feishu: { enabled: true, chat_id: 'chat-demo', chat_type: 'p2p', bound_open_id: 'operator-demo', allowed_operators: [] },
          wecom: { enabled: false, mode: 'webhook', corp_id: '', agent_id: '', touser: '@all' },
        },
      })
    }
    if (endpoint === '/sinks/test' && method === 'POST') {
      // Real engine shape: HTTP 200 with ok:false and no `error` field.
      return responseOf({
        ok: false,
        target: 'feishu_im',
        status: 'failed',
        detail: 'feishu_token_transport_failed',
        test_card: true,
        business_leads: 0,
      })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }, harness.react)
  const notices = []
  harness.mount(client.InsightsView, {
    data: insightsData('alpha'),
    scopeKey: 'agency/client_alpha::client_alpha',
    busy: false,
    switchingClient: false,
    act: () => Promise.resolve(),
    nonce: 0,
    setNotice: (notice) => notices.push(notice),
    selectedPackKey: 'design@1.0.0',
    onSelectPackKey: () => {},
  })
  await harness.settle(8)
  byTestId(harness.tree, 'feishu-test-card').props.onClick()
  await harness.settle(8)
  const failureText = textOf(byTestId(harness.tree, 'feishu-test-result'))
  assert.ok(failureText.includes('飞书测试卡片发送失败：'))
  assert.ok(failureText.includes('飞书应用令牌获取失败'))
  assert.ok(failureText.includes('无法连接飞书服务'))
  assert.equal(failureText.includes('HTTP 200'), false)
  assert.equal(failureText.includes('本地服务暂时不可用'), false)
  assert.equal(failureText.includes('feishu_token_transport_failed'), false)
  const lastNotice = notices[notices.length - 1]
  assert.ok(lastNotice && lastNotice.kind === 'error')
  assert.ok(lastNotice.text.includes('飞书应用令牌获取失败'))
  assert.equal(lastNotice.text.includes('HTTP 200'), false)
  assert.equal(lastNotice.text.includes('feishu_token_transport_failed'), false)
  // Direct label + errorText whitelist coverage for every common Feishu/WeCom code.
  for (const [failure, expected, raw] of [
    [{ code: 'http_200', detail: 'feishu_token_transport_failed' }, '飞书应用令牌获取失败', 'feishu_token_transport_failed'],
    [{ code: 'http_200', detail: 'feishu_token_timeout' }, '飞书应用令牌获取超时', 'feishu_token_timeout'],
    [{ code: 'http_200', detail: 'feishu_transport_failed' }, '飞书推送请求失败', 'feishu_transport_failed'],
    [{ code: 'http_200', detail: 'feishu_timeout' }, '飞书推送请求超时', 'feishu_timeout'],
    [{ code: 'http_200', detail: 'feishu_token_rejected_10003' }, '飞书应用凭据被拒绝', 'feishu_token_rejected_10003'],
    [{ code: 'http_200', detail: 'feishu_api_rejected_230001' }, '飞书接口拒绝请求', 'feishu_api_rejected_230001'],
    [{ code: 'http_200', detail: 'feishu_chat_not_bound' }, '尚未绑定接收会话', 'feishu_chat_not_bound'],
    [{ code: 'http_200', detail: 'feishu_not_configured' }, '请先填写并保存飞书应用凭据', 'feishu_not_configured'],
    [{ code: 'http_200', detail: 'wecom_transport_failed' }, '企业微信推送请求失败', 'wecom_transport_failed'],
    [{ code: 'http_200', detail: 'wecom_timeout' }, '企业微信推送请求超时', 'wecom_timeout'],
    [{ code: 'http_200', detail: 'wecom_token_transport_failed' }, '企业微信应用令牌获取失败', 'wecom_token_transport_failed'],
    [{ code: 'http_200', detail: 'wecom_api_rejected_93000' }, '企业微信接口拒绝请求', 'wecom_api_rejected_93000'],
    [{ code: 'http_200', detail: 'wecom_ip_not_trusted' }, '企业可信 IP 未配置', 'wecom_ip_not_trusted'],
  ]) {
    const label = client.sinkFailureLabel(failure)
    assert.ok(label.includes(expected), failure.detail + ' -> ' + label)
    assert.equal(label.includes('HTTP 200'), false, failure.detail)
    assert.equal(label.includes('本地服务暂时不可用'), false, failure.detail)
    assert.equal(label.includes(raw), false, failure.detail + ' leaked raw code')
    const text = client.errorText(failure)
    assert.ok(text.includes(expected), 'errorText ' + failure.detail + ' -> ' + text)
    assert.equal(text.includes('本地服务暂时不可用'), false, failure.detail)
    assert.equal(text.includes(raw), false, failure.detail + ' leaked raw code in errorText')
  }
})

test('2C-4 push failure with last_error/reason feishu_token_transport_failed never says local service unavailable', async () => {
  let phase = 0
  const harness = createHookHarness()
  const client = loadClient((path, init) => {
    const method = (init && init.method) || 'GET'
    const endpoint = endpointOf(path)
    if (endpoint === '/leads/DS-PUSH-BOSS/copy' && method === 'GET') {
      return responseOf({ ok: true, copy: Object.assign({}, BOSS_COPY, { material_hash: 'hash-first-0001' }) })
    }
    if (endpoint === '/settings/sinks') return responseOf(SINKS_CONFIGURED)
    if (endpoint === '/deliveries/authorize' && method === 'POST') {
      phase += 1
      if (phase === 1) {
        return responseOf({
          ok: false,
          status: 'failed',
          last_error: 'feishu_token_transport_failed',
          target: 'feishu_im',
          real_outbound: true,
        })
      }
      return responseOf({
        ok: false,
        status: 'failed',
        reason: 'feishu_token_transport_failed',
        target: 'feishu_im',
        real_outbound: true,
      })
    }
    return responseOf({ ok: false, error: 'unexpected_path', detail: endpoint })
  }, harness.react)
  const notices = []
  const act = (operation, message) =>
    Promise.resolve()
      .then(operation)
      .then((doc) => {
        if (typeof message === 'function') notices.push(message(doc))
        return doc
      })
  harness.mount(client.PushCard, {
    item: pushItem(),
    targets: REAL_TARGETS,
    previewOpen: true,
    busy: false,
    switchingClient: false,
    scopeKey: 'agency/client_alpha::client_alpha',
    act,
  })
  await harness.settle(8)
  byTestId(harness.tree, 'target-select-DS-PUSH-BOSS').props.onChange({ target: { value: 'feishu_im' } })
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-final-DS-PUSH-BOSS').props.onClick()
  await harness.settle(10)
  const firstError = textOf(byTestId(harness.tree, 'push-action-error-DS-PUSH-BOSS'))
  assert.ok(firstError.includes('推送失败：'))
  assert.ok(firstError.includes('飞书应用令牌获取失败'))
  assert.equal(firstError.includes('本地服务暂时不可用'), false)
  assert.equal(firstError.includes('HTTP 200'), false)
  assert.equal(firstError.includes('feishu_token_transport_failed'), false)
  // Same precise mapping when the engine reports the safe code via `reason`.
  byTestId(harness.tree, 'push-confirm-open-DS-PUSH-BOSS').props.onClick()
  harness.rerender()
  byTestId(harness.tree, 'push-confirm-final-DS-PUSH-BOSS').props.onClick()
  await harness.settle(10)
  const secondError = textOf(byTestId(harness.tree, 'push-action-error-DS-PUSH-BOSS'))
  assert.ok(secondError.includes('推送失败：'))
  assert.ok(secondError.includes('飞书应用令牌获取失败'))
  assert.equal(secondError.includes('本地服务暂时不可用'), false)
  assert.equal(secondError.includes('HTTP 200'), false)
  assert.equal(secondError.includes('feishu_token_transport_failed'), false)
})

test('2C-4 unknown detail is never echoed raw and never reported as HTTP 200', () => {
  const harness = createHookHarness()
  const client = loadClient(null, harness.react)
  const label = client.sinkFailureLabel({ code: 'http_200', detail: 'arbitrary_secret_detail_xyz' })
  assert.equal(label.includes('arbitrary_secret_detail_xyz'), false)
  const text = client.errorText({ code: 'http_200', detail: 'arbitrary_secret_detail_xyz' })
  assert.equal(text.includes('arbitrary_secret_detail_xyz'), false)
  // Safe whitelisted detail wins over the generic http_200 code.
  assert.ok(client.errorText({ code: 'delivery_blocked', detail: 'wecom_ip_not_trusted' }).includes('企业可信 IP 未配置'))
})
