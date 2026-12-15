/**
 * The real-host proof: an isolated DSH Web process serving the built plugin.
 *
 * Everything runs under a fresh, explicit run directory: its own DSH_HOME and
 * DSH_AGENTS_HOME, its own DeepSale instance root, its own ports. The default
 * DSH home, the default DeepSale home and the private installation at the
 * reserved port are never read, started, stopped or probed.
 *
 * The script drives the four host scenarios through the *real* DSH Web origin
 * (plugin route -> plugin proxy -> verified engine), cross-checks the engine
 * database, restarts both processes, holds the engine port with a lookalike to
 * prove no credential follows a wrong peer, and runs a second client on its own
 * DSH home to prove the two stacks cannot read each other.
 *
 * Run it from the repository root:
 *
 *   node plugin/scripts/dsh-host-proof.mjs --root <rundir> --dsh <dsh launcher>
 *
 * Exit code 0 means every check passed; the JSON summary is written to
 * `<rundir>/host_proof.json` with the browser token removed.
 */

import { spawn } from 'node:child_process'
import { createServer } from 'node:http'
import net from 'node:net'
import { closeSync, existsSync, mkdirSync, openSync, readdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const repo = resolve(here, '..', '..')
const PYTHON = process.env.DEEPSALE_PYTHON || join(repo, '.venv', 'Scripts', 'python.exe')

const checks = []
const children = []
let failures = 0
let logRoot = null
const TOKEN_QUERY = /([?&]token=)[A-Za-z0-9._~-]+/gi
const WINDOWS_TREE_KILL = `
import ctypes, ctypes.wintypes as w, sys
root = int(sys.argv[1])
k = ctypes.WinDLL('kernel32', use_last_error=True)
TH32CS_SNAPPROCESS = 2
PROCESS_TERMINATE = 1
PROCESS_SYNCHRONIZE = 0x00100000
class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [('dwSize', w.DWORD), ('cntUsage', w.DWORD), ('th32ProcessID', w.DWORD), ('th32DefaultHeapID', ctypes.c_void_p), ('th32ModuleID', w.DWORD), ('cntThreads', w.DWORD), ('th32ParentProcessID', w.DWORD), ('pcPriClassBase', ctypes.c_long), ('dwFlags', w.DWORD), ('szExeFile', w.WCHAR * 260)]
k.CreateToolhelp32Snapshot.restype = w.HANDLE
k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
k.Process32FirstW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32)]
k.CloseHandle.argtypes = [w.HANDLE]
k.OpenProcess.restype = w.HANDLE
k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
k.TerminateProcess.restype = w.BOOL
k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
snap = k.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
entries = []
if snap not in (0, w.HANDLE(-1).value):
    e = PROCESSENTRY32()
    e.dwSize = ctypes.sizeof(PROCESSENTRY32)
    ok = k.Process32FirstW(snap, ctypes.byref(e))
    while ok:
        entries.append((int(e.th32ProcessID), int(e.th32ParentProcessID)))
        ok = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
children = {}
for pid, ppid in entries:
    children.setdefault(ppid, []).append(pid)
order = []
stack = [root]
while stack:
    pid = stack.pop()
    if pid not in order:
        order.append(pid)
        stack.extend(children.get(pid, []))
targets = [p for p in reversed(order) if p != root] + [root]
for pid in targets:
    if pid <= 0:
        continue
    handle = k.OpenProcess(PROCESS_TERMINATE | PROCESS_SYNCHRONIZE, False, pid)
    if not handle:
        continue
    k.TerminateProcess(handle, 1)
    k.WaitForSingleObject(handle, 5000)
    k.CloseHandle(handle)
`

function redactTokens(value) {
  return String(value).replace(TOKEN_QUERY, '$1<redacted>')
}

function redactDeep(value) {
  if (typeof value === 'string') return redactTokens(value)
  if (Array.isArray(value)) return value.map(redactDeep)
  if (value && typeof value === 'object') {
    const copy = {}
    for (const key of Object.keys(value)) copy[key] = redactDeep(value[key])
    return copy
  }
  return value
}

function redactLogFiles(root) {
  if (!root || !existsSync(root)) return
  for (const name of readdirSync(root)) {
    if (!name.endsWith('.log')) continue
    const path = join(root, name)
    const text = readFileSync(path, 'utf8')
    const redacted = redactTokens(text)
    if (redacted !== text) writeFileSync(path, redacted, 'utf8')
  }
}

function check(name, condition, detail) {
  const ok = Boolean(condition)
  if (!ok) failures += 1
  const safeDetail = detail === undefined ? null : redactDeep(detail)
  checks.push({ name, ok, detail: safeDetail })
  process.stdout.write((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : ' :: ' + JSON.stringify(safeDetail)) + '\n')
  return ok
}

function sleep(ms) {
  return new Promise((done) => setTimeout(done, ms))
}

function readJson(path) {
  try {
    return JSON.parse(readFileSync(path, 'utf8'))
  } catch (error) {
    return null
  }
}

function tail(path, limit = 1200) {
  try {
    const text = readFileSync(path, 'utf8')
    return text.slice(Math.max(0, text.length - limit))
  } catch (error) {
    return ''
  }
}

function logFds(root, name) {
  mkdirSync(root, { recursive: true })
  const out = openSync(join(root, name + '.out.log'), 'w')
  const err = openSync(join(root, name + '.err.log'), 'w')
  return { stdio: ['ignore', out, err], out, err }
}

function closeFds(fds) {
  for (const fd of [fds.out, fds.err]) {
    try {
      closeSync(fd)
    } catch (error) {
      /* already closed */
    }
  }
}

function runCommand(command, args, { cwd, env, logRoot, name, shell = false } = {}) {
  return new Promise((done) => {
    const fds = logRoot ? logFds(logRoot, name) : { stdio: 'ignore' }
    const child = spawn(command, args, {
      cwd: cwd || repo,
      env: env || process.env,
      stdio: fds.stdio,
      windowsHide: true,
      shell,
    })
    child.on('close', (code) => {
      if (logRoot) closeFds(fds)
      done(code)
    })
    child.on('error', () => {
      if (logRoot) closeFds(fds)
      done(-1)
    })
  })
}

function startProcess(command, args, { cwd, env, logRoot, name, shell = false } = {}) {
  const fds = logFds(logRoot, name)
  const child = spawn(command, args, {
    cwd: cwd || repo,
    env: env || process.env,
    stdio: fds.stdio,
    windowsHide: true,
    shell,
  })
  child.__fds = fds
  child.__logRoot = logRoot
  child.__name = name
  child.on('error', () => {})
  return child
}

function pidAlive(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return Boolean(error && error.code === 'EPERM')
  }
}

async function waitProcessGone(pid, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (!pidAlive(pid)) return true
    await sleep(80)
  }
  return false
}

