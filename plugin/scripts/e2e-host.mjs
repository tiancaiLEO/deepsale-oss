/**
 * End-to-end check of the built plugin against real engines.
 *
 * This script is the "outside the browser" half of the host proof. It spawns
 * the real Python engine (one per workspace), drives the built plugin modules
 * exactly as the host would, and asserts the same four host scenarios the
 * sidebar, the command and the database must agree on. It also drives the
 * client bundle through the host module-loader shell to prove the registration
 * contract, and keeps a lookalike double on the engine's port to prove that no
 * credential can reach a peer that has not proved its identity.
 *
 * Run it from the repository root:
 *
 *   node plugin/scripts/e2e-host.mjs --root <workdir> [--json <out>]
 *
 * It never touches a host's default DSH directories, never reads a private
 * installation and never connects to a port it was not configured with.
 */

import { spawn } from 'node:child_process'
import http from 'node:http'
import { createServer } from 'node:http'
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import vm from 'node:vm'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '..', '..')
const srcNode = join(repo, 'plugin', 'lib')
const ops = await import(pathToFileURL(join(srcNode, 'ops.js')).href)
const agent = await import(pathToFileURL(join(srcNode, 'agent.js')).href)
const serviceModule = await import(pathToFileURL(join(srcNode, 'index.js')).href)

const PYTHON = process.env.DEEPSALE_PYTHON || join(repo, '.venv', 'Scripts', 'python.exe')
const results = []
let failures = 0

function check(name, condition, detail) {
  const ok = Boolean(condition)
  if (!ok) failures += 1
  results.push({ name, ok, detail: detail === undefined ? null : detail })
  if (!ok) process.stderr.write('FAIL ' + name + (detail ? ' :: ' + JSON.stringify(detail) : '') + '\n')
  else process.stdout.write('ok   ' + name + '\n')
  return ok
}

function sleep(ms) {
  return new Promise((done) => setTimeout(done, ms))
}

function engineFiles(root, mode, client) {
  const base = mode === 'agency' ? join(root, 'workspaces', 'clients', client) : join(root, 'workspaces', 'default')
  return {
    base,
    service: join(base, 'run', 'service.json'),
    token: join(base, 'run', 'instance.token'),
    db: join(base, 'deepsale.db'),
  }
}

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'))
  } catch (error) {
    return null
  }
}

function spawnEngine(root, { mode = 'self-hosted', client = 'default', init = false } = {}) {
  const args = ['-B', '-m', 'deepsale.service', '--root', root, '--mode', mode]
  if (mode === 'agency') args.push('--client', client)
  if (init) args.push('--init')
  const child = spawn(PYTHON, args, {
    cwd: repo,
    env: {
      ...process.env,
      PYTHONPATH: join(repo, 'core'),
      PYTHONDONTWRITEBYTECODE: '1',
      PYTHONUTF8: '1',
    },
    stdio: 'ignore',
    windowsHide: true,
  })
  return child
}

async function waitForService(files, timeoutMs = 25000, previousNonce = null) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const record = readJson(files.service)
    const fresh = !previousNonce || (record && String(record.start_nonce) !== String(previousNonce))
    if (record && fresh && Number(record.port) > 0 && existsSync(files.token)) return record
    await sleep(60)
  }
  throw new Error('engine did not publish a service file under ' + files.base)
}

function waitChildExit(child, timeoutMs = 20000) {
  return new Promise((done) => {
    if (!child || child.exitCode !== null) return done(true)
    const timer = setTimeout(() => done(false), timeoutMs)
    child.once('close', () => {
      clearTimeout(timer)
      done(true)
    })
  })
}

async function shutdownEngine(child, files) {
  const record = readJson(files.service)
  const token = existsSync(files.token) ? readFileSync(files.token, 'utf8').trim() : ''
  if (record && token) {
    await new Promise((done) => {
      const request = http.request(
        {
          host: '127.0.0.1',
          port: Number(record.port),
          method: 'POST',
          path: '/shutdown',
          headers: {
            'Content-Type': 'application/json',
            'Content-Length': 2,
            'X-Instance-Token': token,
          },
        },
        (response) => {
          response.resume()
          response.on('end', done)
        },
      )
      request.on('error', done)
      request.setTimeout(5000, () => request.destroy())
      request.end('{}')
    })
  }
  const exited = await waitChildExit(child)
  if (!exited) throw new Error('engine did not exit after shutdown')
}

function clientEnv(files) {
  return {
    DEEPSALE_WORKSPACE_DIR: files.base,
    DEEPSALE_EXPECTED_WORKSPACE: files.workspace,
    DEEPSALE_EXPECTED_CLIENT: files.client,
  }
}

function useEnv(env) {
  for (const key of Object.keys(process.env)) {
    if (key.startsWith('DEEPSALE_')) delete process.env[key]
  }
  for (const key of Object.keys(env)) process.env[key] = env[key]
}

function dbSnapshot(files) {
  const script = `
import json, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.row_factory = sqlite3.Row
def rows(sql, params=()):
    return [dict(row) for row in connection.execute(sql, params).fetchall()]
out = {
  "leads": rows("SELECT l.lead_id, l.code, l.task_id, l.content_id, c.text, "
                "COALESCE(d.decision,'') AS decision, COALESCE(d.actor,'') AS actor, "
                "COALESCE(d.scope,'') AS scope, COALESCE(d.reason_code,'') AS reason_code, "
                "COALESCE(d.reason_text,'') AS reason_text FROM leads l "
                "JOIN contents c ON c.content_id = l.content_id "
                "LEFT JOIN decisions d ON d.lead_id = l.lead_id AND d.content_id = l.content_id "
                "ORDER BY l.lead_id"),
  "delivery_tasks": rows("SELECT delivery_task_id, status, target, attempts, authorization_id FROM delivery_tasks ORDER BY delivery_task_id"),
  "deliveries": rows("SELECT delivery_id, channel, target, content_revision FROM deliveries ORDER BY delivery_id"),
  "authorizations": rows("SELECT authorization_id, scope, target, revoked_at FROM authorizations ORDER BY rowid"),
  "feedback_events": rows("SELECT reply, state, delivery_ref FROM feedback_events ORDER BY event_id"),
  "runs": rows("SELECT run_id, task_id, status, stage, counts_json FROM runs ORDER BY rowid"),
  "table_outbox": rows("SELECT outbox_id, status FROM table_outbox ORDER BY outbox_id"),
  "judgments": rows("SELECT disposition, COUNT(*) AS n FROM judgments GROUP BY disposition"),
  "batches": rows("SELECT batch_id, task_id FROM batches ORDER BY rowid"),
  "decisions": rows("SELECT COUNT(*) AS n FROM decisions")[0]["n"],
}
with open(sys.argv[2], "w", encoding="utf-8") as handle:
    json.dump(out, handle, ensure_ascii=False, sort_keys=True)
`
  const target = files.db + '.snapshot.json'
  return new Promise((done) => {
    // The confined harness forbids piping another program's stdout, so the
    // helper writes its answer to a file this process then reads.
    const child = spawn(PYTHON, ['-B', '-c', script, files.db, target], {
      cwd: repo,
      env: { ...process.env, PYTHONPATH: join(repo, 'core'), PYTHONDONTWRITEBYTECODE: '1' },
      stdio: 'ignore',
      windowsHide: true,
    })
    child.on('close', (code) => {
      try {
        done(code === 0 ? JSON.parse(readFileSync(target, 'utf8')) : { error: 'snapshot_exit_' + code })
      } catch (error) {
        done({ error: 'snapshot_unreadable' })
      }
    })
  })
}

function loadClientBundle() {
  const code = readFileSync(join(srcNode, 'client.js'), 'utf8')
  const registrations = []
  const sandbox = {
    window: { __ModuleLoader__: { load: (registration) => registrations.push(registration) } },
    console,
  }
  sandbox.globalThis = sandbox
  vm.createContext(sandbox)
  vm.runInContext(code, sandbox)
  return { registrations }
}

function reactStub() {
  const createElement = (type, props, ...children) => ({ type, props: props || {}, children })
  return {
    createElement,
    useState: (initial) => [initial, () => {}],
    useEffect: () => {},
    useCallback: (fn) => fn,
  }
}

function fakeSlotsContext() {
  const registered = []
  return {
    registered,
    ctx: {
      slots: {
        inject: (key, callback) => {
          callback()
          return () => {}
        },
        register: (definition, component) => {
          registered.push({ definition, component })
          return () => {}
        },
      },
      effect: () => {},
    },
  }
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
    Promise.resolve(handler(req, res)).catch((error) => done({ status: 0, json: null, error: String((error && error.message) || error) }))
  })
}

function findElements(node, type, found = []) {
  if (!node || typeof node !== 'object') return found
  if (Array.isArray(node)) {
    for (const child of node) findElements(child, type, found)
    return found
  }
  if (node.type === type) found.push(node)
  if (node.children) findElements(node.children, type, found)
  return found
}

