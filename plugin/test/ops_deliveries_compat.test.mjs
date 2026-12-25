/**
 * Coverage for the live preview engine compatibility layer in ops.js:
 * - legacy /deliveries items (text/quote/preview only) are joined read-only
 *   with /leads?limit=500 rich fields by lead_code (lead_id fallback)
 * - raw text/quote never becomes title or summary
 * - new-shape /deliveries responses do not trigger a second /leads request
 * - failed or partial joins keep the original response and mark degradation
 * - an old engine ignoring scope=ran still returns a valid, enriched answer
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import * as ops from '../lib/ops.js'

const TOKEN = ['unit', 'test', 'credential'].join('-')
const IDENTITY = {
  instance_id: 'inst-delivery-compat',
  workspace: 'self-hosted/delivery-compat',
  start_nonce: 'nonce-delivery-compat',
  pid: 43211,
}
const RAW = 'RAW-HEAD24-BODY-SHOULD-NEVER-BECOME-TITLE-OR-SUMMARY-' + 'x'.repeat(80)

function listen(server) {
  return new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => resolve(server.address().port))
  })
}

function closeServer(server) {
  return new Promise((resolve) => server.close(() => resolve()))
}

async function makeFakeEngine() {
  const state = {
    port: 0,
    deliveries: { ok: true, items: [], targets: [] },
    leads: [],
    leadsStatus: 200,
    leadsError: null,
    requests: [],
  }
  const send = (res, status, payload) => {
    const data = Buffer.from(JSON.stringify(payload), 'utf8')
    res.writeHead(status, { 'Content-Type': 'application/json', 'Content-Length': data.length })
    res.end(data)
  }
  const server = http.createServer((req, res) => {
    const chunks = []
    req.on('data', (chunk) => chunks.push(chunk))
    req.on('end', () => {
      let body = {}
      try {
        body = JSON.parse(Buffer.concat(chunks).toString('utf8') || '{}')
      } catch (error) {
        body = {}
      }
      if (req.url === '/challenge' && req.method === 'POST') {
        const identity = { ...IDENTITY, port: state.port }
        return send(res, 200, {
          ...identity,
          challenge: body.challenge,
          proof: ops.proofFor(TOKEN, identity, body.challenge),
        })
      }
      state.requests.push({ method: req.method, url: req.url })
      const identity = { instance_id: IDENTITY.instance_id, workspace: IDENTITY.workspace }
      const url = new URL(req.url, 'http://127.0.0.1')
      if (url.pathname === '/api/v1/deliveries' && req.method === 'GET') {
        return send(res, 200, Object.assign({}, identity, state.deliveries))
      }
      if (url.pathname === '/api/v1/leads' && req.method === 'GET') {
        if (state.leadsStatus !== 200 || state.leadsError) {
          return send(
            res,
            state.leadsStatus === 200 ? 500 : state.leadsStatus,
            Object.assign({}, identity, {
              ok: false,
              error: state.leadsError || 'engine_error',
              detail: 'leads lookup unavailable',
            }),
          )
        }
        return send(res, 200, Object.assign({}, identity, { ok: true, leads: state.leads }))
      }
      return send(res, 404, Object.assign({}, identity, { ok: false, error: 'not_found' }))
    })
  })
  state.port = await listen(server)
  const dir = mkdtempSync(join(tmpdir(), 'deepsale-delivery-compat-'))
  const serviceFile = join(dir, 'service.json')
  const tokenFile = join(dir, 'instance.token')
  writeFileSync(
    serviceFile,
    JSON.stringify({ ...IDENTITY, port: state.port, client: 'delivery-compat', mode: 'self-hosted' }),
    'utf8',
  )
  writeFileSync(tokenFile, TOKEN, 'utf8')
  const env = {
    DEEPSALE_SERVICE_FILE: serviceFile,
    DEEPSALE_TOKEN_FILE: tokenFile,
    DEEPSALE_EXPECTED_WORKSPACE: IDENTITY.workspace,
    DEEPSALE_EXPECTED_CLIENT: 'delivery-compat',
  }
  return {
    env,
    state,
    async cleanup() {
      await closeServer(server)
      rmSync(dir, { recursive: true, force: true })
    },
  }
}

function legacyItem(overrides = {}) {
  return {
    lead_code: 'DS-LEGACY-1',
    lead_id: 101,
    status: 'awaiting_authorize',
    task_id: 'task-legacy',
    batch_id: 'batch-legacy',
    content_revision: 'rev-legacy-1',
    platform: 'xiaohongshu',
    author_display: '合成作者',
    text: RAW,
    quote: RAW,
    preview: { text: RAW, quote: RAW },
    target: '',
    simulated: true,
    real_outbound: false,
    can_authorize: true,
    can_execute: false,
    can_cancel: true,
    ...overrides,
  }
}

test('legacy /deliveries is joined read-only with /leads truth; raw text is never title or summary', async () => {
  const engine = await makeFakeEngine()
  try {
    engine.state.deliveries = {
      ok: true,
      items: [
        legacyItem(),
        legacyItem({
          lead_code: 'DS-LEGACY-2',
          lead_id: 102,
          content_revision: 'rev-legacy-2',
          text: RAW + '-2',
          quote: RAW + '-2',
        }),
      ],
      deliveries: [
        legacyItem(),
        legacyItem({
          lead_code: 'DS-LEGACY-2',
          lead_id: 102,
          content_revision: 'rev-legacy-2',
          text: RAW + '-2',
          quote: RAW + '-2',
        }),
      ],
      targets: [{ id: 'simulated_local', label: '本地模拟出口' }],
    }
    engine.state.leads = [
      {
        lead_code: 'DS-LEGACY-1',
        lead_id: 101,
        task_id: 'task-legacy',
        title: '真实标题一',
        summary: '真实单行摘要一',
        analysis: { reason: '分析理由', evidence_quote: '证据句一' },
        extended: { title: '扩展标题一', summary: '扩展摘要一' },
        claims: { claims: [{ quote: '主张引文' }] },
        created_at: '2026-12-20 08:00:00',
        pack: { name: 'travel', version: '1.0.0' },
        pack_name: 'travel',
        pack_version: '1.0.0',
        text: RAW,
      },
      {
        lead_code: 'DS-LEGACY-2',
        lead_id: 102,
        task_id: 'task-legacy',
        title: '',
        analysis: { evidence_quote: '证据句二' },
        extended: { title: '扩展标题二' },
        claims: { claims: [] },
        created_at: '2026-12-21 09:30:00',
        pack: null,
        pack_name: 'design',
        pack_version: '2.0.0',
        text: RAW + '-2',
      },
    ]

    const answer = await ops.call('/api/v1/deliveries?scope=ran', { env: engine.env })
    assert.equal(answer.ok, true, JSON.stringify({ code: answer.code, detail: answer.detail }))
    assert.equal(answer.status, 200)
    assert.equal(answer.body.items.length, 2)
    const [first, second] = answer.body.items
    assert.equal(first.title, '真实标题一')
    assert.equal(first.summary, '真实单行摘要一')
    assert.equal(first.analysis.reason, '分析理由')
    assert.equal(first.extended.title, '扩展标题一')
    assert.equal(first.claims.claims[0].quote, '主张引文')
    assert.equal(first.created_at, '2026-12-20 08:00:00')
    assert.deepEqual(first.pack, { name: 'travel', version: '1.0.0' })
    assert.equal(first.pack_name, 'travel')
    assert.equal(first.pack_version, '1.0.0')
    // Raw body/quote remain untouched and are never copied into display fields.
    assert.equal(first.text, RAW)
    assert.equal(first.quote, RAW)
    assert.equal(first.title.includes(RAW.slice(0, 24)), false)
    assert.equal(first.summary.includes(RAW.slice(0, 24)), false)

    assert.equal(second.title, '扩展标题二')
    assert.equal(second.summary, '证据句二')
    assert.equal(second.created_at, '2026-12-21 09:30:00')
    assert.deepEqual(second.pack, { name: 'design', version: '2.0.0' })
    assert.equal(second.pack_name, 'design')
    assert.equal(second.pack_version, '2.0.0')
    assert.equal(second.title.includes(RAW.slice(0, 24)), false)
    assert.equal(second.summary.includes(RAW.slice(0, 24)), false)
    assert.equal(second.display_degraded, undefined)
    // The engine mirrors items under `deliveries`; the proxy keeps both views joined.
    assert.deepEqual(answer.body.deliveries, answer.body.items)

    assert.deepEqual(answer.body.delivery_join, {
      applied: true,
      source: '/api/v1/leads?limit=500',
      enriched: 2,
      unmatched: 0,
      degraded: false,
    })
    // Old engine ignores scope=ran: still a valid 200 answer, one read-only leads join.
    assert.deepEqual(engine.state.requests, [
      { method: 'GET', url: '/api/v1/deliveries?scope=ran' },
      { method: 'GET', url: '/api/v1/leads?limit=500' },
    ])
    assert.equal(engine.state.requests.every((entry) => entry.method === 'GET'), true)
  } finally {
    await engine.cleanup()
  }
})

test('legacy /deliveries join failure or missing lead keeps original items with an explicit degrade marker', async () => {
  const engine = await makeFakeEngine()
  try {
    engine.state.deliveries = { ok: true, items: [legacyItem()], targets: [] }
    engine.state.leadsStatus = 500
    engine.state.leadsError = 'engine_error'
    const failed = await ops.call('/api/v1/deliveries', { env: engine.env })
    assert.equal(failed.ok, true)
    assert.equal(failed.status, 200)
    assert.equal(failed.body.items.length, 1)
    assert.equal(failed.body.items[0].text, RAW)
    assert.equal('title' in failed.body.items[0], false)
    assert.equal('summary' in failed.body.items[0], false)
    assert.deepEqual(failed.body.delivery_join, {
      applied: false,
      source: '/api/v1/leads?limit=500',
      degraded: true,
      reason: 'leads_fetch_failed',
      code: 'engine_error',
    })

    engine.state.leadsStatus = 200
    engine.state.leadsError = null
    engine.state.leads = [{ lead_code: 'DS-OTHER', lead_id: 999, title: '别的线索' }]
    engine.state.requests.length = 0
    const missing = await ops.call('/api/v1/deliveries', { env: engine.env })
    assert.equal(missing.ok, true)
    assert.equal(missing.status, 200)
    const item = missing.body.items[0]
    assert.equal(item.text, RAW)
    assert.equal('title' in item, false)
    assert.equal('summary' in item, false)
    assert.equal(item.display_degraded, true)
    assert.deepEqual(missing.body.delivery_join, {
      applied: true,
      source: '/api/v1/leads?limit=500',
      enriched: 0,
      unmatched: 1,
      degraded: true,
    })
    assert.equal(engine.state.requests.every((entry) => entry.method === 'GET'), true)
  } finally {
    await engine.cleanup()
  }
})

test('new-shape /deliveries never triggers a second /leads request', async () => {
  const engine = await makeFakeEngine()
  try {
    const item = {
      lead_code: 'DS-NEW-1',
      lead_id: 201,
      status: 'awaiting_authorize',
      title: '新形状标题',
      summary: '新形状摘要',
      analysis: { reason: '新形状理由' },
      extended: { title: '新形状标题' },
      claims: { claims: [] },
      created_at: '2026-12-22 10:00:00',
      pack: { name: 'aivideo', version: '1.0.0' },
      pack_name: 'aivideo',
      pack_version: '1.0.0',
      text: RAW,
      quote: RAW,
      preview: { text: RAW },
      target: '',
      simulated: true,
      real_outbound: false,
      can_authorize: true,
    }
    const bareButNewShape = {
      lead_code: 'DS-NEW-2',
      lead_id: 202,
      status: 'awaiting_authorize',
      title: '',
      summary: '',
      analysis: {},
      extended: {},
      claims: { claims: [] },
      created_at: '',
      pack: null,
      pack_name: null,
      pack_version: null,
      text: RAW,
      quote: RAW,
      preview: { text: RAW },
      target: '',
      simulated: true,
      real_outbound: false,
      can_authorize: true,
    }
    engine.state.deliveries = { ok: true, items: [item, bareButNewShape], targets: [] }
    engine.state.leads = []
    const answer = await ops.call('/api/v1/deliveries?scope=ran', { env: engine.env })
    assert.equal(answer.ok, true)
    assert.equal(answer.status, 200)
    assert.deepEqual(engine.state.requests, [{ method: 'GET', url: '/api/v1/deliveries?scope=ran' }])
    assert.equal('delivery_join' in answer.body, false)
    assert.equal(answer.body.items[0].title, '新形状标题')
    assert.equal(answer.body.items[0].summary, '新形状摘要')
    assert.equal(answer.body.items[1].title, '')
    assert.equal(answer.body.items[1].summary, '')
    assert.equal(answer.body.items[0].text, RAW)
    assert.equal(answer.body.items[1].text, RAW)
  } finally {
    await engine.cleanup()
  }
})