async function killWindowsTree(pid) {
  await new Promise((done) => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      done()
    }
    try {
      const killer = spawn('taskkill', ['/PID', String(pid), '/T', '/F'], {
        windowsHide: true,
        stdio: 'ignore',
      })
      killer.once('close', finish)
      killer.once('error', finish)
      setTimeout(finish, 5000)
    } catch (error) {
      finish()
    }
  })
  if (!existsSync(PYTHON)) return
  // Confined hosts can deny taskkill's OpenProcess while the parent still
  // holds its own child handles. Walk the Toolhelp snapshot instead and
  // terminate every descendant (cmd wrapper -> node dsh) and the root.
  await new Promise((done) => {
    let settled = false
    const finish = () => {
      if (settled) return
      settled = true
      done()
    }
    try {
      const helper = spawn(PYTHON, ['-B', '-c', WINDOWS_TREE_KILL, String(pid)], {
        windowsHide: true,
        stdio: 'ignore',
      })
      helper.once('close', finish)
      helper.once('error', finish)
      setTimeout(finish, 8000)
    } catch (error) {
      finish()
    }
  })
}

async function stopChild(child, timeoutMs = 15000) {
  if (!child) return true
  if (child.exitCode !== null) {
    if (process.platform === 'win32' && child.pid) await killWindowsTree(child.pid)
    if (child.__fds) closeFds(child.__fds)
    if (child.pid) await waitProcessGone(child.pid, Math.min(timeoutMs, 3000))
    return true
  }
  const pid = child.pid
  const closed = new Promise((done) => {
    const timer = setTimeout(() => done(false), timeoutMs)
    child.once('close', () => {
      clearTimeout(timer)
      done(true)
    })
    if (child.exitCode !== null) {
      clearTimeout(timer)
      done(true)
    }
  })
  if (process.platform === 'win32' && pid) {
    // A .cmd launcher runs under cmd.exe; killing only the wrapper leaves the
    // real node/python child and its listening socket alive. Kill the tree.
    await killWindowsTree(pid)
    try {
      if (child.exitCode === null) child.kill()
    } catch (error) {
      /* the tree helper may have already ended it */
    }
  } else {
    try {
      child.kill()
    } catch (error) {
      /* an already-dead process is not a cleanup failure */
    }
  }
  const exited = await closed
  if (child.__fds) closeFds(child.__fds)
  let gone = true
  if (pid) gone = await waitProcessGone(pid, timeoutMs)
  if (process.platform === 'win32' && !exited) await sleep(100)
  return exited && gone
}

async function waitFor(predicate, timeoutMs, intervalMs = 80) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const value = await predicate()
    if (value) return value
    await sleep(intervalMs)
  }
  return null
}

async function http(base, path, options = {}) {
  const init = { method: options.method || 'GET', headers: {} }
  if (options.pageAuth) init.headers['Cookie'] = options.pageAuth
  if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(options.body)
  }
  const response = await fetch(base + path, init)
  const text = await response.text()
  let json = null
  try {
    json = JSON.parse(text)
  } catch (error) {
    json = null
  }
  return { status: response.status, json, text, headers: response.headers }
}

function engineFiles(instanceRoot, mode, client) {
  const base = mode === 'agency' ? join(instanceRoot, 'workspaces', 'clients', client) : join(instanceRoot, 'workspaces', 'default')
  return { base, service: join(base, 'run', 'service.json'), token: join(base, 'run', 'instance.token'), db: join(base, 'deepsale.db') }
}

function engineEnv(root) {
  return {
    ...process.env,
    PYTHONPATH: join(repo, 'core'),
    PYTHONUTF8: '1',
    PYTHONDONTWRITEBYTECODE: '1',
  }
}

function pluginEnv(base, expectedWorkspace, expectedClient) {
  const env = { ...process.env }
  for (const key of Object.keys(env)) if (key.startsWith('DEEPSALE_')) delete env[key]
  env.DEEPSALE_WORKSPACE_DIR = base
  env.DEEPSALE_EXPECTED_WORKSPACE = expectedWorkspace
  env.DEEPSALE_EXPECTED_CLIENT = expectedClient
  return env
}

function snapshot(database, target) {
  const script = `
import json, sqlite3, sys
connection = sqlite3.connect(sys.argv[1])
connection.row_factory = sqlite3.Row
def rows(sql, params=()):
    return [dict(row) for row in connection.execute(sql, params).fetchall()]
out = {
  "leads": rows("SELECT l.code, COALESCE(d.decision,'') AS decision, COALESCE(d.actor,'') AS actor, "
                "COALESCE(d.scope,'') AS scope, COALESCE(d.reason_code,'') AS reason_code, "
                "COALESCE(d.reason_text,'') AS reason_text, c.text FROM leads l JOIN contents c ON c.content_id = l.content_id "
                "LEFT JOIN decisions d ON d.lead_id = l.lead_id AND d.content_id = l.content_id ORDER BY l.lead_id"),
  "delivery_tasks": rows("SELECT delivery_task_id, status, target, attempts FROM delivery_tasks"),
  "deliveries": rows("SELECT delivery_id, channel, target, content_revision FROM deliveries"),
  "feedback_events": rows("SELECT reply, state, delivery_ref FROM feedback_events ORDER BY event_id"),
  "runs": rows("SELECT run_id, task_id, status, stage FROM runs ORDER BY rowid"),
  "batches": rows("SELECT batch_id FROM batches ORDER BY rowid"),
}
with open(sys.argv[2], "w", encoding="utf-8") as handle:
    json.dump(out, handle, ensure_ascii=False, sort_keys=True)
`
  return runCommand(PYTHON, ['-B', '-c', script, database, target], { env: engineEnv(repo) }).then(() => readJson(target) || { error: 'snapshot_failed' })
}

async function startEngine(instanceRoot, logRoot, name, mode = 'self-hosted', client = 'default', previousNonce = null) {
  const args = ['-B', '-m', 'deepsale.service', '--root', instanceRoot, '--mode', mode]
  if (mode === 'agency') args.push('--client', client, '--init')
  const files = engineFiles(instanceRoot, mode, client)
  for (let attempt = 0; attempt < 12; attempt += 1) {
    const child = startProcess(PYTHON, args, { cwd: join(repo, 'core'), env: engineEnv(repo), logRoot, name })
    let exitCode = null
    child.once('close', (code) => {
      exitCode = code
    })
    const outcome = await waitFor(() => {
      if (exitCode !== null) return { exited: exitCode }
      const value = readJson(files.service)
      if (!value || !(Number(value.port) > 0) || !existsSync(files.token)) return null
      if (previousNonce && String(value.start_nonce) === String(previousNonce)) return null
      return { record: value }
    }, 9000)
    if (outcome && outcome.record) return { child, files, record: outcome.record }
    if (child.__fds) closeFds(child.__fds)
    if (!outcome || outcome.exited === 6) {
      // The previous start still held the workspace lock; give the OS a moment.
      await sleep(400)
      continue
    }
    throw new Error('engine did not start (exit ' + outcome.exited + '): ' + tail(join(logRoot, name + '.err.log')))
  }
  throw new Error('engine did not start: ' + tail(join(logRoot, name + '.err.log')))
}