async function startFakePeer(root, name, { closeChallenge = false, token = 'fake-peer-token-0123456789abcdef' } = {}) {
  const stats = { connections: 0, tokenRequests: 0, tokenOnSecondConn: false, business: 0 }
  let identity = null
  const server = createServer((req, res) => {
    const chunks = []
    req.on('data', (chunk) => chunks.push(chunk))
    req.on('end', () => {
      const text = Buffer.concat(chunks).toString('utf8')
      let parsed = {}
      if (text) {
        try {
          parsed = JSON.parse(text)
        } catch (error) {
          parsed = {}
        }
      }
      if (req.url && req.url.startsWith('/challenge')) {
        if (req.socket) req.socket.__peerChallenged = true
        const challenge = typeof parsed.challenge === 'string' ? parsed.challenge : ''
        const answer = {
          instance_id: identity.instance_id,
          workspace: identity.workspace,
          start_nonce: identity.start_nonce,
          pid: identity.pid,
          port: identity.port,
          challenge,
          proof: ops.proofFor(token, identity, challenge),
        }
        const data = Buffer.from(JSON.stringify(answer), 'utf8')
        const headers = { 'Content-Type': 'application/json', 'Content-Length': data.length }
        if (closeChallenge) headers.Connection = 'close'
        res.writeHead(200, headers)
        res.end(data, () => {
          if (closeChallenge && req.socket) req.socket.end()
        })
        return
      }
      stats.business += 1
      if (req.headers['x-instance-token'] !== undefined) {
        stats.tokenRequests += 1
        if (!(req.socket && req.socket.__peerChallenged)) stats.tokenOnSecondConn = true
      }
      const parsedUrl = new URL(req.url || '/', 'http://127.0.0.1')
      const scenario = parsedUrl.searchParams.get('case') || 'plain'
      let answer = { ok: true }
      if (scenario === 'plain') answer = { ok: true, instance_id: identity.instance_id, workspace: identity.workspace }
      else if (scenario === 'missing-workspace') answer = { ok: true, instance_id: identity.instance_id }
      else if (scenario === 'missing-instance') answer = { ok: true, workspace: identity.workspace }
      else if (scenario === 'missing-both') answer = { ok: true }
      const data = Buffer.from(JSON.stringify(answer), 'utf8')
      res.writeHead(200, { 'Content-Type': 'application/json', 'Content-Length': data.length })
      res.end(data)
    })
  })
  server.on('connection', (socket) => {
    stats.connections += 1
    socket.__peerConnectionIndex = stats.connections
  })
  await new Promise((done, fail) => {
    server.once('error', fail)
    server.listen(0, '127.0.0.1', done)
  })
  identity = {
    instance_id: 'fake-' + name,
    workspace: 'agency/client_alpha',
    client: 'client_alpha',
    mode: 'agency',
    start_nonce: 'nonce-' + name,
    pid: 4242,
    port: server.address().port,
  }
  const workspaceDir = join(root, name)
  const runDir = join(workspaceDir, 'run')
  mkdirSync(runDir, { recursive: true })
  writeFileSync(
    join(runDir, 'service.json'),
    JSON.stringify({
      host: '127.0.0.1',
      port: identity.port,
      instance_id: identity.instance_id,
      workspace: identity.workspace,
      client: identity.client,
      mode: identity.mode,
      start_nonce: identity.start_nonce,
      pid: identity.pid,
    }),
    'utf8',
  )
  writeFileSync(join(runDir, 'instance.token'), token + '\n', 'utf8')
  const env = {
    DEEPSALE_WORKSPACE_DIR: workspaceDir,
    DEEPSALE_EXPECTED_WORKSPACE: identity.workspace,
    DEEPSALE_EXPECTED_CLIENT: identity.client,
  }
  const close = () => new Promise((done) => server.close(() => done()))
  return { server, identity, env, stats, token, close }
}

function formatFunnel(funnel) {
  return {
    total: funnel.total_leads,
    pending: funnel.pending_review,
    push: funnel.pending_push,
    tasks: funnel.pending_delivery_tasks,
    cards: funnel.delivered_cards,
    rejudge: funnel.needs_rejudge,
  }
}

async function scenarioSingle(root) {
  rmSync(root, { recursive: true, force: true })
  mkdirSync(root, { recursive: true })
  const files = engineFiles(root, 'self-hosted', 'default')
  let engine = spawnEngine(root)
  let record = await waitForService(files)
  files.workspace = record.workspace
  files.client = record.client
  const env = clientEnv(files)
  useEnv(env)

  // 1. Empty workspace: one batch through the built ops module.
  const first = await ops.status()
  check('single: empty engine answers status', first.ok && first.body.status.funnel.total_leads === 0, first)

  const marker = 'E2E-' + Date.now().toString(36).toUpperCase()
  const run = await ops.runBatch({ marker })
  check('single: runBatch ok', run.ok && run.body.lead_codes.length === 6, run.ok ? null : run)
  const funnel = run.ok ? run.body.funnel : {}
  check(
    'single: sample funnel 3 pending / 0 push / 0 tasks / 0 cards',
    funnel.pending_review === 3 && funnel.pending_push === 0 && funnel.pending_delivery_tasks === 0 && funnel.delivered_cards === 0,
    formatFunnel(funnel),
  )
  const marked = run.ok ? run.body.leads.filter((lead) => String(lead.text).includes(marker)) : []
  check('single: marker is visible in exactly one lead', marked.length === 1, marked.map((lead) => lead.lead_code))
  check('single: identity on the answer', run.ok && run.body.workspace === record.workspace && run.body.instance_id === record.instance_id, run.ok ? run.identity : null)
  check('single: credential travelled on the verified socket', ops.lastTransport && ops.lastTransport.socketReused === true, ops.lastTransport)

  // The command and the proxy read the same engine answer.
  const command = await agent.statusHandler()
  check('single: /deepsale-status returns success text', command.kind === 'success', command)
  check('single: command names the batch and the funnel', command.kind === 'success' && command.text.includes(run.body.batch_id) && command.text.includes('待审核 3'), command.text)
  const leadCounts = await ops.leads({ batch_id: run.body.batch_id })
  check('single: proxy lead list matches command counts', leadCounts.ok && leadCounts.body.leads.filter((lead) => lead.state === 'pending_review').length === 3, null)

  // 2. Sidebar-only pass on the marked post.
  const target = marked[0]
  const review = await ops.reviewLead(target.lead_code, { actor: 'human', scope: 'review_only', decision: 'pass' })
  check('single: review-only pass succeeds', review.ok && review.body.decision.scope === 'review_only', review.ok ? review.body.decision : review)
  const after = await ops.status()
  const afterFunnel = after.ok ? after.body.status.funnel : {}
  check(
    'single: funnel after pass is 2 pending / 1 push / 0 tasks / 0 cards',
    afterFunnel.pending_review === 2 && afterFunnel.pending_push === 1 && afterFunnel.pending_delivery_tasks === 0 && afterFunnel.delivered_cards === 0,
    formatFunnel(afterFunnel),
  )
  const db = await dbSnapshot(files)
  check('single: SQLite agrees with the proxy', db.decisions === 1 && db.delivery_tasks.length === 0 && db.deliveries.length === 0, { decisions: db.decisions, tasks: db.delivery_tasks.length })
  const stored = db.leads.find((lead) => lead.code === target.lead_code)
  check('single: stored decision names the human and review scope', stored && stored.decision === 'pass' && stored.actor === 'human' && stored.scope === 'review_only', stored)
  const commandAfter = await agent.statusHandler()
  check('single: command reflects the same 2 / 1 / 0 / 0', commandAfter.kind === 'success' && commandAfter.text.includes('待审核 2') && commandAfter.text.includes('已通过待推送 1'), commandAfter.text)

  // Export through the same verified surface, then confirm no card was created.
  const exported = await ops.exportReport({ format: 'both', basename: 'e2e-sample' })
  check('single: export writes under exports/', exported.ok && exported.body.exports.length === 2 && exported.body.exports.every((entry) => entry.relative_path.startsWith('exports/')), exported.ok ? exported.body.exports : exported)

  // 3a. Restart the real engine: the decision survives.
  await shutdownEngine(engine, files)
  await sleep(150)
  check('single: engine records are cleaned on shutdown', !existsSync(files.service) && !existsSync(files.token))
  const previousNonce = record.start_nonce
  engine = spawnEngine(root)
  record = await waitForService(files, 25000, previousNonce)
  files.workspace = record.workspace
  files.client = record.client
  useEnv(clientEnv(files))
  const restarted = await ops.funnel()
  check('single: the same decision survives a restart', restarted.ok && restarted.body.funnel.pending_review === 2 && restarted.body.funnel.pending_push === 1, restarted.ok ? restarted.body.funnel : restarted)
  const commandRestarted = await agent.statusHandler()
  check('single: command after restart still reads the same decision', commandRestarted.kind === 'success' && commandRestarted.text.includes(target.lead_code), commandRestarted.text)

  // 3b. Kill the engine abruptly and let a healthy-looking lookalike hold the
  // configured port. The service file still names the dead start, which is the
  // exact mis-connection the plugin must refuse.
  const port = Number(record.port)
  engine.kill()
  await waitChildExit(engine, 10000)
  await sleep(200)
  check('single: the crashed start left its configuration behind', existsSync(files.service) && existsSync(files.token), null)
  const seen = { challenges: 0, tokenRequests: 0, business: 0 }
  const double = createServer((req, res) => {
    if (req.url && req.url.startsWith('/challenge')) seen.challenges += 1
    if (req.headers['x-instance-token']) seen.tokenRequests += 1
    if (req.url && !req.url.startsWith('/challenge')) seen.business += 1
    req.resume()
    req.on('end', () => {
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end('{"ok":true}')
    })
  })
  let bound = false
  for (let attempt = 0; attempt < 25 && !bound; attempt += 1) {
    bound = await new Promise((done) => {
      const onError = () => {
        double.removeListener('listening', onListening)
        done(false)
      }
      const onListening = () => {
        double.removeListener('error', onError)
        done(true)
      }
      double.once('error', onError)
      double.once('listening', onListening)
      double.listen(port, '127.0.0.1')
    })
    if (!bound) await sleep(120)
  }
  check('single: the lookalike took the configured port', bound, { port })
  const impostorStatus = await ops.status()
  check('single: lookalike is refused with identity_mismatch', !impostorStatus.ok && impostorStatus.code === 'identity_mismatch', impostorStatus)
  const impostorReview = await ops.reviewLead(target.lead_code, { actor: 'human', decision: 'reject' })
  check('single: no review is attempted against the lookalike', !impostorReview.ok && impostorReview.code === 'identity_mismatch', impostorReview)
  check('single: lookalike received zero credential requests', seen.tokenRequests === 0, seen)
  check('single: lookalike received zero business requests', seen.business === 0, seen)
  const commandImpostor = await agent.statusHandler()
  check('single: command reports an error instead of success', commandImpostor.kind === 'error', commandImpostor)
  await new Promise((done) => double.close(done))

  // 3c. Restore the real engine; the refused reject left no trace. The dead
  // start's stale token must not block the new start.
  const staleNonce = record.start_nonce
  engine = spawnEngine(root)
  record = await waitForService(files, 25000, staleNonce)
  files.workspace = record.workspace
  files.client = record.client
  useEnv(clientEnv(files))
  const restored = await ops.funnel()
  check('single: restored engine keeps the original decision', restored.ok && restored.body.funnel.pending_review === 2 && restored.body.funnel.pending_push === 1, restored.ok ? restored.body.funnel : restored)
  const restoredDb = await dbSnapshot(files)
  check('single: no rejected write appeared after the outage', restoredDb.decisions === 1 && restoredDb.leads.find((lead) => lead.code === target.lead_code).decision === 'pass', { decisions: restoredDb.decisions, lead: restoredDb.leads.find((lead) => lead.code === target.lead_code) })
  const reviewAgain = await ops.reviewLead(target.lead_code, { actor: 'human', decision: 'pass' })
  check('single: repeating the same pass is idempotent', reviewAgain.ok && reviewAgain.body.decision.idempotent === true, reviewAgain.ok ? reviewAgain.body.decision : reviewAgain)
  await shutdownEngine(engine, files)
  await sleep(100)
  return { batch: run.body.batch_id, marker, codes: run.body.lead_codes, target: target.lead_code }
}

