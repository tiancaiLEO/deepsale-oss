/**
 * The plugin's Node half: one same-origin proxy and one read-only command.
 *
 * It starts nothing, owns no port and holds no credential of its own. Every
 * request it forwards goes through ``ops``, which resolves this workspace's
 * engine from explicit isolation configuration, proves the peer's identity on
 * one kept-alive connection, and only then sends the instance credential. The
 * proxy refuses anything that is not a ``/api/v1/*`` console route, so the
 * private routes (/shutdown and friends) are unreachable from the browser.
 */

import * as ops from './ops.js'
import { registerCommand, COMMAND_NAME } from './agent.js'

export const name = 'deepsale'
export const inject = ['webServer', 'commands']

export const ROUTE_PREFIX = '/deepsale'
export const PLUGIN_VERSION = '0.1.0'
const MAX_PROXY_BODY = 65536
// PATCH/DELETE are only ever forwarded to one explicitly approved schedule rule
// route; every other path is refused before ops is consulted.
const SCHEDULE_WRITE_PATH = /^\/api\/v1\/schedules\/[A-Za-z0-9][A-Za-z0-9._:-]{0,96}$/

function sendJson(res, status, payload) {
  const data = Buffer.from(JSON.stringify(payload), 'utf8')
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('Content-Length', String(data.length))
  res.end(data)
}

function readBody(req) {
  return new Promise((resolve) => {
    const chunks = []
    let size = 0
    req.on('data', (chunk) => {
      size += chunk.length
      if (size <= MAX_PROXY_BODY) chunks.push(chunk)
    })
    req.on('end', () => {
      if (size > MAX_PROXY_BODY) return resolve({ error: 'body_too_large' })
      const text = Buffer.concat(chunks).toString('utf8')
      if (!text) return resolve({ value: {} })
      try {
        const value = JSON.parse(text)
        if (typeof value !== 'object' || value === null || Array.isArray(value)) {
          return resolve({ error: 'body_must_be_an_object' })
        }
        return resolve({ value })
      } catch (error) {
        return resolve({ error: 'body_not_json' })
      }
    })
    req.on('error', () => resolve({ error: 'body_unreadable' }))
  })
}

function headerValues(headers, name) {
  if (!headers) return []
  const raw = headers[name]
  if (raw === undefined || raw === null) return []
  return Array.isArray(raw) ? raw : [raw]
}

function identityHeaderMismatch(req, target) {
  if (!target || !target.ok) return null
  const checks = [
    ['x-workspace', target.workspace, 'workspace_mismatch'],
    ['x-deepsale-workspace', target.workspace, 'workspace_mismatch'],
    ['x-client', target.client, 'client_mismatch'],
    ['x-deepsale-client', target.client, 'client_mismatch'],
  ]
  for (const [name, expected, code] of checks) {
    for (const value of headerValues(req.headers, name)) {
      const text = String(value)
      if (!text.trim()) continue
      if (text !== expected) return { code, detail: text }
    }
  }
  return null
}

/**
 * Build the prefix handler for ``/deepsale``.
 * @param {object} [deps] injected ops for tests; defaults to the real module
 * @returns {(req, res) => Promise<void>}
 */
