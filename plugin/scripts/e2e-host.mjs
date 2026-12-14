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
                "COALESCE(d.scope,'') AS scope FROM leads l "
                "JOIN contents c ON c.content_id = l.content_id "
                "LEFT JOIN decisions d ON d.lead_id = l.lead_id AND d.content_id = l.content_id "
                "ORDER BY l.lead_id"),
  "delivery_tasks": rows("SELECT delivery_task_id, status, target FROM delivery_tasks ORDER BY delivery_task_id"),
  "deliveries": rows("SELECT delivery_id, channel, target FROM deliveries ORDER BY delivery_id"),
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
    const unsafeAnchors = findElements(unsafeTree, 'a')
    check(
      'client: javascript: source_url renders as plain text, not a link',
      unsafeAnchors.length === 0 && JSON.stringify(unsafeTree).includes('javascript:alert(1)'),
      unsafeAnchors.length,
    )
    const dataTree = exports.LeadRow({
      lead: { ...baseLead, source_url: 'data:text/html,<b>x</b>' },
      busy: false,
      onReview: () => {},
    })
    check(
      'client: data: source_url renders as plain text, not a link',
      findElements(dataTree, 'a').length === 0 && JSON.stringify(dataTree).includes('data:text/html'),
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
        safeAnchors[0].props.rel === 'noopener noreferrer',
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

  const summary = {
    schema: 'deepsale.p1e.host-e2e/1',
    generated_at: new Date().toISOString(),
    runner: 'plugin/scripts/e2e-host.mjs',
    engine: { implementation: 'core/deepsale/service.py', transport: '127.0.0.1 dynamic port' },
    scenarios: { single, agency, security },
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