async function scenarioAgency(root) {
  rmSync(root, { recursive: true, force: true })
  mkdirSync(root, { recursive: true })
  const alphaFiles = engineFiles(root, 'agency', 'client_alpha')
  const betaFiles = engineFiles(root, 'agency', 'client_beta')
  const alphaEngine = spawnEngine(root, { mode: 'agency', client: 'client_alpha', init: true })
  const betaEngine = spawnEngine(root, { mode: 'agency', client: 'client_beta', init: true })
  const alphaRecord = await waitForService(alphaFiles)
  const betaRecord = await waitForService(betaFiles)
  check('agency: two independent engines', alphaRecord.instance_id !== betaRecord.instance_id && alphaRecord.port !== betaRecord.port, { alpha: alphaRecord.port, beta: betaRecord.port })
  for (const files of [alphaFiles, betaFiles]) {
    files.workspace = files === alphaFiles ? alphaRecord.workspace : betaRecord.workspace
    files.client = files === alphaFiles ? alphaRecord.client : betaRecord.client
  }

  useEnv(clientEnv(alphaFiles))
  const alphaRun = await ops.runBatch({ marker: 'ALPHA-MARK' })
  useEnv(clientEnv(betaFiles))
  const betaRun = await ops.runBatch({ marker: 'BETA-MARK' })
  check('agency: same lead code in both clients', alphaRun.ok && betaRun.ok && alphaRun.body.lead_codes[0] === betaRun.body.lead_codes[0], { alpha: alphaRun.body && alphaRun.body.lead_codes[0], beta: betaRun.body && betaRun.body.lead_codes[0] })
  useEnv(clientEnv(alphaFiles))
  const alphaLeads = await ops.leads()
  useEnv(clientEnv(betaFiles))
  const betaLeads = await ops.leads()
  const alphaFirst = alphaLeads.ok ? alphaLeads.body.leads[0] : null
  const betaFirst = betaLeads.ok ? betaLeads.body.leads[0] : null
  check('agency: the two first leads are different material', alphaFirst && betaFirst && alphaFirst.lead_code === betaFirst.lead_code && alphaFirst.text !== betaFirst.text, { alpha: alphaFirst && alphaFirst.text.slice(-24), beta: betaFirst && betaFirst.text.slice(-24) })
  const alphaTarget = alphaLeads.body.leads.find((lead) => lead.state === 'pending_review')
  const betaTarget = betaLeads.body.leads.find((lead) => lead.state === 'pending_review')
  useEnv(clientEnv(alphaFiles))
  const alphaDecision = await ops.reviewLead(alphaTarget.lead_code, { actor: 'human', decision: 'pass' })
  useEnv(clientEnv(betaFiles))
  const betaDecision = await ops.reviewLead(betaTarget.lead_code, { actor: 'human', decision: 'reject' })
  check('agency: alpha passed and beta rejected', alphaDecision.ok && betaDecision.ok && alphaDecision.body.lead.state === 'approved' && betaDecision.body.lead.state === 'rejected_human', {
    alpha: alphaDecision.ok && alphaDecision.body.lead.state,
    beta: betaDecision.ok && betaDecision.body.lead.state,
  })

  // A beta session that names alpha's workspace is refused before any write.
  const cross = await ops.call('/api/v1/status?workspace=' + encodeURIComponent(alphaRecord.workspace))
  check('agency: naming the other workspace is 403', !cross.ok && cross.status === 403 && cross.code === 'workspace_mismatch', cross)
  const crossLead = await ops.call('/api/v1/leads?client=client_alpha')
  check('agency: naming the other client is 403', !crossLead.ok && crossLead.status === 403 && crossLead.code === 'client_mismatch', crossLead)
  const alphaProxy = serviceModule.createProxyHandler({ ops, env: clientEnv(alphaFiles) })
  for (const [payload, code] of [
    [{ format: 'csv', basename: 'spoof-client', client_id: 'client_beta' }, 'client_mismatch'],
    [{ format: 'csv', basename: 'spoof-workspace', workspace_id: 'agency/client_beta' }, 'workspace_mismatch'],
  ]) {
    const refusedExport = await invokeProxy(alphaProxy, {
      url: '/deepsale/api/v1/export',
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payload),
    })
    check(
      'agency: export body ' + (payload.client_id ? 'client_id' : 'workspace_id') + ' spoof is 403 ' + code,
      refusedExport.status === 403 &&
        refusedExport.json &&
        refusedExport.json.error === code &&
        !existsSync(join(alphaFiles.base, 'exports', payload.basename + '.csv')),
      refusedExport,
    )
  }
  const alphaSnapshot = await dbSnapshot(alphaFiles)
  const betaSnapshot = await dbSnapshot(betaFiles)
  check('agency: alpha has one pass and beta one reject', alphaSnapshot.leads.find((lead) => lead.code === alphaTarget.lead_code).decision === 'pass' && betaSnapshot.leads.find((lead) => lead.code === betaTarget.lead_code).decision === 'reject', {
    alpha: alphaSnapshot.leads.find((lead) => lead.code === alphaTarget.lead_code),
    beta: betaSnapshot.leads.find((lead) => lead.code === betaTarget.lead_code),
  })
  check('agency: no card and no outbound task in either client', alphaSnapshot.deliveries.length === 0 && betaSnapshot.deliveries.length === 0 && alphaSnapshot.delivery_tasks.length === 0 && betaSnapshot.delivery_tasks.length === 0, null)
  useEnv(clientEnv(alphaFiles))
  const alphaFunnel = await ops.funnel()
  useEnv(clientEnv(betaFiles))
  const betaFunnel = await ops.funnel()
  check('agency: funnels stay independent', alphaFunnel.ok && betaFunnel.ok && alphaFunnel.body.funnel.approved === 1 && alphaFunnel.body.funnel.rejected_human === 0 && betaFunnel.body.funnel.approved === 0 && betaFunnel.body.funnel.rejected_human === 1, {
    alpha: formatFunnel(alphaFunnel.body.funnel),
    beta: formatFunnel(betaFunnel.body.funnel),
  })
  await shutdownEngine(alphaEngine, alphaFiles)
  await shutdownEngine(betaEngine, betaFiles)
  await sleep(150)
  for (const engine of [alphaEngine, betaEngine]) {
    if (engine && !engine.killed) engine.kill()
  }
  return { alphaBatch: alphaRun.body.batch_id, betaBatch: betaRun.body.batch_id }
}