async function startDshWeb({ dshLauncher, home, agents, logs, name, env }) {
  const launched = dshCommand(dshLauncher, ['--profile', 'web', '--no-open', '--host', '127.0.0.1', '--port', '0'])
  const child = startProcess(launched.command, launched.args, {
    cwd: repo,
    env: { ...env, DSH_HOME: home, DSH_AGENTS_HOME: agents, NO_COLOR: '1' },
    logRoot: logs,
    name,
    shell: dshLauncher.shell,
  })
  const line = await waitFor(() => {
    const text = tail(join(logs, name + '.out.log'), 4000)
    const matched = text.match(/dsh web: (http:\/\/127\.0\.0\.1:\d+\/\?token=[A-Za-z0-9_-]+)/)
    return matched ? matched[1] : null
  }, 45000)
  if (!line) throw new Error('dsh web did not print a URL: ' + tail(join(logs, name + '.err.log')))
  const url = new URL(line)
  const base = 'http://127.0.0.1:' + url.port
  const loginToken = url.searchParams.get('token') || ''
  // The browser fence admits an unauthenticated request only to the token login;
  // every other route answers 404 until this page-specific cookie is set.
  const login = await fetch(base + '/?token=' + encodeURIComponent(loginToken), { redirect: 'manual' })
  const cookies = typeof login.headers.getSetCookie === 'function'
    ? login.headers.getSetCookie()
    : [login.headers.get('set-cookie')].filter(Boolean)
  const pageAuth = cookies
    .filter(Boolean)
    .map((value) => String(value).split(';')[0])
    .join('; ')
  const call = (path, options = {}) => http(base, path, { ...options, pageAuth })
  return { child, url, base, loginToken, pageAuth, call }
}

function parseLauncher(value) {
  if (!value) return { shell: false, path: 'dsh', node: process.env.DEEPSALE_NODE || 'node', script: '' }
  if (value.endsWith('.js')) {
    return { shell: false, path: value, node: process.env.DEEPSALE_NODE || 'node', script: value }
  }
  return { shell: true, path: value }
}

