/**
 * The one connection this plugin may talk to: this workspace's own engine.
 *
 * The target comes only from explicit isolation configuration:
 *
 *   DEEPSALE_WORKSPACE_DIR   an isolated workspace directory holding
 *                            run/service.json and run/instance.token
 *                            (or service.json / instance.token at its root)
 *   DEEPSALE_SERVICE_FILE    the exact service.json to read
 *   DEEPSALE_TOKEN_FILE      the exact instance.token beside it
 *
 * Optional expectations, compared before anything is sent:
 *
 *   DEEPSALE_EXPECTED_WORKSPACE   e.g. agency/example-client
 *   DEEPSALE_EXPECTED_CLIENT      e.g. example-client
 *
 * There is no default, no fallback and no discovery: without explicit
 * configuration this module answers ``workspace_unconfigured`` and makes zero
 * network calls. Port 8520 and every non-loopback address are refused with
 * ``forbidden_port`` before a socket exists, because this plugin must never
 * reach a host's other, private installation.
 *
 * A credential is only ever sent after the peer has proved, on the same
 * keep-alive connection, that it is this exact start of this exact workspace:
 * it must echo a fresh random challenge and an HMAC-SHA256 over the full
 * identity. A healthy-looking peer that answers ``{"ok": true}`` therefore
 * receives the challenge probe and nothing else.
 */

import http from 'node:http'
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const LOOPBACK = '127.0.0.1'
const RESERVED_PORT = 8520
const PROOF_DOMAIN = 'deepsale-b1-proof-v1'
const SERVICE_NAME = 'service.json'
const TOKEN_NAME = 'instance.token'
// A real workspace with hundreds of leads can exceed a few hundred KB. Keep a
// generous hard ceiling so large-but-valid answers are delivered whole, while
// anything above it fails loudly instead of being truncated into broken JSON.
export const MAX_RESPONSE_BYTES = 16 * 1024 * 1024
const GET_ROUTES = [
  /^\/api\/v1\/status(?:\?|$)/,
  /^\/api\/v1\/funnel(?:\?|$)/,
  /^\/api\/v1\/batches(?:\?|$)/,
  /^\/api\/v1\/leads(?:\?|$)/,
  /^\/api\/v1\/packs(?:\?|$)/,
  /^\/api\/v1\/packs\/[A-Za-z0-9][A-Za-z0-9._-]{0,63}\/(?:preferences|suggestions)(?:\?|$)/,
  /^\/api\/v1\/workspace(?:\?|$)/,
  /^\/api\/v1\/readiness(?:\?|$)/,
  /^\/api\/v1\/query-plan(?:\?|$)/,
  /^\/api\/v1\/runs(?:\?|$)/,
  /^\/api\/v1\/runs\/run-[0-9a-f]{6,32}(?:\?|$)/,
  /^\/api\/v1\/rejudge\/queue(?:\?|$)/,
  /^\/api\/v1\/deliveries(?:\?|$)/,
  /^\/api\/v1\/leads\/[^/]+\/copy(?:\?|$)/,
  /^\/api\/v1\/settings\/sinks(?:\?|$)/,
  /^\/api\/v1\/sinks\/feishu\/chats(?:\?|$)/,
  /^\/api\/v1\/schedules(?:\?|$)/,
]
const POST_ROUTES = [
  /^\/api\/v1\/batches\/run$/,
  /^\/api\/v1\/export$/,
  /^\/api\/v1\/leads\/[^/]+\/review$/,
  /^\/api\/v1\/runs$/,
  /^\/api\/v1\/runs\/run-[0-9a-f]{6,32}\/stop$/,
  /^\/api\/v1\/rejudge\/run$/,
  /^\/api\/v1\/deliveries\/authorize$/,
  /^\/api\/v1\/deliveries\/[A-Za-z0-9][A-Za-z0-9._:-]{0,96}\/(?:execute|cancel|feedback)$/,
  /^\/api\/v1\/packs\/[A-Za-z0-9][A-Za-z0-9._-]{0,63}\/preferences(?:\?|$)/,
  /^\/api\/v1\/packs\/[A-Za-z0-9][A-Za-z0-9._-]{0,63}\/suggestions\/confirm(?:\?|$)/,
  /^\/api\/v1\/risk\/resume$/,
  /^\/api\/v1\/settings\/test-llm$/,
  /^\/api\/v1\/settings\/sources$/,
  /^\/api\/v1\/leads\/[^/]+\/verify$/,
  /^\/api\/v1\/leads\/[^/]+\/copy$/,
  /^\/api\/v1\/settings\/sinks$/,
  /^\/api\/v1\/sinks\/feishu\/ws$/,
  /^\/api\/v1\/sinks\/test$/,
  /^\/api\/v1\/schedules$/,
  /^\/api\/v1\/schedules\/[A-Za-z0-9][A-Za-z0-9._:-]{0,96}$/,
  /^\/api\/v1\/schedules\/[A-Za-z0-9][A-Za-z0-9._:-]{0,96}\/trigger$/,
]
const PATCH_ROUTES = [
  /^\/api\/v1\/schedules\/[A-Za-z0-9][A-Za-z0-9._:-]{0,96}$/,
]
const DELETE_ROUTES = [
  /^\/api\/v1\/schedules\/[A-Za-z0-9][A-Za-z0-9._:-]{0,96}$/,
]
const ROUTES_BY_METHOD = {
  GET: GET_ROUTES,
  POST: POST_ROUTES,
  PATCH: PATCH_ROUTES,
  DELETE: DELETE_ROUTES,
}
const PROOF = /^[0-9a-f]{64}$/