async function scenarioModules() {
  // The browser bundle registers exactly one module and the two slots.
  const { registrations } = loadClientBundle()
  check('client: exactly one module-loader registration', registrations.length === 1, registrations.length)
  const registration = registrations[0]
  check('client: registration id is the package id', registration && registration.id === '@deepsale/dsh-plugin', registration && registration.id)
  const exports = registration.factory((name) => {
    if (name === 'react') return reactStub()
    throw new Error('unexpected require ' + name)
  })
  check('client: exports apply and inject', typeof exports.apply === 'function' && Array.isArray(exports.inject) && exports.inject.includes('slots'), Object.keys(exports))
  check(
    'client: source links accept only http(s) URLs',
    typeof exports.safeSourceUrl === 'function' &&
      exports.safeSourceUrl('http://example.com/a') === 'http://example.com/a' &&
      exports.safeSourceUrl('HTTPS://example.com/a') === 'HTTPS://example.com/a' &&
      exports.safeSourceUrl('javascript:alert(1)') === null &&
      exports.safeSourceUrl('data:text/html,<script>alert(1)</script>') === null &&
      exports.safeSourceUrl('  JaVaScRiPt:alert(1)') === null &&
      exports.safeSourceUrl('//evil.example/x') === null,
    typeof exports.safeSourceUrl,
  )
  if (typeof exports.LeadRow === 'function') {
    const baseLead = {
      lead_code: 'DS-000001',
      platform: 'xiaohongshu',
      object_type: 'post',
      state: 'pending_review',
      text: 'sample lead',
      extended: {},
      claims: { claims: [], unknowns: [] },
      batches: [],
    }
    const unsafeTree = exports.LeadRow({
      lead: { ...baseLead, source_url: 'javascript:alert(1)' },
      busy: false,
      onReview: () => {},
    })
    const visibleLeadText = (node, out = []) => {
      if (node === null || node === undefined || typeof node === 'boolean') return out
      if (typeof node === 'string' || typeof node === 'number') {
        out.push(String(node))
        return out
      }
      if (Array.isArray(node)) {
        for (const child of node) visibleLeadText(child, out)
        return out
      }
      if (typeof node.type === 'string' && node.children) visibleLeadText(node.children, out)
      return out
    }
    const unsafeAnchors = findElements(unsafeTree, 'a')
    const unsafeText = visibleLeadText(unsafeTree).join(' | ')
    check(
      'client: javascript: source_url renders as disabled text, not a link or raw URL',
      unsafeAnchors.length === 0 &&
        !unsafeText.includes('javascript:alert(1)') &&
        unsafeText.includes('原帖链接不可用'),
      unsafeAnchors.length,
    )
    const dataTree = exports.LeadRow({
      lead: { ...baseLead, source_url: 'data:text/html,<b>x</b>' },
      busy: false,
      onReview: () => {},
    })
    const dataText = visibleLeadText(dataTree).join(' | ')
    check(
      'client: data: source_url renders as disabled text, not a link or raw URL',
      findElements(dataTree, 'a').length === 0 &&
        !dataText.includes('data:text/html') &&
        dataText.includes('原帖链接不可用'),
      null,
    )
    const safeTree = exports.LeadRow({
      lead: { ...baseLead, source_url: 'HTTPS://example.com/x' },
      busy: false,
      onReview: () => {},
    })
    const safeAnchors = findElements(safeTree, 'a')
    check(
      'client: http(s) source_url renders a safe anchor',
      safeAnchors.length === 1 &&
        safeAnchors[0].props.href === 'HTTPS://example.com/x' &&
        safeAnchors[0].props.rel === 'noopener noreferrer' &&
        JSON.stringify(safeAnchors[0]).includes('打开原帖'),
      safeAnchors.length,
    )
  } else {
    check('client: LeadRow export is available for the XSS regression', false, Object.keys(exports))
  }
  const slots = fakeSlotsContext()
  exports.apply(slots.ctx)
  const names = slots.registered.map((entry) => entry.definition.name)
  check('client: registers sidebar.panellist and main', names.includes('sidebar.panellist') && names.includes('main'), names)
  const panel = slots.registered.find((entry) => entry.definition.name === 'sidebar.panellist')
  check('client: panel id, order and label', panel && panel.definition.id === '@deepsale/dsh-plugin' && panel.definition.order === 30 && panel.definition.label() === 'DeepSale OSS', panel && panel.definition)
  const main = slots.registered.find((entry) => entry.definition.name === 'main')
  check('client: main key matches the panel id', main && main.definition.key === '@deepsale/dsh-plugin', main && main.definition.key)

  // The Node half registers without a live host and skips absent services.
  const fallbackDisposer = agent.registerCommand({})
  check('node: registerCommand returns null without a command registry', fallbackDisposer === null, typeof fallbackDisposer)
  serviceModule.apply({ effect: () => {} })
  const fallbackState = await invokeProxy(serviceModule.createProxyHandler({ ops, env: {} }), {
    url: '/deepsale/plugin',
  })
  check(
    'node: fallback plugin state reports command.registered false',
    fallbackState.status === 200 && fallbackState.json && fallbackState.json.plugin.command.registered === false,
    fallbackState.json,
  )
  const registered = []
  const ctx = {
    commands: {
      register: (definition) => {
        registered.push(definition)
        return () => {}
      },
    },
  }
  const dispose = agent.registerCommand(ctx)
  check('node: command registers once', registered.length === 1 && registered[0].name === 'deepsale-status' && typeof registered[0].handler === 'function', registered.map((entry) => entry.name))
  check('node: command registration is idempotent', agent.registerCommand(ctx) === dispose && registered.length === 1, registered.length)
  const safeApply = () => serviceModule.apply(ctx)
  check('node: apply without webServer does not throw', safeApply() === undefined, null)
  const registeredState = await invokeProxy(serviceModule.createProxyHandler({ ops, env: {} }), {
    url: '/deepsale/plugin',
  })
  check(
    'node: real command registry reports command.registered true',
    registeredState.status === 200 && registeredState.json && registeredState.json.plugin.command.registered === true,
    registeredState.json,
  )

  // No literal private address, no external URL in the built artifacts.
  const files = ['ops.js', 'agent.js', 'index.js', 'client.js']
  const texts = files.map((file) => ({ file, text: readFileSync(join(srcNode, file), 'utf8') }))
  for (const entry of texts) {
    const external = entry.text.match(/https?:\/\/(?!127\.0\.0\.1)[a-z0-9.-]+/gi) || []
    check('artifacts: no external URL in ' + entry.file, external.length === 0, external)
  }
  check('artifacts: ops treats 8520 only as a refusal', texts[0].text.includes('RESERVED_PORT = 8520') && !/fallback[^\n]*8520/i.test(texts[0].text), null)
  check('artifacts: built client bundle uses LF line endings only', !texts[3].text.includes('\r'), null)
  check(
    'client: five views are registered (tasks, review, leads, dashboard, insights)',
    Array.isArray(exports.VIEWS) &&
      exports.VIEWS.length === 5 &&
      ['tasks', 'review', 'leads', 'dashboard', 'insights'].every((id) => exports.VIEWS.some((view) => view.id === id)) &&
      ['任务', '线索处理', '线索库', '数据看板', '设置'].every((label) => exports.VIEWS.some((view) => view.label === label)),
    exports.VIEWS,
  )
  check(
    'client: execute/retry confirmation shows target, content and version and invalidates on change',
    texts[3].text.includes('push-execute-confirm-final-') &&
      texts[3].text.includes('push-confirm-summary-') &&
      texts[3].text.includes('实际目标：') &&
      texts[3].text.includes('内容版本：') &&
      texts[3].text.includes('切换目标或内容版本会使本确认失效'),
    null,
  )
  check(
    'client: five-field preference form and suggestion selection are present',
    texts[3].text.includes('pref-work_mode') &&
      texts[3].text.includes('pref-contract_entity') &&
      texts[3].text.includes('pref-excluded_subtypes') &&
      texts[3].text.includes('pref-min_budget_note') &&
      texts[3].text.includes('pref-extra_exclusions') &&
      texts[3].text.includes('suggestions-confirm') &&
      texts[3].text.includes('preferences-save') &&
      texts[3].text.includes('risk-resume'),
    null,
  )
  check(
    'client: lead feedback, export scope and pack-bound preference guards are present',
    texts[3].text.includes('lead-feedback-A-') &&
      texts[3].text.includes('export-scope-label') &&
      texts[3].text.includes('固定导出全工作区已通过项，不受上方状态/任务/包筛选影响') &&
      texts[3].text.includes('preferences-bound-state') &&
      texts[3].text.includes('reject(\'human_reject\', text)') &&
      texts[3].text.includes('task_id: lead.task_id') &&
      texts[3].text.includes('content_revision: lead.content_revision') &&
      texts[3].text.includes('leads-search-input') &&
      texts[3].text.includes('leads-search-scope') &&
      texts[3].text.includes('口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝') &&
      texts[3].text.includes('本地模拟交付'),
    null,
  )
}

