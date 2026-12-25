/**
 * Regressions for the local proxy response handling:
 * - valid answers larger than the old 524,288 B truncation limit stay intact
 * - answers above the hard safety ceiling fail loudly as response_too_large
 * - malformed / non-object business answers are not mislabelled identity_mismatch
 * - missing business identity fields still fail closed as identity_mismatch
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import http from 'node:http'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

import * as ops from '../lib/ops.js'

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
  const token = ['unit', 'test', 'credential'].join('-')
  const identityBase = {
    instance_id: 'inst-ops-test',
    workspace: 'self-hosted/ops-test',
    start_nonce: 'nonce-ops-test',
    pid: 43210,
  }
  const state = { port: 0 }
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
        const identity = Object.assign({}, identityBase, { port: state.port })
        const response = Object.assign({}, identity, {
          challenge: body.challenge,
          proof: ops.proofFor(token, identity, body.challenge),
        })
        const payload = Buffer.from(JSON.stringify(response), 'utf8')
        res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': payload.length })
        res.end(payload)
        return
      }
      const url = new URL(req.url, 'http://127.0.0.1')
      if (url.searchParams.get('badjson') === '1') {
        const payload = Buffer.from('not json at all', 'utf8')
        res.writeHead(200, { 'Content-Type': 'text/plain', 'Content-Length': payload.length })
        res.end(payload)
        return
      }
      if (url.searchParams.get('missing') === '1') {
        const payload = Buffer.from(JSON.stringify({ ok: true }), 'utf8')
        res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': payload.length })
        res.end(payload)
        return
      }
      if (url.searchParams.get('oversize') === '1') {
        const huge = {
          ok: true,
          instance_id: identityBase.instance_id,
          workspace: identityBase.workspace,
          filler: 'x'.repeat(ops.MAX_RESPONSE_BYTES + 64),
        }
        const payload = Buffer.from(JSON.stringify(huge), 'utf8')
        res.on('error', () => {})
        req.on('error', () => {})
        res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': payload.length })
        res.end(payload)
        return
      }
      const leads = []
      for (let index = 0; index < 400; index += 1) {
        leads.push({
          lead_code: 'DS-OPS-' + String(index).padStart(3, '0'),
          task_id: 'task-ops',
          state: 'pending_review',
          text: '合成线索摘要-' + index + '-' + '摘'.repeat(600),
        })
      }
      const payload = Buffer.from(
        JSON.stringify({
          ok: true,
          instance_id: identityBase.instance_id,
          workspace: identityBase.workspace,
          leads,
        }),
        'utf8',
      )
      res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': payload.length })
      res.end(payload)
    })
  })
  state.port = await listen(server)
  const dir = mkdtempSync(join(tmpdir(), 'deepsale-ops-test-'))
  const serviceFile = join(dir, 'service.json')
  const tokenFile = join(dir, 'instance.token')
  writeFileSync(
    serviceFile,
    JSON.stringify(Object.assign({}, identityBase, { port: state.port, client: 'ops-test', mode: 'self-hosted' })),
    'utf8',
  )
  writeFileSync(tokenFile, token, 'utf8')
  const env = {
    DEEPSALE_SERVICE_FILE: serviceFile,
    DEEPSALE_TOKEN_FILE: tokenFile,
    DEEPSALE_EXPECTED_WORKSPACE: identityBase.workspace,
    DEEPSALE_EXPECTED_CLIENT: 'ops-test',
  }
  return {
    env,
    port: state.port,
    async cleanup() {
      await closeServer(server)
      rmSync(dir, { recursive: true, force: true })
    },
  }
}

test('ops.call keeps valid business answers larger than the old 524,288 B truncation limit', async () => {
  const engine = await makeFakeEngine()
  try {
    const answer = await ops.call('/api/v1/leads?limit=500', { env: engine.env })
    assert.equal(answer.ok, true, JSON.stringify({ code: answer.code, detail: answer.detail }))
    assert.equal(answer.status, 200)
    assert.equal(answer.body.leads.length, 400)
    assert.equal(answer.body.leads[399].lead_code, 'DS-OPS-399')
    assert.ok(Buffer.byteLength(JSON.stringify(answer.body), 'utf8') > 524288)
    assert.equal(ops.lastTransport.socketReused, true)
  } finally {
    await engine.cleanup()
  }
})

test('ops.call fails loudly with response_too_large instead of truncating or blaming identity', async () => {
  const engine = await makeFakeEngine()
  try {
    const answer = await ops.call('/api/v1/leads?oversize=1', { env: engine.env })
    assert.equal(answer.ok, false)
    assert.equal(answer.status, 502)
    assert.equal(answer.code, 'response_too_large')
    assert.equal(answer.code === 'identity_mismatch', false)
  } finally {
    await engine.cleanup()
  }
})

test('ops.call reports invalid_engine_response for malformed answers and keeps identity_mismatch for missing identity fields', async () => {
  const engine = await makeFakeEngine()
  try {
    const badJson = await ops.call('/api/v1/status?badjson=1', { env: engine.env })
    assert.equal(badJson.ok, false)
    assert.equal(badJson.status, 502)
    assert.equal(badJson.code, 'invalid_engine_response')

    const missing = await ops.call('/api/v1/status?missing=1', { env: engine.env })
    assert.equal(missing.ok, false)
    assert.equal(missing.status, 502)
    assert.equal(missing.code, 'identity_mismatch')
  } finally {
    await engine.cleanup()
  }
})

test('ops.exports a generous bounded response ceiling', () => {
  assert.ok(Number.isInteger(ops.MAX_RESPONSE_BYTES))
  assert.ok(ops.MAX_RESPONSE_BYTES >= 8 * 1024 * 1024)
})