/** The most recent transport facts, for tests and diagnostics only. */
export let lastTransport = null

function failure(status, code, detail = '') {
  return { ok: false, status, code, detail: String(detail || '') }
}

function isRecord(value) {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function readJsonFile(path) {
  try {
    return { value: JSON.parse(readFileSync(path, 'utf8')) }
  } catch (error) {
    return { error: error && error.code ? error.code : 'unreadable' }
  }
}

function readTextFile(path) {
  try {
    return readFileSync(path, 'utf8').trim()
  } catch (error) {
    return ''
  }
}

function pickService(workspaceDir) {
  const nested = join(workspaceDir, 'run', SERVICE_NAME)
  const direct = join(workspaceDir, SERVICE_NAME)
  const nestedToken = join(workspaceDir, 'run', TOKEN_NAME)
  const directToken = join(workspaceDir, TOKEN_NAME)
  const nestedRecord = readJsonFile(nested)
  if (!nestedRecord.error && isRecord(nestedRecord.value)) {
    return { serviceFile: nested, record: nestedRecord.value, tokenFile: nestedToken }
  }
  const directRecord = readJsonFile(direct)
  if (!directRecord.error && isRecord(directRecord.value)) {
    return { serviceFile: direct, record: directRecord.value, tokenFile: directToken }
  }
  return { serviceFile: nested, record: null, tokenFile: nestedToken }
}

/**
 * Resolve the only target this plugin may use. Never touches the network.
 * @param {Record<string, string | undefined> | undefined} env
 * @returns {object} a ready target, or a structured failure
 */
export function resolveConnection(env) {
  const known = env === undefined ? process.env : env
  const workspaceDir = known.DEEPSALE_WORKSPACE_DIR || ''
  const explicitService = known.DEEPSALE_SERVICE_FILE || ''
  const explicitToken = known.DEEPSALE_TOKEN_FILE || ''
  if (!workspaceDir && !(explicitService && explicitToken)) {
    return failure(503, 'workspace_unconfigured', 'set DEEPSALE_WORKSPACE_DIR or DEEPSALE_SERVICE_FILE and DEEPSALE_TOKEN_FILE')
  }
  let serviceFile = explicitService
  let tokenFile = explicitToken
  let record = null
  if (serviceFile && tokenFile) {
    const read = readJsonFile(serviceFile)
    if (read.error || !isRecord(read.value)) {
      return failure(503, 'workspace_unconfigured', 'service file ' + (read.error || 'is not an object'))
    }
    record = read.value
  } else {
    const picked = pickService(workspaceDir)
    serviceFile = picked.serviceFile
    tokenFile = picked.tokenFile
    record = picked.record
    if (!record) return failure(503, 'workspace_unconfigured', 'no service file under the configured workspace')
  }
  const host = typeof record.host === 'string' && record.host ? record.host : LOOPBACK
  const port = Number(record.port)
  if (host !== LOOPBACK || !Number.isInteger(port) || port < 1 || port > 65535) {
    return failure(503, 'forbidden_port', 'target must be one loopback port')
  }
  if (port === RESERVED_PORT) {
    return failure(503, 'forbidden_port', 'port ' + RESERVED_PORT + ' is reserved for the private installation')
  }
  const expectedWorkspace = known.DEEPSALE_EXPECTED_WORKSPACE || ''
  if (expectedWorkspace && record.workspace !== expectedWorkspace) {
    return failure(502, 'identity_mismatch', 'workspace ' + String(record.workspace) + ' is not ' + expectedWorkspace)
  }
  const expectedClient = known.DEEPSALE_EXPECTED_CLIENT || ''
  if (expectedClient && record.client !== expectedClient) {
    return failure(502, 'identity_mismatch', 'client ' + String(record.client) + ' is not ' + expectedClient)
  }
  for (const field of ['instance_id', 'workspace', 'start_nonce']) {
    if (typeof record[field] !== 'string' || !record[field]) {
      return failure(502, 'identity_mismatch', 'service file is missing ' + field)
    }
  }
  if (!String(tokenFile)) return failure(503, 'workspace_unconfigured', 'token file is not configured')
  const credential = readTextFile(tokenFile)
  if (!credential || credential.length < 16) {
    return failure(503, 'workspace_unconfigured', 'token file is missing or too short')
  }
  return {
    ok: true,
    host,
    port,
    serviceFile,
    tokenFile,
    credential,
    instanceId: record.instance_id,
    workspace: record.workspace,
    client: record.client,
    mode: record.mode,
    startNonce: record.start_nonce,
    pid: record.pid,
    expectedWorkspace,
    expectedClient,
  }
}

export function proofFor(credential, identity, challenge) {
  const message = [PROOF_DOMAIN, identity.instance_id, identity.workspace, identity.start_nonce, String(identity.pid), String(identity.port), challenge].join('|')
  return createHmac('sha256', String(credential)).update(message, 'utf8').digest('hex')
}

function requestOn(agent, target, method, path, payload, credential) {
  return new Promise((resolve) => {
    const body = payload === undefined ? null : Buffer.from(JSON.stringify(payload), 'utf8')
    const headers = {}
    if (body) headers['Content-Type'] = 'application/json'
    headers['Content-Length'] = body ? body.length : 0
    if (credential !== undefined) headers['X-Instance-Token'] = credential
    const request = http.request(
      { host: target.host, port: target.port, method, path, agent, headers },
      (response) => {
        const chunks = []
        let size = 0
        let settled = false
        const finish = (value) => {
          if (settled) return
          settled = true
          resolve(value)
        }
        response.on('data', (chunk) => {
          if (settled) return
          size += chunk.length
          if (size > MAX_RESPONSE_BYTES) {
            response.destroy()
            request.destroy()
            finish({
              status: response.statusCode || 0,
              json: null,
              text: '',
              socket: request.socket,
              connectionClose: true,
              tooLarge: true,
              size,
            })
            return
          }
          chunks.push(chunk)
        })
        response.on('end', () => {
          const text = Buffer.concat(chunks).toString('utf8')
          let json = null
          try {
            json = JSON.parse(text)
          } catch (error) {
            json = null
          }
          const connection = String(response.headers.connection || '').toLowerCase()
          const connectionClose =
            connection.split(',').map((value) => value.trim()).includes('close') ||
            response.shouldKeepAlive === false
          finish({ status: response.statusCode || 0, json, text, socket: request.socket, connectionClose })
        })
        response.on('error', (error) => {
          finish({ status: 0, json: null, text: '', socket: request.socket, error })
        })
      },
    )
    // Real judge calls may wait on the configured model deadline (default 60s);
    // keep the local proxy above that so a slow call does not look like a
    // failure and invite a duplicate manual submission.
    request.setTimeout(180000, () => request.destroy(new Error('timeout')))
    request.on('error', (error) => resolve({ status: 0, json: null, text: '', socket: request.socket, error }))
    if (body) request.write(body)
    request.end()
  })
}

function proofMatches(expected, provided) {
  if (typeof expected !== 'string' || typeof provided !== 'string') return false
  const left = Buffer.from(expected, 'utf8')
  const right = Buffer.from(provided, 'utf8')
  if (left.length !== right.length) return false
  return timingSafeEqual(left, right)
}

const DELIVERIES_PATH = /^\/api\/v1\/deliveries(?:\?|$)/
const DELIVERY_JOIN_SOURCE = '/api/v1/leads?limit=500'

function hasOwn(value, key) {
  return Object.prototype.hasOwnProperty.call(value, key)
}

function deliveryItemIsLegacy(item) {
  return isRecord(item) && (!hasOwn(item, 'extended') || !hasOwn(item, 'title'))
}

function deliveriesNeedJoin(body) {
  return isRecord(body) && Array.isArray(body.items) && body.items.some(deliveryItemIsLegacy)
}

function textField(value) {
  return typeof value === 'string' && value.trim() ? value.trim() : ''
}

function firstTextField(first, second) {
  return textField(first) || textField(second)
}

/**
 * Display summary built only from evidence/analysis/extended fields. Raw post
 * text and quote are deliberately never consulted here, so a legacy delivery
 * row can never turn its body into a title or summary.
 */
function deliverySummaryFromLead(lead) {
  if (!isRecord(lead)) return ''
  const direct = textField(lead.summary)
  if (direct) return direct
  const analysis = isRecord(lead.analysis) ? lead.analysis : {}
  for (const key of ['reason', 'evidence_quote']) {
    const value = textField(analysis[key])
    if (value) return value
  }
  const claimsRoot = isRecord(lead.claims) ? lead.claims : {}
  const claims = Array.isArray(claimsRoot.claims)
    ? claimsRoot.claims
    : Array.isArray(lead.claims)
      ? lead.claims
      : []
  for (const claim of claims) {
    if (!isRecord(claim)) continue
    for (const key of ['quote', 'value']) {
      const value = textField(claim[key])
      if (value) return value
    }
  }
  const extended = isRecord(lead.extended) ? lead.extended : {}
  for (const key of ['summary', 'desc', 'description']) {
    const value = textField(extended[key])
    if (value) return value
  }
  return ''
}

function deliveryTitleFromLead(lead) {
  if (!isRecord(lead)) return ''
  const direct = textField(lead.title)
  if (direct) return direct
  const extended = isRecord(lead.extended) ? lead.extended : {}
  return textField(extended.title)
}

function packOfLead(lead) {
  if (!isRecord(lead)) return null
  if (isRecord(lead.pack) && textField(lead.pack.name)) {
    return {
      name: textField(lead.pack.name),
      version: textField(lead.pack.version),
    }
  }
  if (typeof lead.pack === 'string' && lead.pack.trim()) {
    const parts = lead.pack.trim().split('@')
    return { name: parts[0] || '', version: parts[1] || '' }
  }
  const name = textField(lead.pack_name)
  return name ? { name, version: textField(lead.pack_version) } : null
}

function mergeLegacyDeliveryItem(item, lead) {
  if (!isRecord(lead)) {
    // Keep the original legacy item byte-for-byte and mark the honest degrade;
    // never invent title/summary from text/quote.
    return Object.assign({}, item, { display_degraded: true })
  }
  const itemAnalysis = isRecord(item.analysis) ? item.analysis : {}
  const leadAnalysis = isRecord(lead.analysis) ? lead.analysis : {}
  const itemExtended = isRecord(item.extended) ? item.extended : {}
  const leadExtended = isRecord(lead.extended) ? lead.extended : {}
  const itemClaims = isRecord(item.claims) ? item.claims : {}
  const leadClaims = isRecord(lead.claims)
    ? lead.claims
    : Array.isArray(lead.claims)
      ? { claims: lead.claims }
      : {}
  const itemPack =
    isRecord(item.pack) && textField(item.pack.name)
      ? { name: textField(item.pack.name), version: textField(item.pack.version) }
      : null
  const leadPack = packOfLead(lead)
  const pack = itemPack || leadPack
  return Object.assign({}, item, {
    title: firstTextField(item.title, deliveryTitleFromLead(lead)),
    summary: firstTextField(item.summary, deliverySummaryFromLead(lead)),
    analysis: Object.assign({}, leadAnalysis, itemAnalysis),
    extended: Object.keys(itemExtended).length
      ? Object.assign({}, leadExtended, itemExtended)
      : leadExtended,
    claims: Object.keys(itemClaims).length
      ? Object.assign({}, leadClaims, itemClaims)
      : leadClaims,
    created_at: firstTextField(
      item.created_at,
      firstTextField(lead.created_at, textField(item.delivered_at)),
    ),
    pack: pack,
    pack_name: firstTextField(item.pack_name, pack ? pack.name : '') || null,
    pack_version: firstTextField(item.pack_version, pack ? pack.version : '') || null,
  })
}

/**
 * Backward compatibility for the live preview engine, which still serves the
 * legacy `/api/v1/deliveries` item shape (text/quote/preview only). When the
 * upstream answer lacks title/extended, make one extra read-only GET
 * `/api/v1/leads?limit=500` on the same verified connection policy and join by
 * lead_code (lead_id fallback). If that read fails or a lead is missing, keep
 * the original answer and attach an explicit degraded marker; text/quote is
 * never copied into title/summary.
 */
async function enrichLegacyDeliveries(base, options) {
  const body = base.body
  if (!deliveriesNeedJoin(body)) return base
  let leadsAnswer
  try {
    leadsAnswer = await call(DELIVERY_JOIN_SOURCE, { env: options.env })
  } catch (error) {
    return Object.assign({}, base, {
      body: Object.assign({}, body, {
        delivery_join: {
          applied: false,
          source: DELIVERY_JOIN_SOURCE,
          degraded: true,
          reason: 'leads_fetch_failed',
        },
      }),
    })
  }
  if (!leadsAnswer || leadsAnswer.ok !== true || !isRecord(leadsAnswer.body) || !Array.isArray(leadsAnswer.body.leads)) {
    return Object.assign({}, base, {
      body: Object.assign({}, body, {
        delivery_join: {
          applied: false,
          source: DELIVERY_JOIN_SOURCE,
          degraded: true,
          reason: 'leads_fetch_failed',
          code: (leadsAnswer && leadsAnswer.code) || 'invalid_leads_response',
        },
      }),
    })
  }
  const byCode = new Map()
  const byId = new Map()
  for (const lead of leadsAnswer.body.leads) {
    if (!isRecord(lead)) continue
    const code = textField(lead.lead_code)
    if (code && !byCode.has(code)) byCode.set(code, lead)
    if (lead.lead_id !== undefined && lead.lead_id !== null && !byId.has(String(lead.lead_id))) {
      byId.set(String(lead.lead_id), lead)
    }
  }
  let enriched = 0
  let unmatched = 0
  const items = body.items.map((item) => {
    if (!deliveryItemIsLegacy(item)) return item
    const code = textField(item.lead_code)
    const lead =
      (code && byCode.get(code)) ||
      (item.lead_id !== undefined && item.lead_id !== null ? byId.get(String(item.lead_id)) : null) ||
      null
    if (!lead) {
      unmatched += 1
      return mergeLegacyDeliveryItem(item, null)
    }
    enriched += 1
    return mergeLegacyDeliveryItem(item, lead)
  })
  const mergedBody = {
    items: items,
    delivery_join: {
      applied: true,
      source: DELIVERY_JOIN_SOURCE,
      enriched: enriched,
      unmatched: unmatched,
      degraded: unmatched > 0,
    },
  }
  // The engine mirrors items under `deliveries`; keep both views identical.
  if (Array.isArray(body.deliveries)) mergedBody.deliveries = items
  return Object.assign({}, base, {
    body: Object.assign({}, body, mergedBody),
  })
}

/**
 * Prove the peer on one kept-alive connection, then send the credential on that
 * same connection. Nothing is sent if the proof is missing, stale or foreign.
 */
async function openVerified(target) {
  const agent = new http.Agent({ keepAlive: true, maxSockets: 1, maxFreeSockets: 1, timeout: 180000 })
  const challenge = randomBytes(16).toString('hex')
  const peer = await requestOn(agent, target, 'POST', '/challenge', { challenge })
  const close = () => agent.destroy()
  if (peer.tooLarge) {
    close()
    return { ok: false, answer: failure(502, 'response_too_large', 'challenge probe exceeded ' + MAX_RESPONSE_BYTES + ' bytes') }
  }
  if (peer.status !== 200 || !peer.json || typeof peer.json !== 'object') {
    close()
    return { ok: false, answer: failure(peer.status === 0 ? 503 : 502, peer.status === 0 ? 'engine_unreachable' : 'identity_mismatch', 'challenge probe did not answer with identity') }
  }
  const identity = peer.json
  for (const field of ['instance_id', 'workspace', 'start_nonce', 'pid', 'port']) {
    if (identity[field] === undefined || identity[field] === null) {
      close()
      return { ok: false, answer: failure(502, 'identity_mismatch', 'peer is missing ' + field) }
    }
  }
  if (identity.instance_id !== target.instanceId || identity.workspace !== target.workspace || String(identity.start_nonce) !== String(target.startNonce)) {
    close()
    return { ok: false, answer: failure(502, 'identity_mismatch', 'peer is another start') }
  }
  if (Number(identity.port) !== target.port) {
    close()
    return { ok: false, answer: failure(502, 'identity_mismatch', 'peer port differs') }
  }
  if (String(identity.pid) !== String(target.pid)) {
    close()
    return { ok: false, answer: failure(502, 'identity_mismatch', 'peer pid differs') }
  }
  if (identity.challenge !== challenge) {
    close()
    return { ok: false, answer: failure(502, 'proof_invalid', 'peer did not echo the challenge') }
  }
  if (typeof identity.proof !== 'string' || !PROOF.test(identity.proof)) {
    close()
    return { ok: false, answer: failure(502, 'proof_invalid', 'peer returned no well-formed proof') }
  }
  const expected = proofFor(target.credential, identity, challenge)
  if (!proofMatches(expected, identity.proof)) {
    close()
    return { ok: false, answer: failure(502, 'proof_invalid', 'peer proof does not verify') }
  }
  if (peer.connectionClose || !peer.socket || peer.socket.destroyed || !peer.socket.writable) {
    close()
    return {
      ok: false,
      answer: failure(502, 'peer_closed_after_identity', 'peer closed the connection after proving its identity'),
    }
  }
  // The proof and the credential must stay on this one socket. Replacing the
  // factory makes a silent reconnect physically impossible: the request fails
  // instead of opening a second connection and sending the token on it.
  agent.createConnection = () => {
    throw new Error('peer_closed_after_identity')
  }
  return { ok: true, agent, close, socket: peer.socket, identityChallenged: challenge }
}

/** One authenticated console call, on the connection that was just verified. */
export async function call(path, options = {}) {
  const method = String(options.method || 'GET').toUpperCase()
  const allowed = ROUTES_BY_METHOD[method]
  if (!allowed) return failure(405, 'method_not_allowed')
  if (!allowed.some((pattern) => pattern.test(path))) {
    return failure(403, 'route_not_allowed', 'only the read routes and the approved writes are proxied')
  }
  const target = resolveConnection(options.env)
  if (!target.ok) return target
  const verified = await openVerified(target)
  if (!verified.ok) return verified.answer
  try {
    const answer = await requestOn(verified.agent, target, method, path, options.body, target.credential)
    const reused = Boolean(answer.socket && verified.socket && answer.socket === verified.socket)
    lastTransport = { socketReused: reused, method, path, status: answer.status }
    if (answer.tooLarge) {
      return failure(502, 'response_too_large', 'engine answer exceeded ' + MAX_RESPONSE_BYTES + ' bytes')
    }
    if (answer.error && String((answer.error && answer.error.message) || answer.error).includes('peer_closed_after_identity')) {
      return failure(502, 'peer_closed_after_identity', 'peer closed the verified connection')
    }
    if (answer.status === 0) {
      if (!answer.socket || answer.socket.destroyed || !verified.socket || verified.socket.destroyed || !verified.socket.writable) {
        return failure(502, 'peer_closed_after_identity', 'peer closed the verified connection')
      }
      return failure(503, 'engine_unreachable', 'business request failed')
    }
    if (
      !reused ||
      answer.connectionClose ||
      !verified.socket ||
      verified.socket.destroyed ||
      !verified.socket.writable ||
      (answer.socket && (answer.socket.destroyed || !answer.socket.writable))
    ) {
      return failure(502, 'peer_closed_after_identity', 'business request did not stay on the verified connection')
    }
    if (!answer.json || typeof answer.json !== 'object') {
      return failure(502, 'invalid_engine_response', 'business answer is not a JSON object')
    }
    if (
      typeof answer.json.instance_id !== 'string' ||
      answer.json.instance_id !== target.instanceId ||
      typeof answer.json.workspace !== 'string' ||
      answer.json.workspace !== target.workspace
    ) {
      return failure(502, 'identity_mismatch', 'business answer identity is missing or differs')
    }
    if (answer.status !== 200) {
      return {
        ok: false,
        status: answer.status,
        code: String(answer.json.error || 'engine_error'),
        detail: String(answer.json.detail || ''),
        body: answer.json,
        identity: publicIdentity(target),
      }
    }
    const result = { ok: true, status: 200, body: answer.json, identity: publicIdentity(target) }
    if (method === 'GET' && DELIVERIES_PATH.test(path)) {
      return await enrichLegacyDeliveries(result, options)
    }
    return result
  } finally {
    verified.close()
  }
}

export function publicIdentity(target) {
  return {
    instance_id: target.instanceId,
    workspace: target.workspace,
    client: target.client,
    mode: target.mode,
  }
}

function withQuery(path, query) {
  if (!query) return path
  const pairs = []
  for (const name of Object.keys(query).sort()) {
    const value = query[name]
    if (value === undefined || value === null || value === '') continue
    pairs.push(encodeURIComponent(name) + '=' + encodeURIComponent(String(value)))
  }
  return pairs.length ? path + '?' + pairs.join('&') : path
}

export function status(query) {
  return call(withQuery('/api/v1/status', query))
}

export function funnel(query) {
  return call(withQuery('/api/v1/funnel', query))
}

export function leads(query) {
  return call(withQuery('/api/v1/leads', query))
}

export function batches(query) {
  return call(withQuery('/api/v1/batches', query))
}

export function runBatch(payload) {
  return call('/api/v1/batches/run', { method: 'POST', body: payload || {} })
}

export function reviewLead(leadRef, payload) {
  return call('/api/v1/leads/' + encodeURIComponent(String(leadRef)) + '/review', {
    method: 'POST',
    body: payload || {},
  })
}

export function exportReport(payload) {
  return call('/api/v1/export', { method: 'POST', body: payload || {} })
}

export function packs() {
  return call('/api/v1/packs')
}

export function packPreferences(pack, query) {
  return call(withQuery('/api/v1/packs/' + encodeURIComponent(String(pack)) + '/preferences', query))
}

export function savePackPreferences(pack, payload, query) {
  return call(withQuery('/api/v1/packs/' + encodeURIComponent(String(pack)) + '/preferences', query), {
    method: 'POST',
    body: payload || {},
  })
}

export function packSuggestions(pack, query) {
  return call(withQuery('/api/v1/packs/' + encodeURIComponent(String(pack)) + '/suggestions', query))
}

export function confirmSuggestions(pack, payload, query) {
  return call(withQuery('/api/v1/packs/' + encodeURIComponent(String(pack)) + '/suggestions/confirm', query), {
    method: 'POST',
    body: payload || {},
  })
}

export function workspace() {
  return call('/api/v1/workspace')
}

export function readiness() {
  return call('/api/v1/readiness')
}

export function queryPlan(query) {
  return call(withQuery('/api/v1/query-plan', query))
}

export function testLlm(payload) {
  return call('/api/v1/settings/test-llm', { method: 'POST', body: payload || {} })
}

export function configureSource(payload) {
  return call('/api/v1/settings/sources', { method: 'POST', body: payload || {} })
}

export function verifyLead(leadRef, payload) {
  return call('/api/v1/leads/' + encodeURIComponent(String(leadRef)) + '/verify', {
    method: 'POST',
    body: payload || {},
  })
}

export function riskResume(payload) {
  return call('/api/v1/risk/resume', { method: 'POST', body: payload || {} })
}

export function runs(query) {
  return call(withQuery('/api/v1/runs', query))
}

export function run(runId) {
  return call('/api/v1/runs/' + encodeURIComponent(String(runId)))
}

export function startRun(payload) {
  return call('/api/v1/runs', { method: 'POST', body: payload || {} })
}

export function stopRun(runId, payload) {
  return call('/api/v1/runs/' + encodeURIComponent(String(runId)) + '/stop', {
    method: 'POST',
    body: payload || {},
  })
}

export function rejudgeQueue() {
  return call('/api/v1/rejudge/queue')
}

export function rejudgeRun(payload) {
  return call('/api/v1/rejudge/run', { method: 'POST', body: payload || {} })
}

export function deliveries(query) {
  return call(withQuery('/api/v1/deliveries', query))
}

export function authorizeDelivery(payload) {
  return call('/api/v1/deliveries/authorize', { method: 'POST', body: payload || {} })
}

export function executeDelivery(deliveryId, payload) {
  return call('/api/v1/deliveries/' + encodeURIComponent(String(deliveryId)) + '/execute', {
    method: 'POST',
    body: payload || {},
  })
}

export function cancelDelivery(deliveryId, payload) {
  return call('/api/v1/deliveries/' + encodeURIComponent(String(deliveryId)) + '/cancel', {
    method: 'POST',
    body: payload || {},
  })
}

export function deliveryFeedback(deliveryId, payload) {
  return call('/api/v1/deliveries/' + encodeURIComponent(String(deliveryId)) + '/feedback', {
    method: 'POST',
    body: payload || {},
  })
}

export function leadCopy(leadRef, payload) {
  return call('/api/v1/leads/' + encodeURIComponent(String(leadRef)) + '/copy', {
    method: 'POST',
    body: payload || {},
  })
}

export function settingsSinks() {
  return call('/api/v1/settings/sinks')
}

export function saveSinks(payload) {
  return call('/api/v1/settings/sinks', { method: 'POST', body: payload || {} })
}

export function feishuChats() {
  return call('/api/v1/sinks/feishu/chats')
}

export function feishuWs(payload) {
  return call('/api/v1/sinks/feishu/ws', { method: 'POST', body: payload || {} })
}

export function testSink(payload) {
  return call('/api/v1/sinks/test', { method: 'POST', body: payload || {} })
}

export function schedules() {
  return call('/api/v1/schedules')
}

export function createSchedule(payload) {
  return call('/api/v1/schedules', { method: 'POST', body: payload || {} })
}

export function updateSchedule(scheduleId, payload) {
  return call('/api/v1/schedules/' + encodeURIComponent(String(scheduleId)), {
    method: 'PATCH',
    body: payload || {},
  })
}

export function deleteSchedule(scheduleId) {
  return call('/api/v1/schedules/' + encodeURIComponent(String(scheduleId)), {
    method: 'DELETE',
  })
}

export function triggerSchedule(scheduleId, payload) {
  return call('/api/v1/schedules/' + encodeURIComponent(String(scheduleId)) + '/trigger', {
    method: 'POST',
    body: payload || {},
  })
}

export { failure as structuredFailure, LOOPBACK, RESERVED_PORT, PROOF_DOMAIN }