async function scenarioTwoA(root) {
  rmSync(root, { recursive: true, force: true })
  mkdirSync(root, { recursive: true })
  const files = engineFiles(root, 'self-hosted', 'default')
  const engine = spawnEngine(root)
  const record = await waitForService(files)
  files.workspace = record.workspace
  files.client = record.client
  useEnv(clientEnv(files))
  try {
    const packs = await ops.packs()
    check(
      '2a: packs discovery lists builtin packs without templates',
      packs.ok &&
        packs.body.packs.some((p) => p.name === 'design' && p.source === 'builtin') &&
        packs.body.packs.some((p) => p.name === 'travel' && p.source === 'builtin') &&
        packs.body.packs.every((p) => !p.name.startsWith('_') && !p.name.includes('template')),
      packs.ok ? packs.body.packs.map((p) => p.name) : packs,
    )
    const readiness = await ops.readiness()
    check(
      '2a: readiness reports sample-only and closed risk truthfully',
      readiness.ok &&
        readiness.body.sample_mode === true &&
        readiness.body.real_integrations_ready === false &&
        readiness.body.risk.status === 'closed' &&
        readiness.body.sources.some((s) => s.id === 'bsk' && s.available === false) &&
        readiness.body.sinks.every((s) => s.real_outbound !== true),
      readiness.ok ? { judge: readiness.body.judge, risk: readiness.body.risk } : readiness,
    )
    const workspace = await ops.workspace()
    check(
      '2a: workspace exposes copyable paths and database size',
      workspace.ok &&
        workspace.body.storage.base_dir === files.base &&
        workspace.body.storage.db_path.endsWith('deepsale.db') &&
        workspace.body.storage.db_size_bytes > 0 &&
        workspace.body.paths.length >= 3,
      workspace.ok ? workspace.body.paths : workspace,
    )
    const fakeSource = await ops.startRun({ pack: { name: 'design', version: '1.0.0' }, source: 'bsk' })
    check(
      '2a: claiming a real source is refused before any write',
      !fakeSource.ok && fakeSource.status === 400 && fakeSource.code === 'source_not_available',
      fakeSource,
    )
    const emptyRuns = await ops.runs()
    check('2a: refused source wrote no run row', emptyRuns.ok && emptyRuns.body.runs.length === 0, emptyRuns.body && emptyRuns.body.runs)

    const startedAt = Date.now()
    const started = await ops.startRun({
      pack: { name: 'design', version: '1.0.0' },
      source: 'sample',
      marker: 'E2E2A-DESIGN',
      goal: '2A 端到端',
    })
    check(
      '2a: async run returns run_id immediately',
      started.ok &&
        /^run-[0-9a-f]+$/.test(started.body.run_id) &&
        Date.now() - startedAt < 2000 &&
        ['queued', 'running'].includes(started.body.run.status),
      started.ok ? started.body.run : started,
    )
    const runId = started.body.run_id
    const mutex = await ops.startRun({ pack: { name: 'travel', version: '1.0.0' }, source: 'sample' })
    check(
      '2a: workspace mutex rejects an overlapping run',
      !mutex.ok && mutex.status === 409 && mutex.code === 'run_in_progress' && mutex.detail === runId,
      mutex,
    )
    const statusBegan = Date.now()
    const statusDuring = await ops.status()
    check(
      '2a: a running batch does not hold the HTTP/database lock',
      statusDuring.ok && Date.now() - statusBegan < 800,
      { ms: Date.now() - statusBegan, ok: statusDuring.ok },
    )
    let designRun = null
    for (let attempt = 0; attempt < 180; attempt += 1) {
      const answer = await ops.run(runId)
      if (!answer.ok) break
      designRun = answer.body.run
      if (['completed', 'stopped', 'failed', 'interrupted'].includes(designRun.status)) break
      await sleep(60)
    }
    check(
      '2a: design sample run completes with 2 positive / 2 negative / 1 failure',
      designRun &&
        designRun.status === 'completed' &&
        designRun.synthetic === true &&
        designRun.counts.pending_review === 2 &&
        designRun.counts.rejected === 2 &&
        designRun.counts.needs_rejudge === 1 &&
        designRun.counts.observations_total === 5,
      designRun && { status: designRun.status, counts: designRun.counts, error: designRun.error },
    )
    const designLeads = await ops.leads({ task_id: designRun.task_id })
    const markedDesign = designLeads.ok ? designLeads.body.leads.filter((lead) => String(lead.text).includes('E2E2A-DESIGN')) : []
    check('2a: design run marker is visible in exactly one lead', markedDesign.length === 1, markedDesign.length)
    const travelLeadsBefore = await ops.leads({ pack: 'travel@1.0.0' })
    check(
      '2a: design leads are isolated from the travel pack filter',
      travelLeadsBefore.ok &&
        travelLeadsBefore.body.leads.length === 0 &&
        designLeads.body.leads.every((lead) => lead.pack_name === 'design'),
      travelLeadsBefore.ok ? travelLeadsBefore.body.leads.length : travelLeadsBefore,
    )

    const startedStop = await ops.startRun({
      pack: { name: 'design', version: '1.0.0' },
      source: 'sample',
      marker: 'E2E2A-STOP',
      goal: '停止测试',
    })
    let stopRunDoc = null
    for (let attempt = 0; attempt < 120; attempt += 1) {
      const answer = await ops.run(startedStop.body.run_id)
      if (answer.ok) {
        stopRunDoc = answer.body.run
        if (stopRunDoc.status === 'running' && stopRunDoc.counts.judged_total >= 1) break
        if (!['queued', 'running'].includes(stopRunDoc.status)) break
      }
      await sleep(30)
    }
    const stopped = await ops.stopRun(startedStop.body.run_id)
    check('2a: stop request is accepted for an active run', stopped.ok && stopped.body.stop_requested === true, stopped.ok ? stopped.body.run : stopped)
    let stoppedFinal = null
    for (let attempt = 0; attempt < 120; attempt += 1) {
      const answer = await ops.run(startedStop.body.run_id)
      if (answer.ok) {
        stoppedFinal = answer.body.run
        if (!['queued', 'running'].includes(stoppedFinal.status)) break
      }
      await sleep(40)
    }
    check(
      '2a: stopped run has explicit stopped status and partial counts',
      stoppedFinal &&
        stoppedFinal.status === 'stopped' &&
        stoppedFinal.stage === 'stopped' &&
        stoppedFinal.counts.judged_total >= 1 &&
        stoppedFinal.counts.judged_total < 5,
      stoppedFinal && { status: stoppedFinal.status, counts: stoppedFinal.counts },
    )

    const queue = await ops.rejudgeQueue()
    check(
      '2a: rejudge queue lists only the technical failure',
      queue.ok &&
        queue.body.count === 1 &&
        queue.body.queue[0].error_code === 'JUDGE_TIMEOUT' &&
        queue.body.queue[0].pack.name === 'design',
      queue.ok ? queue.body.queue.map((item) => ({ code: item.lead_code, error: item.error_code })) : queue,
    )
    const failedItem = queue.body.queue[0]
    const failedRetry = await ops.rejudgeRun({
      replies: {
        [failedItem.object_key]: {
          transport: { outcome: 'timeout', attempts: 3, error_code: 'JUDGE_TIMEOUT' },
          material: null,
        },
      },
    })
    check(
      '2a: rejudge failure stays needs_rejudge without overwrite',
      failedRetry.ok &&
        failedRetry.body.processed === 1 &&
        failedRetry.body.results[0].status === 'still_failing' &&
        failedRetry.body.remaining === 1 &&
        failedRetry.body.model_calls === 1,
      failedRetry.ok ? failedRetry.body : failedRetry,
    )
    const recovered = await ops.rejudgeRun({})
    check(
      '2a: rejudge recovery writes back pending_review',
      recovered.ok &&
        recovered.body.results[0].status === 'rewritten' &&
        recovered.body.results[0].disposition === 'pending_review' &&
        recovered.body.remaining === 0,
      recovered.ok ? recovered.body : recovered,
    )
    const pendingAfterRejudge = await ops.leads({ state: 'pending_review', task_id: designRun.task_id })
    check(
      '2a: recovered failure is now reviewable',
      pendingAfterRejudge.ok && pendingAfterRejudge.body.leads.length === 3,
      pendingAfterRejudge.ok ? pendingAfterRejudge.body.leads.map((lead) => lead.lead_code) : pendingAfterRejudge,
    )
    const pendingList = pendingAfterRejudge.body.leads
    const passLead = pendingList[0]
    const rejectA = pendingList[1]
    const rejectB = pendingList[2]
    const reviewed = await ops.reviewLead(passLead.lead_code, {
      actor: 'human',
      scope: 'review_only',
      decision: 'pass',
      task_id: passLead.task_id,
      content_revision: passLead.content_revision,
    })
    check(
      '2a: review pass is review_only with no implicit authorization',
      reviewed.ok &&
        reviewed.body.decision.scope === 'review_only' &&
        reviewed.body.decision.authorization_id === null &&
        reviewed.body.funnel.pending_push === 1 &&
        reviewed.body.funnel.pending_delivery_tasks === 0,
      reviewed.ok ? reviewed.body.decision : reviewed,
    )
    const rejectOne = await ops.reviewLead(rejectA.lead_code, {
      actor: 'human',
      decision: 'reject',
      task_id: rejectA.task_id,
      content_revision: rejectA.content_revision,
      reason_code: 'advertising',
      reason_text: '同行广告',
    })
    const rejectTwo = await ops.reviewLead(rejectB.lead_code, {
      actor: 'human',
      decision: 'reject',
      task_id: rejectB.task_id,
      content_revision: rejectB.content_revision,
      reason_code: 'advertising',
      reason_text: '同行广告',
    })
    check(
      '2a: quick reject reasons are stored via reason_code/reason_text',
      rejectOne.ok &&
        rejectTwo.ok &&
        rejectOne.body.lead.decision.reason_code === 'advertising' &&
        rejectOne.body.lead.decision.reason_text === '同行广告',
      rejectOne.ok ? rejectOne.body.lead.decision : rejectOne,
    )

    const pref = await ops.packPreferences('design', { version: '1.0.0' })
    const suggestion = pref.ok && pref.body.suggestions.find((item) => item.label === '同行广告')
    check(
      '2a: server recomputes threshold suggestions and denoises noise',
      pref.ok &&
        pref.body.suggestions.length === 1 &&
        suggestion &&
        suggestion.count === 2 &&
        suggestion.apply_mode === 'explicit_only' &&
        pref.body.explicit_only === true,
      pref.ok ? pref.body.suggestions : pref,
    )
    const noSelection = await ops.confirmSuggestions('design', { actor: 'human', confirm: true }, { version: '1.0.0' })
    check(
      '2a: missing suggestion selection is refused instead of full apply',
      !noSelection.ok && noSelection.status === 400 && noSelection.code === 'selected_suggestions_required',
      noSelection,
    )
    const emptySelection = await ops.confirmSuggestions(
      'design',
      { actor: 'human', confirm: true, selected_suggestions: [] },
      { version: '1.0.0' },
    )
    check(
      '2a: empty suggestion selection writes nothing',
      emptySelection.ok &&
        emptySelection.body.applied === false &&
        emptySelection.body.overrides.feedback_hints.length === 0,
      emptySelection.ok ? emptySelection.body.applied : emptySelection,
    )
    const forgedSelection = await ops.confirmSuggestions(
      'design',
      {
        actor: 'human',
        confirm: true,
        selected_suggestions: ['sug_forged'],
        profile: { pending_suggestions: [{ suggestion_id: 'sug_forged', hint_text: '伪造' }] },
      },
      { version: '1.0.0' },
    )
    check(
      '2a: forged client profile suggestion id is rejected',
      !forgedSelection.ok && forgedSelection.status === 400 && forgedSelection.code === 'unknown_selected_suggestion',
      forgedSelection,
    )
    const confirmed = await ops.confirmSuggestions(
      'design',
      {
        actor: 'human',
        confirm: true,
        selected_suggestions: [suggestion.suggestion_id],
        profile: { pending_suggestions: [{ suggestion_id: 'sug_forged', hint_text: '伪造提示' }] },
      },
      { version: '1.0.0' },
    )
    check(
      '2a: explicit valid suggestion applies with explicit-only guard',
      confirmed.ok &&
        confirmed.body.applied === true &&
        confirmed.body.overrides.feedback_hints.length === 1 &&
        confirmed.body.overrides.feedback_hints[0].includes('同行广告') &&
        confirmed.body.overrides.feedback_hints[0].includes('绝不拒单') &&
        !JSON.stringify(confirmed.body).includes('伪造提示'),
      confirmed.ok ? confirmed.body.overrides.feedback_hints : confirmed,
    )
    const savedPref = await ops.savePackPreferences(
      'design',
      {
        actor: 'human',
        confirm: true,
        preferences: {
          work_mode: 'remote_only',
          contract_entity: 'individual_only',
          excluded_subtypes: ['游戏UI设计'],
          min_budget_note: '预算明确低于3000元',
          extra_exclusions: [],
        },
      },
      { version: '1.0.0' },
    )
    check(
      '2a: five-field preferences saved with baseline priority and cap',
      savedPref.ok &&
        savedPref.body.applied === true &&
        savedPref.body.overrides.feedback_hints.length === 5 &&
        savedPref.body.overrides.feedback_hints.slice(0, 4).every((hint) => hint.startsWith('客户私有偏好（显式命中才排除）：')) &&
        savedPref.body.overrides.feedback_hints[4].includes('同行广告') &&
        savedPref.body.overrides.feedback_hints.every((hint) => hint.includes('绝不拒单')),
      savedPref.ok ? savedPref.body.overrides.feedback_hints : savedPref,
    )
    const travelPref = await ops.packPreferences('travel', { version: '1.0.0' })
    check(
      '2a: preferences stay isolated per pack',
      travelPref.ok &&
        travelPref.body.overrides.feedback_hints.length === 0 &&
        travelPref.body.preferences.work_mode === 'any',
      travelPref.ok ? travelPref.body.overrides : travelPref,
    )

    const deliveriesBefore = await ops.deliveries()
    const pushItem = deliveriesBefore.ok && deliveriesBefore.body.items.find((item) => item.lead_code === passLead.lead_code)
    check(
      '2a: approved lead waits in pending push with no authorization yet',
      deliveriesBefore.ok &&
        pushItem &&
        pushItem.status === 'awaiting_authorize' &&
        pushItem.review_only === true &&
        pushItem.simulated === true &&
        pushItem.real_outbound === false,
      deliveriesBefore.ok ? deliveriesBefore.body.counts : deliveriesBefore,
    )
    const pendingAuth = await ops.authorizeDelivery({
      actor: 'human',
      confirm: true,
      lead_code: passLead.lead_code,
      target: 'simulated_local',
      scope: 'im_card',
      content_revision: passLead.content_revision,
      execute: false,
    })
    check(
      '2a: authorize execute:false creates one pending simulated task',
      pendingAuth.ok &&
        pendingAuth.body.status === 'authorized' &&
        pendingAuth.body.simulated === true &&
        pendingAuth.body.real_outbound === false,
      pendingAuth.ok ? pendingAuth.body.status : pendingAuth,
    )
    const taskRef = pendingAuth.body.task_ref
    const noConfirmExec = await ops.executeDelivery(taskRef, { actor: 'human' })
    check(
      '2a: execute without boolean confirm is refused with zero write',
      !noConfirmExec.ok && noConfirmExec.status === 400 && noConfirmExec.code === 'confirm_required',
      noConfirmExec,
    )
    const noActorExec = await ops.executeDelivery(taskRef, { confirm: true })
    check(
      '2a: execute without human actor is refused',
      !noActorExec.ok && noActorExec.status === 403 && noActorExec.code === 'unauthorized_actor',
      noActorExec,
    )
    const staleExec = await ops.executeDelivery(taskRef, {
      actor: 'human',
      confirm: true,
      content_revision: 'rev-999',
    })
    check(
      '2a: execute with stale content revision is refused',
      !staleExec.ok && staleExec.status === 409 && staleExec.code === 'content_revision_stale',
      staleExec,
    )
    const pendingDb = await dbSnapshot(files)
    check(
      '2a: refused executes left the task pending with zero attempts',
      pendingDb.delivery_tasks.length === 1 &&
        pendingDb.delivery_tasks[0].status === 'pending' &&
        pendingDb.delivery_tasks[0].attempts === 0 &&
        pendingDb.deliveries.length === 0,
      pendingDb.delivery_tasks,
    )
    const executed = await ops.executeDelivery(taskRef, {
      actor: 'human',
      confirm: true,
      target: 'simulated_local',
      content_revision: passLead.content_revision,
    })
    check(
      '2a: explicitly confirmed execute delivers only at the local simulated sink',
      executed.ok &&
        executed.body.status === 'delivered' &&
        executed.body.simulated === true &&
        executed.body.real_outbound === false &&
        executed.body.dispatches === 1 &&
        executed.body.delivery.target === 'simulated_local',
      executed.ok ? { status: executed.body.status, delivery: executed.body.delivery } : executed,
    )
    const duplicateAuth = await ops.authorizeDelivery({
      actor: 'human',
      confirm: true,
      lead_code: passLead.lead_code,
      target: 'simulated_local',
      scope: 'im_card',
      content_revision: passLead.content_revision,
    })
    const duplicateDb = await dbSnapshot(files)
    check(
      '2a: duplicate authorization cannot double deliver',
      duplicateDb.deliveries.length === 1 &&
        duplicateDb.delivery_tasks.length === 1 &&
        duplicateAuth.ok === true &&
        duplicateAuth.body.duplicate === true,
      { ok: duplicateAuth.ok, duplicate: duplicateAuth.body && duplicateAuth.body.duplicate, deliveries: duplicateDb.deliveries.length },
    )
    const deliveryRef = executed.body.delivery_ref
    const fbA = await ops.deliveryFeedback(deliveryRef, { actor: 'human', reply: 'A' })
    check(
      '2a: A feedback is recorded and never counted as a deal',
      fbA.ok &&
        fbA.body.feedback.state === 'contacted' &&
        fbA.body.funnel.feedback.A === 1 &&
        fbA.body.funnel.feedback.D === 0 &&
        fbA.body.funnel.feedback.deal === 0,
      fbA.ok ? fbA.body.funnel.feedback : fbA,
    )
    const fbDup = await ops.deliveryFeedback(deliveryRef, { actor: 'human', reply: 'A' })
    const fbD = await ops.deliveryFeedback(deliveryRef, { actor: 'human', reply: 'D' })
    const fbDb = await dbSnapshot(files)
    check(
      '2a: feedback dedupe updates one row and only D is a deal',
      fbDup.ok &&
        fbDup.body.feedback.duplicate === true &&
        fbD.ok &&
        fbD.body.feedback.updated === true &&
        fbD.body.funnel.feedback.D === 1 &&
        fbD.body.funnel.feedback.A === 0 &&
        fbDb.feedback_events.length === 1,
      fbD.ok ? fbD.body.funnel.feedback : fbD,
    )
    const exported = await ops.exportReport({ format: 'both', basename: 'e2e-2a' })
    const exportCsv = readFileSync(join(files.base, 'exports', 'e2e-2a.csv'), 'utf8')
    const exportHtml = readFileSync(join(files.base, 'exports', 'e2e-2a.html'), 'utf8')
    check(
      '2a: CSV and HTML exports are real files containing the approved lead',
      exported.ok &&
        exported.body.exports.length === 2 &&
        exportCsv.includes(passLead.lead_code) &&
        exportCsv.includes(passLead.text) &&
        exportHtml.includes(passLead.lead_code) &&
        !exportHtml.toLowerCase().includes('<script'),
      exported.ok ? exported.body.exports.map((entry) => entry.relative_path) : exported,
    )
    const wsAfter = await ops.workspace()
    check(
      '2a: workspace export history lists both real exports',
      wsAfter.ok &&
        wsAfter.body.exports.length === 2 &&
        wsAfter.body.exports.every((entry) => entry.exists && entry.size_bytes > 0 && entry.relative_path.startsWith('exports/')),
      wsAfter.ok ? wsAfter.body.exports : wsAfter,
    )

    const travelStarted = await ops.startRun({
      pack: { name: 'travel', version: '1.0.0' },
      source: 'sample',
      marker: 'E2E2A-TRAVEL',
      goal: '旅游包独立跑批',
    })
    let travelRun = null
    for (let attempt = 0; attempt < 200; attempt += 1) {
      const answer = await ops.run(travelStarted.body.run_id)
      if (!answer.ok) break
      travelRun = answer.body.run
      if (['completed', 'stopped', 'failed', 'interrupted'].includes(travelRun.status)) break
      await sleep(60)
    }
    check(
      '2a: travel sample run completes separately with its own pack version',
      travelRun &&
        travelRun.status === 'completed' &&
        travelRun.pack.name === 'travel' &&
        travelRun.counts.pending_review === 2 &&
        travelRun.counts.rejected === 2 &&
        travelRun.counts.needs_rejudge === 1,
      travelRun && { status: travelRun.status, counts: travelRun.counts, pack: travelRun.pack },
    )
    const travelLeads = await ops.leads({ task_id: travelRun.task_id })
    const travelPending = travelLeads.ok && travelLeads.body.leads.find((lead) => lead.state === 'pending_review')
    check(
      '2a: travel leads stay separate from design leads',
      travelLeads.ok &&
        travelLeads.body.leads.length === 5 &&
        travelLeads.body.leads.every((lead) => lead.pack_name === 'travel') &&
        travelLeads.body.leads.some((lead) => String(lead.text).includes('E2E2A-TRAVEL')) &&
        (await ops.leads({ pack: 'design@1.0.0' })).body.leads.length >= 5 &&
        (await ops.leads({ pack: 'design@1.0.0' })).body.leads.every((lead) => lead.pack_name === 'design'),
      travelLeads.ok ? travelLeads.body.leads.length : travelLeads,
    )
    await ops.reviewLead(travelPending.lead_code, {
      actor: 'human',
      decision: 'pass',
      task_id: travelPending.task_id,
      content_revision: travelPending.content_revision,
    })
    const cancellable = await ops.authorizeDelivery({
      actor: 'human',
      confirm: true,
      lead_code: travelPending.lead_code,
      target: 'simulated_local',
      scope: 'im_card',
      content_revision: travelPending.content_revision,
      execute: false,
    })
    const cancelled = await ops.cancelDelivery(cancellable.body.task_ref, { actor: 'human', reason: 'e2e_cancel' })
    const afterCancelExec = await ops.executeDelivery(cancellable.body.task_ref, {
      actor: 'human',
      confirm: true,
      target: 'simulated_local',
      content_revision: travelPending.content_revision,
    })
    const cancelDb = await dbSnapshot(files)
    check(
      '2a: cancelled authorization cannot execute and keeps zero delivery',
      cancelled.ok &&
        cancelled.body.cancelled === true &&
        afterCancelExec.ok &&
        afterCancelExec.body.status === 'suppressed' &&
        afterCancelExec.body.dispatches === 0 &&
        cancelDb.deliveries.length === 1,
      { cancelled: cancelled.ok && cancelled.body.cancelled, exec: afterCancelExec.ok ? afterCancelExec.body.status : afterCancelExec, deliveries: cancelDb.deliveries.length },
    )
    const finalDb = await dbSnapshot(files)
    const runStates = finalDb.runs.map((row) => row.status)
    check(
      '2a: SQLite records completed, stopped and travel runs explicitly',
      finalDb.runs.length >= 3 && runStates.includes('completed') && runStates.includes('stopped'),
      runStates,
    )
    check(
      '2a: SQLite decisions store quick reject reason_code/reason_text',
      finalDb.leads.some((lead) => lead.reason_code === 'advertising' && lead.reason_text === '同行广告'),
      finalDb.leads.filter((lead) => lead.reason_code),
    )
    check(
      '2a: SQLite holds one simulated delivery and one feedback event',
      finalDb.deliveries.length === 1 &&
        finalDb.deliveries[0].target === 'simulated_local' &&
        finalDb.feedback_events.length === 1,
      { deliveries: finalDb.deliveries, feedback: finalDb.feedback_events },
    )
  } finally {
    await shutdownEngine(engine, files)
  }
}