export function createProxyHandler(deps = {}) {
  const client = deps.ops || ops
  return async function handler(req, res) {
    let url
    try {
      url = new URL(req.url || '/', 'http://127.0.0.1')
    } catch (error) {
      return sendJson(res, 400, { ok: false, error: 'bad_url' })
    }
    const pathname = url.pathname
    if (pathname === ROUTE_PREFIX + '/plugin') {
      // Plugin self-description only: no engine call, no credential, no token.
      const target = client.resolveConnection(deps.env)
      return sendJson(res, 200, {
        ok: true,
        plugin: {
          name,
          version: PLUGIN_VERSION,
          route: ROUTE_PREFIX,
          command: { name: COMMAND_NAME, registered: registeredCommands > 0 },
        },
        engine: target.ok
          ? { configured: true, workspace: target.workspace, client: target.client, mode: target.mode, instance_id: target.instanceId }
          : { configured: false, code: target.code },
      })
    }
    if (!pathname.startsWith(ROUTE_PREFIX + '/api/')) {
      return sendJson(res, 404, { ok: false, error: 'unknown_path' })
    }
    const forwarded = pathname.slice(ROUTE_PREFIX.length) + (url.search || '')
    if (req.method !== 'GET' && req.method !== 'POST' && req.method !== 'PATCH' && req.method !== 'DELETE') {
      return sendJson(res, 405, { ok: false, error: 'method_not_allowed' })
    }
    if (forwarded === '/api/v1/shutdown' || forwarded.startsWith('/api/v1/shutdown?') || !forwarded.startsWith('/api/v1/')) {
      return sendJson(res, 403, { ok: false, error: 'route_not_allowed' })
    }
    const apiPath = pathname.slice(ROUTE_PREFIX.length)
    if ((req.method === 'PATCH' || req.method === 'DELETE') && !SCHEDULE_WRITE_PATH.test(apiPath)) {
      return sendJson(res, 403, { ok: false, error: 'route_not_allowed' })
    }
    const target = typeof client.resolveConnection === 'function' ? client.resolveConnection(deps.env) : null
    const mismatch = identityHeaderMismatch(req, target)
    if (mismatch) return sendJson(res, 403, { ok: false, error: mismatch.code, detail: mismatch.detail })
    let body
    if (req.method === 'POST' || req.method === 'PATCH') {
      const read = await readBody(req)
      if (read.error) return sendJson(res, 400, { ok: false, error: read.error })
      body = read.value
    }
    let answer
    try {
      answer = await client.call(forwarded, { method: req.method, body, env: deps.env })
    } catch (error) {
      return sendJson(res, 502, {
        ok: false,
        error: 'engine_unreachable',
        detail: String((error && error.message) || error),
      })
    }
    if (!answer.ok) {
      return sendJson(res, answer.status, { ok: false, error: answer.code, detail: answer.detail || '' })
    }
    return sendJson(res, 200, answer.body)
  }
}

/** How many contexts have the command registered; surfaced by /deepsale/plugin. */
let registeredCommands = 0

/**
 * Apply the plugin: register the command and the proxy prefix.
 * @param {object} ctx a Cordis context; absent services are skipped, not fatal
 */
export function apply(ctx) {
  const disposers = []
  let routeState = 'route=skipped'
  let commandState = 'command=skipped'
  const commandDisposer = registerCommand(ctx)
  if (typeof commandDisposer === 'function') {
    registeredCommands += 1
    commandState = 'command=/' + COMMAND_NAME
    disposers.push(() => {
      registeredCommands = Math.max(0, registeredCommands - 1)
      commandDisposer()
    })
  }
  if (ctx && ctx.webServer && typeof ctx.webServer.register === 'function') {
    try {
      const dispose = ctx.webServer.register({
        kind: 'prefix',
        path: ROUTE_PREFIX,
        handler: createProxyHandler(),
      })
      if (typeof dispose === 'function') disposers.push(dispose)
      routeState = 'route=' + ROUTE_PREFIX
    } catch (error) {
      // A reload can hand the same context a route that already exists; the
      // existing registration stays in place and this pass owns nothing.
      routeState = 'route=existing'
    }
  }
  if (ctx && typeof ctx.effect === 'function') {
    ctx.effect(() => () => {
      for (const dispose of disposers.reverse()) {
        try {
          dispose()
        } catch (error) {
          // A disposal failure must not break the host's teardown.
        }
      }
    })
  }
  // Activation evidence for the host proof; the credential is never printed.
  console.log('[deepsale] plugin active ' + routeState + ' ' + commandState)
}