function dshCommand(launcher, args) {
  if (launcher.shell) {
    const quoted = args.map((arg) => (/[\s"]/.test(arg) ? '"' + String(arg).replace(/"/g, '') + '"' : arg))
    return { command: launcher.path, args: quoted }
  }
  return { command: launcher.node, args: [launcher.script, ...args] }
}

async function main() {
  const argv = process.argv.slice(2)
  const options = { root: null, dsh: null, engineMode: 'self-hosted' }
  for (let index = 0; index < argv.length; index += 1) {
    if (argv[index] === '--root') options.root = resolve(argv[index + 1])
    if (argv[index] === '--dsh') options.dsh = argv[index + 1]
  }
  if (!options.root) {
    process.stderr.write('usage: node plugin/scripts/dsh-host-proof.mjs --root <rundir> --dsh <launcher>\n')
    process.exitCode = 2
    return
  }
  const root = options.root
  mkdirSync(root, { recursive: true })
  const logs = join(root, 'logs')
  mkdirSync(logs, { recursive: true })
  logRoot = logs
  const home = join(root, 'dsh-home')
  const agents = join(root, 'dsh-agents')
  mkdirSync(home, { recursive: true })
  mkdirSync(agents, { recursive: true })
  const instance = join(root, 'instance')
  mkdirSync(instance, { recursive: true })
  const launcher = parseLauncher(options.dsh)

  const dshEnv = { ...process.env, DSH_HOME: home, DSH_AGENTS_HOME: agents, NO_COLOR: '1' }
  for (const key of Object.keys(dshEnv)) if (key.startsWith('DEEPSALE_')) delete dshEnv[key]

  // 1. Install the built plugin into this isolated profile.
  const install = dshCommand(launcher, ['plugin', '--profile', 'web', 'add', join(repo, 'plugin')])
  const installCode = await runCommand(install.command, install.args, {
    cwd: join(repo, 'plugin'),
    env: dshEnv,
    logRoot: logs,
    name: 'plugin-add',
    shell: launcher.shell,
  })
  check('dsh: plugin installs into the isolated profile', installCode === 0, { code: installCode, log: tail(join(logs, 'plugin-add.err.log')) })
  const profile = readJson(join(home, 'profiles', 'web', 'package.json'))
  check('dsh: the profile lists the bundle', Boolean(profile && profile.dsh && profile.dsh.profile && profile.dsh.profile.bundles.includes('@deepsale/dsh-plugin')), profile && profile.dsh)
  check('dsh: the profile dependency is a local link', Boolean(profile && profile.dependencies && profile.dependencies['@deepsale/dsh-plugin'] && profile.dependencies['@deepsale/dsh-plugin'].startsWith('link:')), profile && profile.dependencies)

  const dumped = dshCommand(launcher, ['--profile', 'web', '--dump-config'])
  const dumpCode = await runCommand(dumped.command, dumped.args, {
    env: dshEnv,
    logRoot: logs,
    name: 'dump-config',
    shell: launcher.shell,
  })
  const dump = tail(join(logs, 'dump-config.out.log'), 200000)
  check('dsh: composed config contains the plugin layer', dumpCode === 0 && dump.includes('# == @deepsale/dsh-plugin'), { code: dumpCode })
  check('dsh: composed config inserts the deepsale row', dump.includes('- id: deepsale') && dump.includes("name: '@deepsale/dsh-plugin'"), null)

  const version = dshCommand(launcher, ['--version'])
  const versionCode = await runCommand(version.command, version.args, {
    env: dshEnv,
    logRoot: logs,
    name: 'dsh-version',
    shell: launcher.shell,
  })
  const dshVersion = (tail(join(logs, 'dsh-version.out.log'), 200) || '').trim()

  // 2. Engine + real DSH Web for the self-hosted client.
  const engine = await startEngine(instance, logs, 'engine-alpha')
  children.push(engine.child)
  const files = engine.files
  const workspaceBase = files.base
  check('engine: bound a dynamic loopback port (not the reserved one)', engine.record.port !== 8520 && Number(engine.record.port) > 0, { port: engine.record.port })

  const web = await startDshWeb({
    dshLauncher: launcher,
    home,
    agents,
    logs,
    name: 'dsh-web-alpha',
    env: pluginEnv(workspaceBase, engine.record.workspace, engine.record.client),
  })
  children.push(web.child)
  check('dsh web: printed a loopback URL', web.base.startsWith('http://127.0.0.1:'), { port: web.url.port })
  await sleep(1500)
  const activation = tail(join(logs, 'dsh-web-alpha.out.log'), 4000)
  check('dsh web: plugin reports activation', activation.includes('[deepsale] plugin active route=/deepsale command=/deepsale-status'), activation.split('\n').slice(-4).join('\n'))

  const plugin = await web.call('/deepsale/plugin')
  check('dsh web: plugin self-state is served through the host route', plugin.status === 200 && plugin.json && plugin.json.plugin && plugin.json.plugin.route === '/deepsale', plugin.json)
  check('dsh web: command registered in the real host', Boolean(plugin.json && plugin.json.plugin.command.registered), plugin.json && plugin.json.plugin.command)
  check('dsh web: plugin resolved this workspace engine', Boolean(plugin.json && plugin.json.engine.configured && plugin.json.engine.instance_id === engine.record.instance_id), plugin.json && plugin.json.engine)

  const statusEmpty = await web.call('/deepsale/api/v1/status')
  check('scene 1: empty workspace status through the proxy', statusEmpty.status === 200 && statusEmpty.json.status.funnel.total_leads === 0, statusEmpty.json && statusEmpty.json.status.funnel)

  const marker = 'DSH-' + Date.now().toString(36).toUpperCase()
  const started = await web.call('/deepsale/api/v1/batches/run', { method: 'POST', body: { marker } })
  const run = started.json
  check('scene 1: batch ran through ingest + judge', started.status === 200 && run && run.lead_codes.length === 6, run && run.lead_codes)
  check(
    'scene 1: funnel 3 pending / 0 push / 0 tasks / 0 cards',
    run && run.funnel.pending_review === 3 && run.funnel.pending_push === 0 && run.funnel.pending_delivery_tasks === 0 && run.funnel.delivered_cards === 0,
    run && run.funnel,
  )
  const marked = (run.leads || []).filter((lead) => String(lead.text).includes(marker))
  check('scene 1: the unique marker is visible in one lead', marked.length === 1, marked.map((lead) => lead.lead_code))
  const markedLead = marked[0]

  const statusAfterRun = await web.call('/deepsale/api/v1/status')
  check('scene 1: status route agrees with the run', statusAfterRun.json.status.funnel.total_leads === 6 && statusAfterRun.json.status.funnel.pending_review === 3, statusAfterRun.json.status.funnel)

  // The plugin bundle really is served by the host and registers on load.
  const index = await web.call('/')
  check('dsh web: index HTML carries the boot graph row', index.status === 200 && index.text.includes('@deepsale/dsh-plugin'), { status: index.status })
  writeFileSync(join(root, 'dsh-index.html'), index.text, 'utf8')
  const graphEntry = (index.text.match(/"url":"(plugins\/\?\?[^"]*@deepsale\/dsh-plugin\/client\.js[^"]*)"/) || [])[1] || ''
  check('dsh web: boot graph names the plugin client bundle', Boolean(graphEntry), graphEntry)
  if (graphEntry) {
    const bundlePath = '/' + graphEntry.replace(/&amp;/g, '&')
    const bundle = await web.call(bundlePath)
    check('dsh web: served client bundle registers through the module loader', bundle.status === 200 && bundle.text.includes('__ModuleLoader__.load(') && bundle.text.includes('@deepsale/dsh-plugin'), { status: bundle.status, path: bundlePath, head: bundle.text.slice(0, 80) })
  }

  // 3. A sidebar-style review-only pass through the real host.
  const reviewed = await web.call('/deepsale/api/v1/leads/' + encodeURIComponent(markedLead.lead_code) + '/review', {
    method: 'POST',
    body: { actor: 'human', scope: 'review_only', decision: 'pass' },
  })
  check('scene 2: review-only pass through the host', reviewed.status === 200 && reviewed.json.decision.scope === 'review_only', reviewed.json && reviewed.json.decision)
  const statusAfterPass = await web.call('/deepsale/api/v1/status')
  const funnelAfterPass = statusAfterPass.json.status.funnel
  check('scene 2: funnel 2 pending / 1 push / 0 tasks / 0 cards', funnelAfterPass.pending_review === 2 && funnelAfterPass.pending_push === 1 && funnelAfterPass.pending_delivery_tasks === 0 && funnelAfterPass.delivered_cards === 0, funnelAfterPass)
  const dbAfterPass = await snapshot(files.db, join(root, 'db-after-pass.json'))
  check('scene 2: SQLite agrees (one human pass, no card, no task)', dbAfterPass.leads && dbAfterPass.leads.find((lead) => lead.code === markedLead.lead_code).decision === 'pass' && dbAfterPass.delivery_tasks.length === 0 && dbAfterPass.deliveries.length === 0, { lead: dbAfterPass.leads && dbAfterPass.leads.find((lead) => lead.code === markedLead.lead_code), tasks: dbAfterPass.delivery_tasks && dbAfterPass.delivery_tasks.length })

  // 4. Restart both processes: the decision and the identity survive.
  await stopChild(web.child)
  const enginePort = Number(engine.record.port)
  const engineNonce = engine.record.start_nonce
  await stopChild(engine.child)
  await sleep(200)
  const engineTwo = await startEngine(instance, logs, 'engine-alpha-restart', 'self-hosted', 'default', engineNonce)
  children.push(engineTwo.child)
  // The restart may reuse the same port; wait for a different start either way.
  for (let attempt = 0; attempt < 100 && String(engineTwo.record.start_nonce) === String(engineNonce); attempt += 1) {
    await sleep(50)
    const again = readJson(files.service)
    if (again && String(again.start_nonce) !== String(engineNonce)) engineTwo.record = again
  }
  const webTwo = await startDshWeb({
    dshLauncher: launcher,
    home,
    agents,
    logs,
    name: 'dsh-web-alpha-restart',
    env: pluginEnv(workspaceBase, engineTwo.record.workspace, engineTwo.record.client),
  })
  children.push(webTwo.child)
  await sleep(1200)
  const statusRestart = await webTwo.call('/deepsale/api/v1/status')
  const funnelRestart = statusRestart.json.status.funnel
  check('scene 3: after restarting host and engine the decision is unchanged', funnelRestart.pending_review === 2 && funnelRestart.pending_push === 1 && funnelRestart.delivered_cards === 0, funnelRestart)
  const activationTwo = tail(join(logs, 'dsh-web-alpha-restart.out.log'), 4000)
  check('scene 3: the restarted host loads the plugin again', activationTwo.includes('[deepsale] plugin active'), activationTwo.split('\n').slice(-3).join('\n'))

  // 5. Kill the engine; a lookalike holds the configured port.
  const lookalikePort = Number(engineTwo.record.port)
  await stopChild(engineTwo.child)
  await sleep(250)
  const seen = { challenge: 0, credential: 0, business: 0 }
  const lookalike = createServer((req, res) => {
    if (req.url && req.url.startsWith('/challenge')) seen.challenge += 1
    if (req.headers['x-instance-token']) seen.credential += 1
    if (req.url && !req.url.startsWith('/challenge')) seen.business += 1
    req.resume()
    req.on('end', () => {
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end('{"ok":true}')
    })
  })
  let bound = false
  for (let attempt = 0; attempt < 30 && !bound; attempt += 1) {
    bound = await new Promise((done) => {
      const onError = () => {
        lookalike.removeListener('listening', onListening)
        done(false)
      }
      const onListening = () => {
        lookalike.removeListener('error', onError)
        done(true)
      }
      lookalike.once('error', onError)
      lookalike.once('listening', onListening)
      lookalike.listen(lookalikePort, '127.0.0.1')
    })
    if (!bound) await sleep(120)
  }
  check('scene 3: lookalike holds the engine port', bound, { port: lookalikePort })
  const refused = await webTwo.call('/deepsale/api/v1/status')
  check('scene 3: host route reports the identity mismatch instead of success', refused.status === 502 && refused.json && refused.json.error === 'identity_mismatch', { status: refused.status, body: refused.json })
  const refusedReview = await webTwo.call( '/deepsale/api/v1/leads/' + encodeURIComponent(markedLead.lead_code) + '/review', {
    method: 'POST',
    body: { actor: 'human', decision: 'reject' },
  })
  check('scene 3: no review reaches the lookalike', refusedReview.status === 502, { status: refusedReview.status })
  check('scene 3: lookalike received zero credential requests', seen.credential === 0, seen)
  check('scene 3: lookalike received zero business requests', seen.business === 0, seen)
  await new Promise((done) => lookalike.close(done))

  const engineThree = await startEngine(instance, logs, 'engine-alpha-restored', 'self-hosted', 'default', engineTwo.record.start_nonce)
  children.push(engineThree.child)
  const statusRestored = await webTwo.call('/deepsale/api/v1/status')
  const funnelRestored = statusRestored.json.status.funnel
  check('scene 3: restored engine keeps the original decision', funnelRestored.pending_review === 2 && funnelRestored.pending_push === 1, funnelRestored)
  const dbRestored = await snapshot(files.db, join(root, 'db-restored.json'))
  check('scene 3: the refused reject wrote nothing', dbRestored.leads.filter((lead) => lead.decision === 'reject').length === 0 && dbRestored.leads.find((lead) => lead.code === markedLead.lead_code).decision === 'pass', dbRestored.leads)

  // 6. A second client on its own host directory: same number, different decision.
  const homeBeta = join(root, 'dsh-home-beta')
  const agentsBeta = join(root, 'dsh-agents-beta')
  mkdirSync(homeBeta, { recursive: true })
  mkdirSync(agentsBeta, { recursive: true })
  const installBetaCommand = dshCommand(launcher, ['plugin', '--profile', 'web', 'add', join(repo, 'plugin')])
  const installBeta = await runCommand(installBetaCommand.command, installBetaCommand.args, {
    cwd: join(repo, 'plugin'),
    env: { ...dshEnv, DSH_HOME: homeBeta, DSH_AGENTS_HOME: agentsBeta },
    logRoot: logs,
    name: 'plugin-add-beta',
    shell: launcher.shell,
  })
  check('scene 4: the second host directory installs the plugin', installBeta === 0, { code: installBeta })
  const engineBeta = await startEngine(instance, logs, 'engine-beta', 'agency', 'client_beta')
  children.push(engineBeta.child)
  const webBeta = await startDshWeb({
    dshLauncher: launcher,
    home: homeBeta,
    agents: agentsBeta,
    logs,
    name: 'dsh-web-beta',
    env: pluginEnv(engineBeta.files.base, engineBeta.record.workspace, engineBeta.record.client),
  })
  children.push(webBeta.child)
  await sleep(1200)
  const betaRun = await webBeta.call('/deepsale/api/v1/batches/run', { method: 'POST', body: { marker: 'BETA-HOST-MARK' } })
  check('scene 4: beta runs its own batch', betaRun.status === 200 && betaRun.json.lead_codes.length === 6, betaRun.json && betaRun.json.lead_codes)
  const betaLeads = await webBeta.call('/deepsale/api/v1/leads')
  const betaLead = (betaLeads.json.leads || [])[0]
  const alphaLeads = await webTwo.call('/deepsale/api/v1/leads')
  const alphaLead = (alphaLeads.json.leads || [])[0]
  check('scene 4: both clients hold the same lead number', betaLead && alphaLead && betaLead.lead_code === alphaLead.lead_code, { alpha: alphaLead && alphaLead.lead_code, beta: betaLead && betaLead.lead_code })
  check('scene 4: the two same-numbered leads are different material', betaLead && alphaLead && betaLead.text !== alphaLead.text, { alpha: alphaLead && alphaLead.text.slice(-22), beta: betaLead && betaLead.text.slice(-22) })
  const betaTarget = (betaLeads.json.leads || []).find((lead) => lead.state === 'pending_review')
  const betaReject = await webBeta.call('/deepsale/api/v1/leads/' + encodeURIComponent(betaTarget.lead_code) + '/review', { method: 'POST', body: { actor: 'human', decision: 'reject' } })
  check('scene 4: beta rejects its own lead', betaReject.status === 200 && betaReject.json.lead.state === 'rejected_human', betaReject.json && betaReject.json.lead)
  const alphaAfterBeta = await webTwo.call('/deepsale/api/v1/status')
  check('scene 4: alpha keeps its own pass and its own funnel', alphaAfterBeta.json.status.funnel.approved === 1 && alphaAfterBeta.json.status.funnel.rejected_human === 0, alphaAfterBeta.json.status.funnel)
  const crossWorkspace = await webBeta.call('/deepsale/api/v1/status?workspace=' + encodeURIComponent(engineThree.record.workspace))
  check('scene 4: beta naming alpha workspace is refused', crossWorkspace.status === 403 && crossWorkspace.json.error === 'workspace_mismatch', { status: crossWorkspace.status })
  const crossClient = await webBeta.call('/deepsale/api/v1/leads?client=' + encodeURIComponent(engineThree.record.client))
  check('scene 4: beta naming alpha client is refused', crossClient.status === 403 && crossClient.json.error === 'client_mismatch', { status: crossClient.status })
  const betaDb = await snapshot(engineBeta.files.db, join(root, 'db-beta.json'))
  const alphaDb = await snapshot(files.db, join(root, 'db-alpha.json'))
  check('scene 4: both databases hold only their own decision', betaDb.leads.filter((lead) => lead.decision === 'reject').length === 1 && alphaDb.leads.filter((lead) => lead.decision === 'reject').length === 0, { beta: betaDb.leads, alpha: alphaDb.leads })
  check('scene 4: no card and no outbound task anywhere', [alphaDb, betaDb].every((database) => database.delivery_tasks.length === 0 && database.deliveries.length === 0), null)

  // 5. Phase 2A offline flow through the real DSH host proxy: packs, workspace,
  // readiness, async runs (complete + stop), rejudge, review reasons,
  // preferences, simulated execute/feedback and real exports.
  const packsHost = await webTwo.call('/deepsale/api/v1/packs')
  check(
    'scene 5: packs discovery through real host lists builtin packs without templates',
    packsHost.status === 200 &&
      packsHost.json.packs.some((item) => item.name === 'design' && item.source === 'builtin') &&
      packsHost.json.packs.some((item) => item.name === 'travel' && item.source === 'builtin') &&
      packsHost.json.packs.every((item) => !item.name.startsWith('_') && !item.name.includes('template')),
    packsHost.status,
  )
  const workspaceHost = await webTwo.call('/deepsale/api/v1/workspace')
  check(
    'scene 5: workspace keeps identity string and exposes copyable storage paths',
    workspaceHost.status === 200 &&
      workspaceHost.json.workspace === engineThree.record.workspace &&
      workspaceHost.json.storage.base_dir === workspaceBase &&
      workspaceHost.json.storage.db_path.endsWith('deepsale.db') &&
      workspaceHost.json.storage.db_size_bytes > 0 &&
      workspaceHost.json.paths.length >= 3,
    workspaceHost.json && workspaceHost.json.storage,
  )
  const readinessHost = await webTwo.call('/deepsale/api/v1/readiness')
  check(
    'scene 5: readiness truthfully reports offline sample mode and unconfigured real integrations',
    readinessHost.status === 200 &&
      readinessHost.json.sample_mode === true &&
      readinessHost.json.real_integrations_ready === false &&
      readinessHost.json.risk.status === 'closed' &&
      readinessHost.json.sources.some((item) => item.id === 'bsk' && item.available === false) &&
      readinessHost.json.sinks.every((item) => item.real_outbound !== true),
    readinessHost.json && readinessHost.json.sources,
  )
  const forbiddenSource = await webTwo.call('/deepsale/api/v1/runs', {
    method: 'POST',
    body: { pack: { name: 'design', version: '1.0.0' }, source: 'tikhub' },
  })
  check(
    'scene 5: real paid source claim is refused by the host route',
    forbiddenSource.status === 400 && forbiddenSource.json.error === 'source_not_available',
    forbiddenSource.json,
  )
  const travelStarted = await webTwo.call('/deepsale/api/v1/runs', {
    method: 'POST',
    body: { pack: { name: 'travel', version: '1.0.0' }, source: 'sample', marker: 'DSH2A-TRAVEL', goal: '真宿主旅游样例' },
  })
  check(
    'scene 5: async run returns run_id immediately through host proxy',
    travelStarted.status === 200 &&
      /^run-[0-9a-f]+$/.test(travelStarted.json.run_id) &&
      ['queued', 'running'].includes(travelStarted.json.run.status),
    travelStarted.json && travelStarted.json.run,
  )
  let travelRunId = travelStarted.json.run_id
  let travelRunDoc = null
  for (let attempt = 0; attempt < 220; attempt += 1) {
    const answer = await webTwo.call('/deepsale/api/v1/runs/' + encodeURIComponent(travelRunId))
    if (answer.status === 200) {
      travelRunDoc = answer.json.run
      if (['completed', 'stopped', 'failed', 'interrupted'].includes(travelRunDoc.status)) break
    }
    await sleep(60)
  }
  check(
    'scene 5: travel sample run completes with 2 positive / 2 negative / 1 failure',
    travelRunDoc &&
      travelRunDoc.status === 'completed' &&
      travelRunDoc.counts.pending_review === 2 &&
      travelRunDoc.counts.rejected === 2 &&
      travelRunDoc.counts.needs_rejudge === 1 &&
      travelRunDoc.pack.name === 'travel',
    travelRunDoc && { status: travelRunDoc.status, counts: travelRunDoc.counts },
  )
  const stopStarted = await webTwo.call('/deepsale/api/v1/runs', {
    method: 'POST',
    body: { pack: { name: 'design', version: '1.0.0' }, source: 'sample', marker: 'DSH2A-STOP', goal: '真宿主停止' },
  })
  const stopRunId = stopStarted.json.run_id
  for (let attempt = 0; attempt < 160; attempt += 1) {
    const answer = await webTwo.call('/deepsale/api/v1/runs/' + encodeURIComponent(stopRunId))
    if (answer.status === 200 && answer.json.run.status === 'running' && answer.json.run.counts.judged_total >= 1) break
    await sleep(25)
  }
  const stopAnswer = await webTwo.call('/deepsale/api/v1/runs/' + encodeURIComponent(stopRunId) + '/stop', {
    method: 'POST',
    body: {},
  })
  let stoppedRunDoc = null
  for (let attempt = 0; attempt < 160; attempt += 1) {
    const answer = await webTwo.call('/deepsale/api/v1/runs/' + encodeURIComponent(stopRunId))
    if (answer.status === 200) {
      stoppedRunDoc = answer.json.run
      if (!['queued', 'running'].includes(stoppedRunDoc.status)) break
    }
    await sleep(30)
  }
  check(
    'scene 5: stop mid-way is explicit with partial counts',
    stopAnswer.status === 200 &&
      stoppedRunDoc &&
      stoppedRunDoc.status === 'stopped' &&
      stoppedRunDoc.stage === 'stopped' &&
      stoppedRunDoc.counts.judged_total >= 1 &&
      stoppedRunDoc.counts.judged_total < 5,
    stoppedRunDoc && { status: stoppedRunDoc.status, counts: stoppedRunDoc.counts },
  )
  const queueHost = await webTwo.call('/deepsale/api/v1/rejudge/queue')
  const travelQueueItem =
    queueHost.status === 200 && queueHost.json.queue
      ? queueHost.json.queue.find((item) => item.task_id === travelRunDoc.task_id)
      : null
  check(
    'scene 5: rejudge queue lists the technical failure only',
    queueHost.status === 200 &&
      queueHost.json.queue.every((item) => item.error_code === 'JUDGE_TIMEOUT') &&
      Boolean(travelQueueItem) &&
      travelQueueItem.pack.name === 'travel',
    queueHost.json && queueHost.json.queue.map((item) => item.error_code),
  )
  const rejudgeHost = await webTwo.call('/deepsale/api/v1/rejudge/run', { method: 'POST', body: {} })
  const travelRejudge =
    rejudgeHost.status === 200 && rejudgeHost.json.results
      ? rejudgeHost.json.results.find((item) => item.task_id === travelRunDoc.task_id)
      : null
  check(
    'scene 5: rejudge writes back the recovered technical failure',
    rejudgeHost.status === 200 &&
      travelRejudge &&
      travelRejudge.status === 'rewritten' &&
      travelRejudge.disposition === 'pending_review' &&
      rejudgeHost.json.remaining >= 0,
    rejudgeHost.json,
  )
  const travelPendingLeads = await webTwo.call('/deepsale/api/v1/leads?state=pending_review&task_id=' + encodeURIComponent(travelRunDoc.task_id))
  const pendingHostList = (travelPendingLeads.json && travelPendingLeads.json.leads) || []
  check('scene 5: travel pending leads are pack-filtered', travelPendingLeads.status === 200 && pendingHostList.length === 3 && pendingHostList.every((lead) => lead.pack_name === 'travel'), pendingHostList.length)
  const hostPass = pendingHostList[0]
  const hostRejectA = pendingHostList[1]
  const hostRejectB = pendingHostList[2]
  const hostReview = await webTwo.call('/deepsale/api/v1/leads/' + encodeURIComponent(hostPass.lead_code) + '/review', {
    method: 'POST',
    body: { actor: 'human', scope: 'review_only', decision: 'pass', task_id: hostPass.task_id, content_revision: hostPass.content_revision },
  })
  check(
    'scene 5: normal pass stays review_only with no implicit authorization',
    hostReview.status === 200 &&
      hostReview.json.decision.scope === 'review_only' &&
      hostReview.json.decision.authorization_id === null &&
      hostReview.json.funnel.pending_push === 1 &&
      hostReview.json.funnel.pending_delivery_tasks === 0,
    hostReview.json && hostReview.json.decision,
  )
  for (const lead of [hostRejectA, hostRejectB]) {
    const rejected = await webTwo.call('/deepsale/api/v1/leads/' + encodeURIComponent(lead.lead_code) + '/review', {
      method: 'POST',
      body: { actor: 'human', decision: 'reject', task_id: lead.task_id, content_revision: lead.content_revision, reason_code: 'advertising', reason_text: '同行广告' },
    })
    check('scene 5: quick reject reason stored for ' + lead.lead_code, rejected.status === 200 && rejected.json.lead.decision.reason_code === 'advertising' && rejected.json.lead.decision.reason_text === '同行广告', rejected.json && rejected.json.lead.decision)
  }
  const hostPref = await webTwo.call('/deepsale/api/v1/packs/travel/preferences?version=1.0.0')
  const hostSuggestion = hostPref.status === 200 && hostPref.json.suggestions.find((item) => item.label === '同行广告')
  check(
    'scene 5: suggestions recomputed server-side with threshold and denoise',
    hostPref.status === 200 && hostPref.json.suggestions.length === 1 && hostSuggestion && hostSuggestion.count === 2 && hostSuggestion.apply_mode === 'explicit_only',
    hostPref.json && hostPref.json.suggestions,
  )
  const hostNoSelection = await webTwo.call('/deepsale/api/v1/packs/travel/suggestions/confirm?version=1.0.0', {
    method: 'POST',
    body: { actor: 'human', confirm: true },
  })
  check('scene 5: omitted suggestion selection is refused', hostNoSelection.status === 400 && hostNoSelection.json.error === 'selected_suggestions_required', hostNoSelection.json)
  const hostConfirm = await webTwo.call('/deepsale/api/v1/packs/travel/suggestions/confirm?version=1.0.0', {
    method: 'POST',
    body: {
      actor: 'human',
      confirm: true,
      selected_suggestions: [hostSuggestion.suggestion_id],
      profile: { pending_suggestions: [{ suggestion_id: 'forged', hint_text: '伪造提示' }] },
    },
  })
  check(
    'scene 5: explicit suggestion id applied with explicit-only guard; forged profile ignored',
    hostConfirm.status === 200 &&
      hostConfirm.json.applied === true &&
      hostConfirm.json.overrides.feedback_hints.length === 1 &&
      hostConfirm.json.overrides.feedback_hints[0].includes('显式命中才排除') &&
      hostConfirm.json.overrides.feedback_hints[0].includes('绝不拒单') &&
      !JSON.stringify(hostConfirm.json).includes('伪造提示'),
    hostConfirm.json && hostConfirm.json.overrides,
  )
  const hostPrefsSaved = await webTwo.call('/deepsale/api/v1/packs/travel/preferences?version=1.0.0', {
    method: 'POST',
    body: { actor: 'human', confirm: true, preferences: { work_mode: 'remote_only', contract_entity: 'individual_only', excluded_subtypes: ['低价拼团'], min_budget_note: '预算明确低于3000元', extra_exclusions: [] } },
  })
  check(
    'scene 5: five preferences saved with baseline priority and cap',
    hostPrefsSaved.status === 200 &&
      hostPrefsSaved.json.applied === true &&
      hostPrefsSaved.json.overrides.feedback_hints.length === 5 &&
      hostPrefsSaved.json.overrides.feedback_hints.slice(0, 4).every((hint) => hint.startsWith('客户私有偏好（显式命中才排除）：')) &&
      hostPrefsSaved.json.overrides.feedback_hints[4].includes('同行广告'),
    hostPrefsSaved.json && hostPrefsSaved.json.overrides.feedback_hints,
  )
  const hostPendingAuth = await webTwo.call('/deepsale/api/v1/deliveries/authorize', {
    method: 'POST',
    body: { actor: 'human', confirm: true, lead_code: hostPass.lead_code, target: 'simulated_local', scope: 'im_card', content_revision: hostPass.content_revision, execute: false },
  })
  check('scene 5: authorize execute:false queues a pending simulated delivery', hostPendingAuth.status === 200 && hostPendingAuth.json.status === 'authorized' && hostPendingAuth.json.simulated === true && hostPendingAuth.json.real_outbound === false, hostPendingAuth.json && hostPendingAuth.json.status)
  const hostTaskRef = hostPendingAuth.json.task_ref
  const hostNoConfirm = await webTwo.call('/deepsale/api/v1/deliveries/' + encodeURIComponent(hostTaskRef) + '/execute', {
    method: 'POST',
    body: { actor: 'human' },
  })
  check('scene 5: execute without explicit boolean confirm is refused', hostNoConfirm.status === 400 && hostNoConfirm.json.error === 'confirm_required', hostNoConfirm.json)
  const hostNoActor = await webTwo.call('/deepsale/api/v1/deliveries/' + encodeURIComponent(hostTaskRef) + '/execute', {
    method: 'POST',
    body: { confirm: true },
  })
  check('scene 5: execute without human actor is refused', hostNoActor.status === 403 && hostNoActor.json.error === 'unauthorized_actor', hostNoActor.json)
  const hostExecuted = await webTwo.call('/deepsale/api/v1/deliveries/' + encodeURIComponent(hostTaskRef) + '/execute', {
    method: 'POST',
    body: { actor: 'human', confirm: true, target: 'simulated_local', content_revision: hostPass.content_revision },
  })
  check(
    'scene 5: confirmed execute delivers only at the local simulated sink',
    hostExecuted.status === 200 &&
      hostExecuted.json.status === 'delivered' &&
      hostExecuted.json.simulated === true &&
      hostExecuted.json.real_outbound === false &&
      hostExecuted.json.delivery.target === 'simulated_local',
    hostExecuted.json && hostExecuted.json.delivery,
  )
  const hostDeliveryRef = hostExecuted.json.delivery_ref
  const hostFeedbackA = await webTwo.call('/deepsale/api/v1/deliveries/' + encodeURIComponent(hostDeliveryRef) + '/feedback', {
    method: 'POST',
    body: { actor: 'human', reply: 'A' },
  })
  const hostFeedbackD = await webTwo.call('/deepsale/api/v1/deliveries/' + encodeURIComponent(hostDeliveryRef) + '/feedback', {
    method: 'POST',
    body: { actor: 'human', reply: 'D' },
  })
  check(
    'scene 5: feedback A not deal, D deal and funnel dedupe',
    hostFeedbackA.status === 200 &&
      hostFeedbackA.json.funnel.feedback.A === 1 &&
      hostFeedbackA.json.funnel.feedback.D === 0 &&
      hostFeedbackD.status === 200 &&
      hostFeedbackD.json.feedback.updated === true &&
      hostFeedbackD.json.funnel.feedback.A === 0 &&
      hostFeedbackD.json.funnel.feedback.D === 1,
    { a: hostFeedbackA.json && hostFeedbackA.json.funnel.feedback, d: hostFeedbackD.json && hostFeedbackD.json.funnel.feedback },
  )
  const hostExported = await webTwo.call('/deepsale/api/v1/export', {
    method: 'POST',
    body: { format: 'both', basename: 'dsh-host-2a' },
  })
  const hostWorkspace = await webTwo.call('/deepsale/api/v1/workspace')
  const hostCsvPath = join(workspaceBase, 'exports', 'dsh-host-2a.csv')
  const hostHtmlPath = join(workspaceBase, 'exports', 'dsh-host-2a.html')
  check(
    'scene 5: CSV/HTML exports are real files and appear in workspace history',
    hostExported.status === 200 &&
      existsSync(hostCsvPath) &&
      existsSync(hostHtmlPath) &&
      readFileSync(hostCsvPath, 'utf8').includes(hostPass.lead_code) &&
      !readFileSync(hostHtmlPath, 'utf8').toLowerCase().includes('<script') &&
      hostWorkspace.status === 200 &&
      hostWorkspace.json.exports.length === 2 &&
      hostWorkspace.json.exports.every((entry) => entry.exists && entry.size_bytes > 0),
    hostWorkspace.json && hostWorkspace.json.exports,
  )
  const hostDbFinal = await snapshot(files.db, join(root, 'db-2a-final.json'))
  check(
    'scene 5: SQLite agrees on simulated delivery, feedback, runs and reject reasons',
    hostDbFinal.deliveries.length === 1 &&
      hostDbFinal.deliveries[0].target === 'simulated_local' &&
      hostDbFinal.feedback_events.length === 1 &&
      hostDbFinal.runs.some((run) => run.status === 'completed') &&
      hostDbFinal.runs.some((run) => run.status === 'stopped') &&
      hostDbFinal.leads.some((lead) => lead.reason_code === 'advertising' && lead.reason_text === '同行广告'),
    { deliveries: hostDbFinal.deliveries, feedback: hostDbFinal.feedback_events, runs: hostDbFinal.runs.map((run) => run.status) },
  )

  // 7. Shut down and confirm nothing is left listening.
  for (const child of children.reverse()) {
    await stopChild(child)
  }
  const leftovers = []
  const portsToCheck = [Number(web.url.port), Number(webTwo.url.port), Number(webBeta.url.port), lookalikePort]
  for (const port of portsToCheck) {
    let closed = false
    for (let attempt = 0; attempt < 40 && !closed; attempt += 1) {
      closed = await new Promise((done) => {
        const socket = new net.Socket()
        socket.once('connect', () => {
          socket.destroy()
          done(false)
        })
        socket.once('error', () => done(true))
        socket.connect(port, '127.0.0.1')
      })
      if (!closed) await sleep(150)
    }
    if (!closed) leftovers.push(port)
  }
  check('shutdown: no test process still answers', leftovers.length === 0, leftovers)
  redactLogFiles(logs)

  const summary = {
    schema: 'deepsale.p1e.host-proof/1',
    generated_at: new Date().toISOString(),
    dsh: { version: dshVersion, releases: 'web profile, isolated DSH_HOME/DSH_AGENTS_HOME', plugin: '@deepsale/dsh-plugin@0.1.0' },
    isolation: {
      dsh_home: 'run-local',
      dsh_agents_home: 'run-local',
      engine_root: 'run-local',
      reserved_port_contacted: false,
      private_engine_contacted: false,
    },
    ports: { dsh_web: [Number(web.url.port), Number(webTwo.url.port), Number(webBeta.url.port)], engine: [enginePort, lookalikePort, Number(engineThree.record.port), Number(engineBeta.record.port)] },
    scenarios: {
      one_empty_workspace_marked_batch: { marker, batch_id: run.batch_id, lead_codes: run.lead_codes, funnel: run.funnel },
      two_sidebar_only_pass: { lead: markedLead.lead_code, funnel: funnelAfterPass, sqlite: { decision: 'pass', actor: 'human', scope: 'review_only', delivery_tasks: 0, deliveries: 0 } },
      three_restart_and_lookalike: { funnel_after_restart: funnelRestart, refused_status: refused.status, refused_code: refused.json && refused.json.error, lookalike: seen, funnel_after_restore: funnelRestored },
      four_two_clients: { lead_code: alphaLead.lead_code, alpha_decision: 'pass', beta_decision: 'reject', cross_workspace: crossWorkspace.status, cross_client: crossClient.status },
    },
    checks,
    failures,
    ok: failures === 0,
  }
  const safeSummary = redactDeep(summary)
  writeFileSync(join(root, 'host_proof.json'), JSON.stringify(safeSummary, null, 2) + '\n', 'utf8')
  process.stdout.write(JSON.stringify({ ok: summary.ok, failures, checks: checks.length }, null, 2) + '\n')
  process.exitCode = summary.ok ? 0 : 1
}

main().catch(async (error) => {
  process.stderr.write('dsh-host-proof failed: ' + String((error && error.stack) || error) + '\n')
  for (const child of children) {
    try {
      await stopChild(child)
    } catch (cleanupError) {
      /* keep the original failure */
    }
  }
  try {
    redactLogFiles(logRoot)
  } catch (cleanupError) {
    /* keep the original failure */
  }
  process.exitCode = 1
})