async function scenarioSecurity(root) {
  rmSync(root, { recursive: true, force: true })
  mkdirSync(root, { recursive: true })

  // A healthy-looking peer that closes the connection right after its valid
  // challenge proof must never receive the credential on a second connection.
  const closing = await startFakePeer(root, 'closing-peer', { closeChallenge: true })
  try {
    const answer = await ops.call('/api/v1/status', { env: closing.env })
    check(
      'security: challenge closing the connection is refused',
      !answer.ok && answer.status === 502 && answer.code === 'peer_closed_after_identity',
      answer,
    )
    check(
      'security: closing peer saw exactly one connection',
      closing.stats.connections === 1,
      closing.stats,
    )
    check(
      'security: closing peer never received the token',
      closing.stats.tokenRequests === 0 && closing.stats.tokenOnSecondConn === false && closing.stats.business === 0,
      closing.stats,
    )
  } finally {
    await closing.close()
  }

  // A business answer must carry both instance_id and workspace, not omit them.
  const omitting = await startFakePeer(root, 'omitting-peer', { closeChallenge: false })
  try {
    for (const variant of ['missing-both', 'missing-workspace', 'missing-instance']) {
      const answer = await ops.call('/api/v1/status?case=' + variant, { env: omitting.env })
      check(
        'security: business answer ' + variant + ' is rejected as identity_mismatch',
        !answer.ok && answer.status === 502 && answer.code === 'identity_mismatch',
        answer,
      )
    }
    check(
      'security: omitting peer never received the token on a second connection',
      omitting.stats.tokenOnSecondConn === false && omitting.stats.connections === omitting.stats.tokenRequests,
      omitting.stats,
    )

    // The proxy refuses cross-client/cross-workspace headers before any call.
    let engineCalls = 0
    const spyOps = {
      resolveConnection: (...args) => ops.resolveConnection(...args),
      call: (...args) => {
        engineCalls += 1
        return Promise.resolve({
          ok: true,
          status: 200,
          body: {
            ok: true,
            instance_id: omitting.identity.instance_id,
            workspace: omitting.identity.workspace,
          },
        })
      },
    }
    const proxy = serviceModule.createProxyHandler({ ops: spyOps, env: omitting.env })
    for (const [header, value, code] of [
      ['x-workspace', 'agency/client_beta', 'workspace_mismatch'],
      ['x-deepsale-workspace', 'agency/client_beta', 'workspace_mismatch'],
      ['x-client', 'client_beta', 'client_mismatch'],
      ['x-deepsale-client', 'client_beta', 'client_mismatch'],
    ]) {
      const gateway = await invokeProxy(proxy, {
        url: '/deepsale/api/v1/status',
        headers: { [header]: value },
      })
      check(
        'security: proxy refuses ' + header + ' spoof',
        gateway.status === 403 && gateway.json && gateway.json.error === code,
        gateway,
      )
    }
    check('security: spoofed proxy headers make zero engine calls', engineCalls === 0, { engineCalls })
    const allowed = await invokeProxy(proxy, {
      url: '/deepsale/api/v1/status',
      headers: {
        'x-workspace': omitting.identity.workspace,
        'x-deepsale-workspace': omitting.identity.workspace,
        'x-client': omitting.identity.client,
        'x-deepsale-client': omitting.identity.client,
      },
    })
    check(
      'security: matching proxy headers are forwarded once',
      allowed.status === 200 && engineCalls === 1,
      { status: allowed.status, engineCalls },
    )
  } finally {
    await omitting.close()
  }
  return { closing: closing.stats, omitting: omitting.stats }
}

async function scenarioTwoC(root) {
  rmSync(root, { recursive: true, force: true })
  mkdirSync(root, { recursive: true })
  const files = engineFiles(root, 'self-hosted', 'default')
  const engine = spawnEngine(root)
  const record = await waitForService(files)
  files.workspace = record.workspace
  files.client = record.client
  useEnv(clientEnv(files))
  try {
    const run = await ops.runBatch({ marker: 'E2E2C-' + Date.now().toString(36).toUpperCase() })
    const leads = await ops.leads({ batch_id: run.ok ? run.body.batch_id : '' })
    const target = leads.ok
      ? leads.body.leads.find((lead) => lead.state === 'pending_review')
      : null
    check('2c: sample batch yields a pending-review lead for copy', Boolean(run.ok && target), target && target.lead_code)
    if (target) {
      const reviewed = await ops.reviewLead(target.lead_code, {
        actor: 'human',
        scope: 'review_only',
        decision: 'pass',
      })
      check('2c: review pass succeeds before copy preview', reviewed.ok === true, reviewed.ok ? null : reviewed)
      const copy = await ops.call('/api/v1/leads/' + encodeURIComponent(target.lead_code) + '/copy')
      check(
        '2c: intelligence copy GET returns platform, touch label and material hash',
        copy.ok &&
          copy.body.copy &&
          typeof copy.body.copy.material_hash === 'string' &&
          copy.body.copy.material_hash.length === 64 &&
          copy.body.copy.platform &&
          copy.body.copy.platform_label &&
          typeof copy.body.copy.supports_comment === 'boolean' &&
          typeof copy.body.copy.first_touch_label === 'string',
        copy.ok ? Object.keys(copy.body.copy || {}) : copy,
      )
      const regenerated = await ops.leadCopy(target.lead_code, { actor: 'human', regenerate: true })
      check(
        '2c: intelligence copy POST regenerate returns a material hash',
        regenerated.ok &&
          regenerated.body.copy &&
          typeof regenerated.body.copy.material_hash === 'string' &&
          regenerated.body.copy.material_hash.length === 64,
        regenerated.ok ? regenerated.body.regenerated : regenerated,
      )
    }
    const sinksDoc = await ops.settingsSinks()
    check(
      '2c: settings/sinks GET answers masked credential summary only',
      sinksDoc.ok &&
        sinksDoc.body.credentials &&
        typeof sinksDoc.body.credentials.feishu === 'object' &&
        typeof sinksDoc.body.credentials.wecom === 'object',
      sinksDoc.ok ? Object.keys(sinksDoc.body) : sinksDoc,
    )
    const listed = await ops.schedules()
    check(
      '2c: schedules GET lists rules and scheduler state',
      listed.ok && Array.isArray(listed.body.rules) && typeof listed.body.scheduler_running === 'boolean',
      listed.ok ? listed.body.count : listed,
    )
    const created = await ops.createSchedule({
      actor: 'human',
      schedule_type: 'every_1h',
      timezone: '+08:00',
      pack: { name: 'design', version: '1.0.0' },
      source: 'sample',
      enabled: true,
    })
    const scheduleId = created.ok && created.body.schedule ? created.body.schedule.id : ''
    check(
      '2c: schedule POST creates a workspace rule',
      created.ok && /^sch-[0-9a-f]+$/.test(scheduleId),
      created.ok ? scheduleId : created,
    )
    if (scheduleId) {
      const patched = await ops.updateSchedule(scheduleId, { actor: 'human', enabled: false })
      check(
        '2c: schedule PATCH disables the rule through the verified proxy',
        patched.ok && patched.body.schedule && patched.body.schedule.enabled === false,
        patched.ok ? patched.body.schedule.enabled : patched,
      )
      const proxy = serviceModule.createProxyHandler({ ops, env: clientEnv(files) })
      const proxyPatch = await invokeProxy(proxy, {
        url: '/deepsale/api/v1/schedules/' + scheduleId,
        method: 'PATCH',
        headers: { 'content-type': 'application/json' },
        body: JSON.stringify({ actor: 'human', enabled: true }),
      })
      check(
        '2c: proxy PATCH schedule rule succeeds and re-enables it',
        proxyPatch.status === 200 &&
          proxyPatch.json &&
          proxyPatch.json.ok === true &&
          proxyPatch.json.schedule &&
          proxyPatch.json.schedule.enabled === true,
        proxyPatch.status,
      )
      const refusedPatch = await invokeProxy(proxy, {
        url: '/deepsale/api/v1/status',
        method: 'PATCH',
        headers: { 'content-type': 'application/json' },
        body: '{}',
      })
      check(
        '2c: proxy refuses non-schedule PATCH before any engine call',
        refusedPatch.status === 403 && refusedPatch.json && refusedPatch.json.error === 'route_not_allowed',
        refusedPatch.status,
      )
      const triggered = await ops.triggerSchedule(scheduleId, { actor: 'human' })
      check(
        '2c: schedule trigger POST runs once without auto push',
        triggered.ok && typeof triggered.body.triggered === 'boolean',
        triggered.ok ? triggered.body.triggered : triggered,
      )
      const proxyDelete = await invokeProxy(proxy, {
        url: '/deepsale/api/v1/schedules/' + scheduleId,
        method: 'DELETE',
      })
      check(
        '2c: proxy DELETE schedule rule succeeds',
        proxyDelete.status === 200 &&
          proxyDelete.json &&
          proxyDelete.json.ok === true &&
          proxyDelete.json.deleted === true,
        proxyDelete.status,
      )
      const after = await ops.schedules()
      check(
        '2c: deleted schedule rule is gone',
        after.ok && after.body.rules.every((rule) => rule.id !== scheduleId),
        after.ok ? after.body.count : after,
      )
    }
    return { schedule_id: scheduleId, batch: run.ok ? run.body.batch_id : null }
  } finally {
    await shutdownEngine(engine, files)
  }
}

async function main() {
  const args = process.argv.slice(2)
  let root = null
  let jsonPath = null
  for (let index = 0; index < args.length; index += 1) {
    if (args[index] === '--root') root = resolve(args[index + 1])
    if (args[index] === '--json') jsonPath = resolve(args[index + 1])
  }
  if (!root) {
    process.stderr.write('usage: node plugin/scripts/e2e-host.mjs --root <workdir> [--json <out>]\n')
    process.exitCode = 2
    return
  }
  if (!existsSync(PYTHON)) throw new Error('python not found: ' + PYTHON)

  await scenarioModules()
  const single = await scenarioSingle(join(root, 'single'))
  const agency = await scenarioAgency(join(root, 'agency'))
  const security = await scenarioSecurity(join(root, 'security'))
  const twoA = await scenarioTwoA(join(root, 'two-a'))
  const twoC = await scenarioTwoC(join(root, 'two-c'))

  const summary = {
    schema: 'deepsale.p1e.host-e2e/1',
    generated_at: new Date().toISOString(),
    runner: 'plugin/scripts/e2e-host.mjs',
    engine: { implementation: 'core/deepsale/service.py', transport: '127.0.0.1 dynamic port' },
    scenarios: { single, agency, security, two_a: twoA, two_c: twoC },
    checks: results,
    failures,
    ok: failures === 0,
  }
  if (jsonPath) {
    mkdirSync(dirname(jsonPath), { recursive: true })
    writeFileSync(jsonPath, JSON.stringify(summary, null, 2) + '\n', 'utf8')
  }
  process.stdout.write(JSON.stringify({ ok: summary.ok, failures, checks: results.length, json: jsonPath }, null, 2) + '\n')
  process.exitCode = summary.ok ? 0 : 1
}

main().catch((error) => {
  process.stderr.write('e2e-host failed: ' + String((error && error.stack) || error) + '\n')
  process.exitCode = 1
})
