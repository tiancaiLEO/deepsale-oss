/* Built by plugin/scripts/build-client.mjs from plugin/src/client/index.js.
 * Do not edit: run npm run build (or node plugin/scripts/build-client.mjs). */
window.__ModuleLoader__.load({id:"@deepsale/dsh-plugin",factory:require=>{var module={exports:{}};var exports=module.exports;
Object.defineProperty(exports,Symbol.toStringTag,{value:"Module"});
/**
 * DeepSale OSS sidebar panel (Phase 2A five-view local console).
 *
 * This module is the *body* of the browser plugin: the build wraps it in the
 * host's module-loader registration shell and hands it the host's own
 * `require`. It talks to exactly one place — this origin's `/deepsale/api/*`
 * proxy — so the browser never learns the engine port and can never reach
 * another installation. There is no external script, style or CDN reference in
 * this file.
 *
 * The build sets the registration id once from package.json; this body must not
 * know it.
 */

const React = require('react')

const h = React.createElement

const PANEL_ID = '@deepsale/dsh-plugin'
const API = '/deepsale/api/v1'
const STYLE_ID = 'deepsale-oss-root'

const VIEWS = [
  { id: 'tasks', label: '任务' },
  { id: 'review', label: '待审核' },
  { id: 'push', label: '待推送' },
  { id: 'leads', label: '线索库' },
  { id: 'insights', label: '看板与设置' },
]

const STATES = [
  { value: '', label: '全部状态' },
  { value: 'pending_review', label: '待审核' },
  { value: 'needs_rejudge', label: '待重判' },
  { value: 'unresolved', label: '未判定/中止' },
  { value: 'rejected_auto', label: '自动拒绝' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected_human', label: '人工拒绝' },
]

const QUICK_REJECT_REASONS = [
  { code: 'advertising', label: '同行广告' },
  { code: 'fulltime_job', label: '全职求职' },
  { code: 'city_mismatch', label: '非目标城市' },
  { code: 'expired', label: '过期' },
  { code: 'budget_mismatch', label: '预算不符' },
]

const DELIVERY_STATUS_LABELS = {
  awaiting_authorize: '待推送（尚未授权）',
  pending_execute: '已授权待执行（本地模拟）',
  sending: '模拟发送中',
  delivered: '已模拟交付（无真实外发）',
  failed: '模拟发送失败（可重试）',
  needs_reconcile: '待核对（禁止盲发）',
  revoked: '已取消/撤销',
  blocked: '已阻断',
}

const STAGE_LABELS = {
  queued: '排队中',
  preparing: '准备中',
  fetching: '抓取中',
  ingesting: '入库中',
  judging: '预筛与判官中',
  completed: '已完成',
  stopped: '已停止',
  failed: '失败',
  interrupted: '已中断（服务重启/停止）',
  running: '运行中',
  circuit_open: '已熔断（需人工恢复）',
  budget_exhausted: '预算耗尽已停止',
}

const SOURCE_LABELS = {
  sample: '离线样例',
  bsk: 'BSK 免费只读线',
  tikhub: 'TikHub 付费只读线',
}

const TIKHUB_SMALL_TRIAL_OPTIONS = {
  max_queries: 1,
  max_notes: 2,
  max_pages: 1,
  include_comments: true,
  max_comments: 20,
  max_requests: 5,
  max_retries: 0,
}

const TIKHUB_SMALL_TRIAL_SINGLE_OPTIONS = {
  max_queries: 1,
  max_notes: 1,
  max_pages: 1,
  include_comments: true,
  max_comments: 4,
  max_requests: 3,
  max_retries: 0,
}

const SOURCE_STATUS_LABELS = {
  ready: '可用',
  disabled: '默认关闭',
  not_configured: '未配置',
  credential_missing: '缺少凭据',
  budget_missing: '缺少预算',
  budget_below_unit_cost: '预算低于单次成本',
  unit_cost_invalid: '单次成本配置异常',
  risk_wall: '风控熔断（需人工恢复）',
  cooldown: '失败冷却中',
  load_cap_reached: '已达加载总上限',
  batch_cooldown: '批间冷却中',
  state_abnormal: '状态异常（不放行）',
}

function sourceStatusLabel(source, riskWalled) {
  if (riskWalled) return SOURCE_STATUS_LABELS.risk_wall
  if (!source) return '未知'
  if (source.available) return '可用'
  return SOURCE_STATUS_LABELS[source.status] || String(source.status || '不可用')
}

function bskLimitsHint(limits) {
  if (!limits || typeof limits !== 'object') {
    return '；只读公开搜索、详情与首屏评论，不翻页不重试。'
  }
  const parts = []
  if (limits.max_searches_per_round !== undefined) {
    parts.push('每轮至多 ' + String(limits.max_searches_per_round) + ' 次搜索')
  }
  if (limits.max_details_per_round !== undefined) {
    parts.push(String(limits.max_details_per_round) + ' 篇详情')
  }
  if (limits.max_comments !== undefined) {
    parts.push(String(limits.max_comments) + ' 条首屏评论')
  }
  if (limits.min_batch_interval_s !== undefined) {
    parts.push('批间间隔 ' + String(limits.min_batch_interval_s) + 's')
  }
  if (limits.explicit_total_cap) {
    parts.push('累计上限 ' + String(limits.max_total_loads) + ' 次加载')
  } else if (limits.max_daily_loads !== undefined) {
    parts.push('每日上限 ' + String(limits.max_daily_loads) + ' 次加载')
  }
  if (limits.max_round_loads !== undefined) {
    parts.push('单轮上限 ' + String(limits.max_round_loads) + ' 次加载')
  }
  return (
    '；' +
    (parts.length ? parts.join(' / ') : '只读公开搜索、详情与首屏评论') +
    '，不翻页不重试。'
  )
}

function bskLimitsSummary(limits) {
  if (!limits || typeof limits !== 'object') return ''
  const usageLimit = limits.explicit_total_cap
    ? '累计上限 ' + String(limits.max_total_loads)
    : '每日上限 ' + String(limits.max_daily_loads)
  return (
    '限额：每轮至多 ' +
    String(limits.max_searches_per_round) +
    ' 次搜索 / ' +
    String(limits.max_details_per_round) +
    ' 篇详情 / ' +
    String(limits.max_comments) +
    ' 条首屏评论；批间间隔 ' +
    String(limits.min_batch_interval_s) +
    's；' +
    usageLimit +
    '；已加载 ' +
    String(limits.loads_used) +
    '/' +
    String(limits.max_total_loads) +
    (limits.loads_today !== undefined ? '（今日 ' + String(limits.loads_today) + '）' : '') +
    (limits.batch_cooldown_remaining_s
      ? '；批间剩余 ' + String(limits.batch_cooldown_remaining_s) + 's'
      : '') +
    (limits.failure_streak !== undefined
      ? '；环境失败 ' + String(limits.failure_streak) + '/' + String(limits.failure_threshold)
      : '')
  )
}

function riskWallActive(risk) {
  if (!risk || typeof risk !== 'object') return false
  return Boolean(
    risk.abnormal === true ||
      risk.wall === true ||
      risk.walled === true ||
      risk.tripped === true ||
      risk.can_resume === true ||
      risk.blocked_reason === 'wall',
  )
}

function riskResumable(risk) {
  if (!risk || typeof risk !== 'object') return false
  return Boolean(!risk.abnormal && risk.can_resume === true)
}

// The host main panel is a height-constrained flex column under an overflow-hidden
// ancestor, so the plugin root itself owns the bounded vertical scroll container.
const STYLE = `
#deepsale-oss-root { display: flex; flex-direction: column; flex: 1 1 auto; height: 100%; max-height: 100%; min-height: 0; overflow-x: hidden; overflow-y: auto; overscroll-behavior: contain; gap: 10px; padding: 10px; font-size: 12px; color: var(--dsw-alias-text-primary, #1f2933); box-sizing: border-box; width: 100%; max-width: 100%; overflow-wrap: anywhere; }
#deepsale-oss-root *, #deepsale-oss-root *::before, #deepsale-oss-root *::after { box-sizing: border-box; }
#deepsale-oss-root > * { flex-shrink: 0; }
#deepsale-oss-root .ds-card { border: 1px solid rgba(127, 127, 127, 0.28); border-radius: 8px; padding: 10px 12px; background: var(--dsw-alias-bg-secondary, transparent); display: flex; flex-direction: column; gap: 8px; min-width: 0; }
#deepsale-oss-root .ds-row { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; min-width: 0; }
#deepsale-oss-root .ds-col { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
#deepsale-oss-root .ds-muted { opacity: 0.72; }
#deepsale-oss-root .ds-title { font-weight: 600; font-size: 13px; }
#deepsale-oss-root .ds-subtitle { font-weight: 600; font-size: 12px; margin-top: 2px; }
#deepsale-oss-root .ds-chip { border: 1px solid rgba(127, 127, 127, 0.32); border-radius: 999px; padding: 1px 8px; font-size: 11px; max-width: 100%; }
#deepsale-oss-root .ds-chip-warn { border-color: #b54708; color: #b54708; }
#deepsale-oss-root .ds-chip-bad { border-color: #b42318; color: #b42318; }
#deepsale-oss-root .ds-chip-ok { border-color: #1a7f37; color: #1a7f37; }
#deepsale-oss-root .ds-ok { color: #1a7f37; }
#deepsale-oss-root .ds-bad { color: #b42318; font-weight: 600; }
#deepsale-oss-root .ds-warn { color: #b54708; }
#deepsale-oss-root .ds-error { border: 1px solid #b42318; border-radius: 8px; padding: 8px 10px; color: #b42318; background: rgba(180, 35, 24, 0.06); white-space: pre-wrap; }
#deepsale-oss-root .ds-notice { border: 1px solid rgba(31, 111, 235, 0.45); border-radius: 8px; padding: 8px 10px; background: rgba(31, 111, 235, 0.06); white-space: pre-wrap; }
#deepsale-oss-root .ds-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(86px, 1fr)); gap: 6px; }
#deepsale-oss-root .ds-metric { border: 1px solid rgba(127, 127, 127, 0.24); border-radius: 8px; padding: 6px 8px; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
#deepsale-oss-root .ds-metric b { font-size: 16px; }
#deepsale-oss-root input, #deepsale-oss-root select, #deepsale-oss-root textarea { flex: 1 1 130px; min-width: 0; max-width: 100%; padding: 5px 8px; border-radius: 6px; border: 1px solid rgba(127, 127, 127, 0.4); background: transparent; color: inherit; font: inherit; }
#deepsale-oss-root textarea { min-height: 54px; resize: vertical; width: 100%; }
#deepsale-oss-root button { padding: 5px 10px; border-radius: 6px; border: 1px solid rgba(127, 127, 127, 0.4); background: transparent; color: inherit; font: inherit; cursor: pointer; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
#deepsale-oss-root button[data-primary="true"] { border-color: #1f6feb; color: #1f6feb; font-weight: 600; }
#deepsale-oss-root button:disabled { opacity: 0.5; cursor: default; }
#deepsale-oss-root ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
#deepsale-oss-root li.ds-lead { border: 1px solid rgba(127, 127, 127, 0.24); border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; min-width: 0; }
#deepsale-oss-root .ds-lead-head { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
#deepsale-oss-root .ds-text { white-space: pre-wrap; line-height: 1.5; }
#deepsale-oss-root .ds-evidence { background: rgba(127, 127, 127, 0.10); border-radius: 6px; padding: 6px 8px; white-space: pre-wrap; line-height: 1.45; }
#deepsale-oss-root .ds-path { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 11px; white-space: pre-wrap; word-break: break-all; background: rgba(127, 127, 127, 0.10); border-radius: 6px; padding: 3px 6px; }
#deepsale-oss-root a { color: #1f6feb; word-break: break-all; }
#deepsale-oss-root .ds-split { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
#deepsale-oss-root .ds-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
#deepsale-oss-root .ds-tabs button[data-active="true"] { border-color: #1f6feb; color: #1f6feb; font-weight: 600; }
#deepsale-oss-root .ds-banner { border: 1px solid #b54708; border-radius: 8px; padding: 8px 10px; background: rgba(181, 71, 8, 0.06); display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
#deepsale-oss-root .ds-confirm { border: 1px dashed #1f6feb; border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; background: rgba(31, 111, 235, 0.04); }
#deepsale-oss-root .ds-pref-grid { display: flex; flex-direction: column; gap: 8px; }
#deepsale-oss-root .ds-field { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
#deepsale-oss-root .ds-check { display: flex; gap: 6px; align-items: flex-start; }
#deepsale-oss-root .ds-check input { flex: 0 0 auto; width: auto; min-width: 0; margin-top: 3px; }
#deepsale-oss-root .ds-prefs-list { display: flex; flex-direction: column; gap: 6px; }
@media (max-width: 560px) {
  #deepsale-oss-root { padding: 6px; gap: 8px; }
  #deepsale-oss-root .ds-card { padding: 8px; }
  #deepsale-oss-root .ds-tabs button { flex: 1 1 30%; padding: 6px 4px; }
  #deepsale-oss-root .ds-split { flex-direction: column; align-items: stretch; }
  #deepsale-oss-root .ds-split > button, #deepsale-oss-root .ds-row > button { flex: 1 1 auto; }
  #deepsale-oss-root .ds-grid { grid-template-columns: repeat(auto-fit, minmax(74px, 1fr)); }
}
`

function requestJson(path, options) {
  const init = options || {}
  init.headers = Object.assign({ Accept: 'application/json' }, init.headers || {})
  if (init.body !== undefined && typeof init.body !== 'string') {
    init.headers['Content-Type'] = 'application/json'
    init.body = JSON.stringify(init.body)
  }
  return fetch(path, init).then(async (response) => {
    let document = null
    try {
      document = await response.json()
    } catch (error) {
      document = null
    }
    if (!document || typeof document !== 'object') {
      throw new Error('返回体不是 JSON（HTTP ' + response.status + '）')
    }
    if (!response.ok || document.ok === false) {
      const reason = document.error || 'HTTP ' + response.status
      const detail = document.detail ? '：' + document.detail : ''
      throw new Error(String(reason) + detail)
    }
    return document
  })
}

function errorText(error) {
  const text = String((error && error.message) || error)
  if (
    text.includes('small_trial_quote_stale') ||
    text.includes('small_trial_quote_required') ||
    text.includes('small_trial_quote_invalid')
  ) {
    return text + '；请刷新页面确认最新单价与本批费用上限后重试'
  }
  if (text.includes('unauthorized_actor')) {
    return text + '；仅人工显式操作（actor=human）可解除熔断'
  }
  if (text.includes('risk_state_abnormal')) {
    return text + '；风险状态异常，按不放行处理，不会自动清理或重置'
  }
  return text
}

function formatAge(stamp) {
  if (!stamp) return ''
  return String(stamp).replace('T', ' ').replace(/\.\d+/, '')
}

function nextStopNotice(current, nextRuns) {
  if (!current || current.kind !== 'info' || !current.runId) return current
  const run = (nextRuns || []).find((entry) => entry.run_id === current.runId)
  if (!run) return current
  if (!['stopped', 'completed', 'failed', 'interrupted'].includes(run.status)) return current
  if (current.noticeKind === 'started' || String(current.text || '').startsWith('已启动')) {
    const labels = { stopped: '已停止', completed: '已完成', failed: '已失败', interrupted: '已中断' }
    return Object.assign({}, current, {
      text: '跑批 ' + current.runId + ' ' + (labels[run.status] || '已结束') + '（当前状态：' + run.status + '）',
      runStatus: run.status,
    })
  }
  return Object.assign({}, current, {
    text: '已请求停止 ' + current.runId + '（当前状态：' + run.status + '）',
    runStatus: run.status,
  })
}

function runPackKey(firstRun) {
  if (!firstRun || typeof firstRun !== 'object') return ''
  const packRef = firstRun.pack
  if (firstRun.pack_name && firstRun.pack_version) {
    return String(firstRun.pack_name) + '@' + String(firstRun.pack_version)
  }
  if (packRef && typeof packRef === 'object' && packRef.name && packRef.version) {
    return String(packRef.name) + '@' + String(packRef.version)
  }
  if (typeof packRef === 'string' && packRef.trim()) {
    return packRef.trim()
  }
  return ''
}

function packKeyOf(entry) {
  return entry && typeof entry === 'object' && entry.name && entry.version
    ? String(entry.name) + '@' + String(entry.version)
    : ''
}

function recentValidPackKey(runs, packs) {
  const available = new Set((packs || []).map(packKeyOf).filter(Boolean))
  for (const run of runs || []) {
    const key = runPackKey(run)
    if (key && available.has(key)) return key
  }
  return ''
}

function resolvePackSelection(current, packs, runs, scope) {
  const available = new Set((packs || []).map(packKeyOf).filter(Boolean))
  const currentKey =
    current && typeof current === 'object' ? String(current.key || '') : String(current || '')
  const currentSource =
    current && typeof current === 'object' ? String(current.source || '') : currentKey ? 'manual' : ''
  const currentScope = current && typeof current === 'object' ? String(current.scope || '') : ''
  const nextScope = String(scope || currentScope || '')
  const sameScope = !scope || !currentScope || currentScope === String(scope)
  if (currentKey && currentSource === 'manual' && available.has(currentKey) && sameScope) {
    return { key: currentKey, source: 'manual', scope: nextScope }
  }
  const recent = recentValidPackKey(runs, packs)
  if (recent) return { key: recent, source: 'recent', scope: nextScope }
  const fallback = (packs || []).map(packKeyOf).find(Boolean) || ''
  return fallback
    ? { key: fallback, source: 'fallback', scope: nextScope }
    : { key: '', source: '', scope: nextScope }
}

function panelPackKey(packs, preferredKey, localKey) {
  const available = new Set((packs || []).map(packKeyOf).filter(Boolean))
  if (preferredKey && available.has(preferredKey)) return preferredKey
  if (localKey && available.has(localKey)) return localKey
  return (packs || []).map(packKeyOf).find(Boolean) || ''
}

function resolveSmallTrialQuote(info, sourceCostCents, singleNote) {
  const baseValid = Boolean(
    info &&
      typeof info === 'object' &&
      info.include_comments === true &&
      info.max_retries === 0 &&
      info.max_queries === 1 &&
      info.max_pages === 1 &&
      Number.isInteger(info.max_notes) &&
      info.max_notes >= 1 &&
      info.max_notes <= 2 &&
      Number.isInteger(info.max_comments) &&
      info.max_comments >= 1 &&
      info.max_comments <= 20 &&
      Number.isInteger(info.max_requests) &&
      info.max_requests >= 1 &&
      info.max_requests <= 5 &&
      Number.isInteger(info.estimated_max_cost_cents) &&
      info.estimated_max_cost_cents > 0 &&
      Number.isInteger(sourceCostCents) &&
      sourceCostCents > 0 &&
      info.estimated_max_cost_cents === info.max_requests * sourceCostCents,
  )
  if (!baseValid) {
    return { consistent: false, caps: null, maxCostCents: null, singleNote: Boolean(singleNote) }
  }
  const requested = singleNote ? TIKHUB_SMALL_TRIAL_SINGLE_OPTIONS : TIKHUB_SMALL_TRIAL_OPTIONS
  const caps = {
    max_queries: Math.min(requested.max_queries, info.max_queries),
    max_notes: Math.min(requested.max_notes, info.max_notes),
    max_pages: Math.min(requested.max_pages, info.max_pages),
    include_comments: true,
    max_comments: Math.min(requested.max_comments, info.max_comments),
    max_requests: Math.min(requested.max_requests, info.max_requests),
    max_retries: Math.min(requested.max_retries, info.max_retries),
  }
  return {
    consistent: true,
    caps,
    maxCostCents: caps.max_requests * sourceCostCents,
    singleNote: Boolean(singleNote),
  }
}

function smallTrialSummaryText(quote, singleNote) {
  if (!quote || !quote.consistent || !quote.caps) {
    return '小批试跑限额信息缺失或与后端不一致，请刷新后重试；当前已阻止开跑。'
  }
  const caps = quote.caps
  return (
    (singleNote ? '精简单篇本批上限：' : '本批上限：') +
    String(caps.max_queries) +
    ' 次查询（' +
    String(caps.max_pages) +
    ' 页）、' +
    String(caps.max_notes) +
    ' 篇详情、每篇 1 次首屏评论（最多 ' +
    String(caps.max_comments) +
    ' 条/帖）；合计最多 ' +
    String(caps.max_requests) +
    ' 次请求、' +
    String(caps.max_retries) +
    ' 重试；预计最高费用 $' +
    (Number(quote.maxCostCents) / 100).toFixed(2) +
    '（' +
    String(quote.maxCostCents) +
    ' 美分）；首个技术错误即停止新增外发、不重试、不翻页；若首篇评论403或结构异常，仅产品缓存保留已付详情供后续补回，当批不写入该帖记录。'
  )
}

function smallTrialPayloadOptions(quote) {
  if (
    !quote ||
    !quote.consistent ||
    !quote.caps ||
    !Number.isInteger(quote.maxCostCents) ||
    quote.maxCostCents <= 0
  ) {
    return null
  }
  const smallCaps = quote.caps
  const maxCostCents = quote.maxCostCents
  return {
    small_trial: true,
    max_queries: smallCaps.max_queries,
    max_notes: smallCaps.max_notes,
    max_pages: smallCaps.max_pages,
    include_comments: smallCaps.include_comments,
    max_comments: smallCaps.max_comments,
    max_requests: smallCaps.max_requests,
    max_retries: smallCaps.max_retries,
    max_cost_cents: maxCostCents,
  }
}

function formatBytes(value) {
  const size = Number(value || 0)
  if (!Number.isFinite(size) || size < 0) return '0 B'
  if (size < 1024) return size + ' B'
  if (size < 1024 * 1024) return (size / 1024).toFixed(1) + ' KB'
  return (size / (1024 * 1024)).toFixed(2) + ' MB'
}

function safeSourceUrl(value) {
  if (typeof value !== 'string') return null
  const text = value.trim()
  return /^https?:\/\//i.test(text) ? text : null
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

function scopeKeyOf(workspace, client) {
  const workspaceText = workspace === undefined || workspace === null ? '' : String(workspace)
  const clientText = client === undefined || client === null ? '' : String(client)
  if (!workspaceText && !clientText) return ''
  return workspaceText + '::' + clientText
}

function scopeKeyFromDocuments(workspaceDocument, statusDocument) {
  const storage = (workspaceDocument && workspaceDocument.storage) || {}
  const workspace =
    storage.workspace !== undefined && storage.workspace !== null && storage.workspace !== ''
      ? storage.workspace
      : statusDocument && typeof statusDocument.workspace === 'string'
        ? statusDocument.workspace
        : ''
  const client =
    storage.client !== undefined && storage.client !== null && storage.client !== ''
      ? storage.client
      : statusDocument && typeof statusDocument.client === 'string'
        ? statusDocument.client
        : ''
  return scopeKeyOf(workspace, client)
}

function responseScopeMatches(scopeKey, document) {
  const current = String(scopeKey || '')
  if (!current || !document || typeof document !== 'object') return true
  const parts = current.split('::')
  const workspace = parts.shift() || ''
  const client = parts.join('::')
  const declaredWorkspace = document.workspace
  if (typeof declaredWorkspace === 'string' && declaredWorkspace && declaredWorkspace !== workspace) {
    return false
  }
  const declaredClient = document.client
  if (typeof declaredClient === 'string' && declaredClient && declaredClient !== client) {
    return false
  }
  return true
}

function copyText(text) {
  const value = String(text === undefined || text === null ? '' : text)
  if (!value) return Promise.reject(new Error('空内容'))
  if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    return navigator.clipboard.writeText(value).catch(() => fallbackCopy(value))
  }
  return fallbackCopy(value)
}

function fallbackCopy(value) {
  try {
    const area = document.createElement('textarea')
    area.value = value
    area.setAttribute('readonly', 'readonly')
    area.style.position = 'fixed'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const ok = document.execCommand('copy')
    document.body.removeChild(area)
    return ok ? Promise.resolve() : Promise.reject(new Error('copy failed'))
  } catch (error) {
    return Promise.reject(error)
  }
}

function Metric(props) {
  return h('div', { className: 'ds-metric' }, h('span', { className: 'ds-muted' }, props.label), h('b', null, String(props.value === undefined || props.value === null ? 0 : props.value)))
}

function CopyButton(props) {
  return h(
    'button',
    {
      type: 'button',
      'data-testid': props.testId || 'copy-path',
      disabled: props.busy,
      onClick: () => {
        copyText(props.value)
          .then(() => props.onCopied && props.onCopied(props.value))
          .catch((error) => props.onCopyError && props.onCopyError(errorText(error)))
      },
    },
    props.label || '复制路径',
  )
}

function safeLink(lead) {
  const sourceText = lead.source_url === undefined || lead.source_url === null ? '' : String(lead.source_url)
  if (!sourceText) return null
  const sourceHref = safeSourceUrl(sourceText)
  if (sourceHref) {
    return h('a', { href: sourceHref, target: '_blank', rel: 'noopener noreferrer' }, sourceText)
  }
  return h('span', { className: 'ds-muted' }, sourceText)
}

function ReviewActions(props) {
  const [customReason, setCustomReason] = React.useState('')
  const busy = Boolean(props.busy)
  const reject = (code, text) => {
    if (!props.onReview || busy) return
    props.onReview(props.lead, 'reject', code, text)
  }
  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-split' },
      h(
        'button',
        {
          type: 'button',
          'data-primary': 'true',
          'data-testid': 'review-pass',
          disabled: busy,
          onClick: () => props.onReview && props.onReview(props.lead, 'pass'),
        },
        '通过（仅审核，进入待推送）',
      ),
    ),
    h(
      'div',
      { className: 'ds-row' },
      h('span', { className: 'ds-muted' }, '快捷拒因：'),
      QUICK_REJECT_REASONS.map((item) =>
        h(
          'button',
          {
            key: item.code,
            type: 'button',
            'data-testid': 'quick-reject-' + item.code,
            disabled: busy,
            onClick: () => reject(item.code, item.label),
          },
          item.label,
        ),
      ),
    ),
    h(
      'div',
      { className: 'ds-split' },
      h('input', {
        value: customReason,
        'data-testid': 'custom-reject-input',
        placeholder: '自定义拒因（写入 reason_code=human_reject / reason_text）',
        onChange: (event) => setCustomReason(event.target.value),
      }),
      h(
        'button',
        {
          type: 'button',
          'data-testid': 'custom-reject-button',
          disabled: busy || !customReason.trim(),
          onClick: () => {
            const text = customReason.trim()
            if (!text) return
            reject('human_reject', text)
          },
        },
        '自定义拒绝',
      ),
    ),
  )
}

function LeadRow(props) {
  const lead = props.lead
  const extended = lead.extended && typeof lead.extended === 'object' ? lead.extended : null
  const claims = (lead.claims && lead.claims.claims) || []
  const unknowns = (lead.claims && lead.claims.unknowns) || []
  const evidence = claims.map((claim) => claim.kind + '：' + claim.value + '（原文「' + claim.quote + '」）')
  const sourceText = lead.source_url === undefined || lead.source_url === null ? '' : String(lead.source_url)
  const showActions = lead.state === 'pending_review' && typeof props.onReview === 'function'
  const deliveryRefs = Array.isArray(lead.delivery_refs) ? lead.delivery_refs : []
  const latestDeliveryRef = deliveryRefs.length ? deliveryRefs[deliveryRefs.length - 1] : ''
  const showFeedback = latestDeliveryRef && typeof props.onFeedback === 'function'
  return h(
    'li',
    { className: 'ds-lead', 'data-testid': 'lead-' + lead.lead_code },
    h(
      'div',
      { className: 'ds-lead-head' },
      h('strong', null, lead.lead_code),
      h('span', { className: 'ds-chip' }, String(lead.platform || '') + '/' + String(lead.object_type || '')),
      h('span', { className: 'ds-chip' }, lead.state || ''),
      lead.pack_name ? h('span', { className: 'ds-chip' }, String(lead.pack_name) + '@' + String(lead.pack_version || '')) : null,
      lead.decision_actor ? h('span', { className: 'ds-chip' }, '人工 ' + (lead.decision_scope || '')) : null,
      lead.state === 'rejected_human' ? h('span', { className: 'ds-chip' }, '人工拒因已记录（仅本工作区同包按批统计）') : null,
      lead.feedback_code ? h('span', { className: 'ds-chip' }, '反馈 ' + lead.feedback_code) : null,
      lead.delivery_count ? h('span', { className: 'ds-chip' }, '已模拟交付 ' + lead.delivery_count) : null,
    ),
    h('div', { className: 'ds-text' }, lead.text || ''),
    h(
      'div',
      { className: 'ds-row ds-muted' },
      lead.task_id ? h('span', null, '任务 ' + lead.task_id) : null,
      lead.city ? h('span', null, '城市 ' + lead.city) : null,
      h('span', null, '版本 ' + (lead.content_revision || '')),
      h('span', null, '发布时间 ' + formatAge(lead.published_at)),
      h('span', null, '批次 ' + (lead.batches || []).join(', ')),
    ),
    safeLink(lead),
    extended && Object.keys(extended).length
      ? h('div', { className: 'ds-evidence' }, '扩展字段：' + JSON.stringify(extended))
      : null,
    evidence.length ? h('div', { className: 'ds-evidence' }, '证据引用：\n' + evidence.join('\n')) : null,
    unknowns.length ? h('div', { className: 'ds-muted' }, '未知项：' + unknowns.join('、')) : null,
    lead.reject_reason
      ? h(
          'div',
          { className: 'ds-evidence' },
          '判定依据：' + (lead.reject_reason.code || '') + ' ' + (lead.reject_reason.text || ''),
        )
      : null,
    lead.decision && lead.decision.reason_text
      ? h(
          'div',
          { className: 'ds-evidence' },
          '人工拒因：' + (lead.decision.reason_code || '') + ' ' + (lead.decision.reason_text || ''),
        )
      : null,
    lead.failure_reason
      ? h(
          'div',
          { className: 'ds-evidence' },
          '技术失败：' +
            (lead.error_code ? '[' + lead.error_code + '] ' : '') +
            lead.failure_reason +
            (lead.failure_count ? '（累计 ' + lead.failure_count + ' 次）' : '') +
            (lead.next_retry_at ? '；最早可重试时点 ' + formatAge(lead.next_retry_at) : '') +
            '；待重判，不计质量拒绝',
        )
      : null,
    lead.state === 'rejected_human'
      ? h(
          'div',
          { className: 'ds-row' },
          h(
            'button',
            {
              type: 'button',
              'data-testid': 'goto-tuning-' + lead.lead_code,
              disabled: props.busy,
              onClick: () => {
                if (typeof props.onGotoTuning === 'function') props.onGotoTuning(lead)
              },
            },
            '查看调词与偏好',
          ),
        )
      : null,
    showActions ? h(ReviewActions, { lead, busy: props.busy, onReview: props.onReview }) : null,
    showFeedback
      ? h(
          'div',
          { className: 'ds-col' },
          h(
            'div',
            { className: 'ds-split' },
            h('span', { className: 'ds-muted' }, '已模拟交付快捷回执：'),
            h('button', { type: 'button', 'data-testid': 'lead-feedback-A-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'A', latestDeliveryRef) }, 'A 已联系'),
            h('button', { type: 'button', 'data-testid': 'lead-feedback-B-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'B', latestDeliveryRef) }, 'B 未联系'),
            h('button', { type: 'button', 'data-testid': 'lead-feedback-C-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'C', latestDeliveryRef) }, 'C 不感兴趣'),
            h('button', { type: 'button', 'data-testid': 'lead-feedback-D-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'D', latestDeliveryRef) }, 'D 已成单'),
          ),
        )
      : null,
  )
}

function noticeClass(notice) {
  return notice && notice.kind === 'error' ? 'ds-error' : 'ds-notice'
}

function noticeText(notice) {
  if (!notice) return ''
  return typeof notice === 'string' ? notice : String(notice.text || '')
}

function TasksView(props) {
  const data = props.data
  const packs = data.packs || []
  const runs = data.runs || []
  const [localPackKey, setLocalPackKey] = React.useState('')
  const [goal, setGoal] = React.useState('')
  const [city, setCity] = React.useState('')
  const [marker, setMarker] = React.useState('')
  const [taskId, setTaskId] = React.useState('')
  const [source, setSource] = React.useState('sample')
  const [smallTrial, setSmallTrial] = React.useState(true)
  const [smallTrialSingle, setSmallTrialSingle] = React.useState(false)
  React.useEffect(() => {
    setGoal('')
    setCity('')
    setTaskId('')
    setMarker('')
    setSmallTrialSingle(false)
  }, [props.scopeKey])
  const readiness = data.readiness || {}
  const readinessSources = readiness.sources || []
  const sourceInfo = readinessSources.find((entry) => entry.id === source) || null
  const riskWalled = riskWallActive(readiness.risk)
  const riskResumeAllowed = riskResumable(readiness.risk)
  const realSource = source !== 'sample'
  const sourceReady = riskWalled ? false : !realSource || Boolean(sourceInfo && sourceInfo.available)
  const smallTrialActive = source === 'tikhub' && smallTrial
  const smallTrialInfo =
    (sourceInfo && sourceInfo.limits && sourceInfo.limits.small_trial) || null
  const sourceCostCents = Number(sourceInfo && sourceInfo.cost_cents)
  const smallTrialQuote = resolveSmallTrialQuote(smallTrialInfo, sourceCostCents, smallTrialSingle)
  const smallTrialConsistent = smallTrialQuote.consistent
  const smallCaps = smallTrialQuote.caps || TIKHUB_SMALL_TRIAL_OPTIONS
  const maxCostCents = smallTrialQuote.maxCostCents
  const packKey = panelPackKey(packs, props.selectedPackKey, localPackKey)
  const choosePack = (value) => {
    setLocalPackKey(value)
    if (typeof props.onSelectPackKey === 'function') props.onSelectPackKey(value)
  }
  const selected = packs.find((item) => packKeyOf(item) === packKey) || null
  const activeRun = runs.find((run) => run.status === 'queued' || run.status === 'running') || null
  const start = () => {
    if (!selected || props.busy || props.switchingClient) return
    if (!sourceReady) {
      const statusText = riskWalled
        ? riskResumeAllowed
          ? SOURCE_STATUS_LABELS.risk_wall
          : SOURCE_STATUS_LABELS.state_abnormal
        : sourceInfo
          ? sourceStatusLabel(sourceInfo)
          : '未配置'
      props.setNotice({
        kind: 'error',
        text:
          '当前抓取源未就绪：' +
          statusText +
          '；不会回退到样例或发出请求。' +
          (riskWalled
            ? riskResumeAllowed
              ? '请到「看板与设置」→「就绪体检与熔断状态」由人工解除熔断。'
              : '风险状态异常，按不放行处理，不会自动清理；请人工检查本机风险状态。'
            : ''),
      })
      return
    }
    if (smallTrialActive && !smallTrialConsistent) {
      props.setNotice({ kind: 'error', text: '小批试跑限额信息缺失或与后端不一致，请刷新后重试；已阻止开跑。' })
      return
    }
    if (smallTrialActive && (!smallCaps || !Number.isInteger(maxCostCents))) {
      props.setNotice({ kind: 'error', text: '小批试跑限额信息缺失或与后端不一致，请刷新后重试；已阻止开跑。' })
      return
    }
    const payload = { pack: { name: selected.name, version: selected.version }, source }
    if (goal.trim()) payload.goal = goal.trim()
    if (city.trim()) payload.city = city.trim()
    if (taskId.trim()) payload.task_id = taskId.trim()
    if (!realSource && marker.trim()) payload.marker = marker.trim()
    if (smallTrialActive) {
      const options = smallTrialPayloadOptions(smallTrialQuote)
      if (!options) {
        props.setNotice({ kind: 'error', text: '小批试跑限额信息缺失或与后端不一致，请刷新后重试；已阻止开跑。' })
        return
      }
      payload.options = options
    }
    props.act(
      () => requestJson(API + '/runs', { method: 'POST', body: payload }),
      (doc) => ({
        text: realSource
          ? '已启动异步真实只读跑批：' +
            doc.run_id +
            '（任务 ' +
            doc.run.task_id +
            '，来源 ' +
            (SOURCE_LABELS[source] || source) +
            '；仅只读，严格限额）'
          : '已启动异步样例跑批：' +
            doc.run_id +
            '（任务 ' +
            doc.run.task_id +
            '，离线样例源，未访问任何真实平台）',
        runId: doc.run_id,
        runStatus: (doc.run && doc.run.status) || 'queued',
        noticeKind: 'started',
      }),
    ).then(() => {
      setMarker('')
    })
  }
  const stop = (run) => {
    if (props.busy || props.switchingClient) return
    props.act(
      () => requestJson(API + '/runs/' + encodeURIComponent(run.run_id) + '/stop', { method: 'POST', body: {} }),
      (doc) => ({
        text: '已请求停止 ' + run.run_id + '（当前状态：' + ((doc.run && doc.run.status) || '') + '）',
        runId: run.run_id,
        runStatus: (doc.run && doc.run.status) || '',
      }),
    )
  }
  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '提需求与选行业包'),
      packs.length
        ? h(
            'div',
            { className: 'ds-col' },
            h(
              'div',
              { className: 'ds-row' },
              h('span', { className: 'ds-muted' }, '行业包'),
              h(
                'select',
                {
                  'data-testid': 'pack-select',
                  value: packKey,
                  onChange: (event) => choosePack(event.target.value),
                },
                packs.map((item) =>
                  h(
                    'option',
                    { key: item.name + '@' + item.version, value: item.name + '@' + item.version },
                    item.display_name + '（' + item.name + '@' + item.version + '）' + (item.source === 'workspace' ? ' 工作区' : ' 内置'),
                  ),
                ),
              ),
            ),
            h(
              'div',
              { className: 'ds-row' },
              h('span', { className: 'ds-muted' }, '抓取源'),
              h(
                'select',
                {
                  'data-testid': 'source-select',
                  value: source,
                  disabled: riskWalled,
                  onChange: (event) => setSource(event.target.value),
                },
                ['sample', 'bsk', 'tikhub'].map((value) => {
                  const entry = readinessSources.find((item) => item.id === value)
                  const statusText = riskWalled
                    ? riskResumeAllowed
                      ? SOURCE_STATUS_LABELS.risk_wall
                      : SOURCE_STATUS_LABELS.state_abnormal
                    : value === 'sample'
                      ? '可用'
                      : entry
                        ? sourceStatusLabel(entry)
                        : '未接入'
                  return h(
                    'option',
                    { key: value, value, disabled: riskWalled },
                    (SOURCE_LABELS[value] || value) + '（' + statusText + '）',
                  )
                }),
              ),
            ),
            source === 'tikhub'
              ? h(
                  'div',
                  { className: 'ds-col', 'data-testid': 'small-trial-box' },
                  h(
                    'div',
                    { className: 'ds-check' },
                    h('input', {
                      type: 'checkbox',
                      'data-testid': 'small-trial-toggle',
                      checked: smallTrial,
                      disabled: Boolean(activeRun),
                      onChange: (event) => setSmallTrial(Boolean(event.target.checked)),
                    }),
                    h('span', null, '小批试跑（默认）'),
                  ),
                  smallTrial
                    ? h(
                        'div',
                        { className: 'ds-check' },
                        h('input', {
                          type: 'checkbox',
                          'data-testid': 'small-trial-single-toggle',
                          checked: smallTrialSingle,
                          disabled: Boolean(activeRun),
                          onChange: (event) => setSmallTrialSingle(Boolean(event.target.checked)),
                        }),
                        h('span', null, '精简单篇（1 篇详情 / 最多 3 次请求 / 首屏评论最多 4 条）'),
                      )
                    : null,
                  smallTrial
                    ? h(
                        'div',
                        {
                          className:
                            smallTrialConsistent && sourceInfo && sourceInfo.available && !riskWalled
                              ? 'ds-notice'
                              : 'ds-warn',
                          'data-testid': 'small-trial-summary',
                        },
                        smallTrialSummaryText(smallTrialQuote, smallTrialSingle),
                      )
                    : h(
                        'div',
                        { className: 'ds-muted', 'data-testid': 'small-trial-summary' },
                        '普通批：沿用现有 API 批选项（全局 API 单批上限 ≤' +
                          String(
                            (sourceInfo && sourceInfo.limits && sourceInfo.limits.batch_max_requests) ||
                              200,
                          ) +
                          '，默认 21 次/0 重试）；不套用小批试跑上限。',
                      ),
                )
              : null,
            h(
              'div',
              { className: 'ds-row' },
              h('input', {
                value: goal,
                'data-testid': 'goal-input',
                placeholder: '目标（选填）',
                onChange: (event) => setGoal(event.target.value),
              }),
              h('input', {
                value: city,
                'data-testid': 'city-input',
                placeholder: '目标城市（选填）',
                onChange: (event) => setCity(event.target.value),
              }),
            ),
            h(
              'div',
              { className: 'ds-muted', 'data-testid': 'goal-split-hint' },
              '提示：直接用自然语言描述目标客户与诉求；真实跑批前会自动结合当前行业包与目标城市消化生成小红书买家检索词（可用「词」锁定精确词）。',
            ),
            h(
              'div',
              { className: 'ds-row' },
              h('input', {
                value: taskId,
                'data-testid': 'task-id-input',
                placeholder: '沿用任务编号（选填，跨源对照延续同任务去重）',
                onChange: (event) => setTaskId(event.target.value),
              }),
            ),
            h(
              'div',
              { className: 'ds-row' },
              h('input', {
                value: marker,
                'data-testid': 'marker-input',
                placeholder: '本轮独有标记（选填，写入首条样例）',
                onChange: (event) => setMarker(event.target.value),
              }),
              h(
                'button',
                {
                  type: 'button',
                  'data-primary': 'true',
                  'data-testid': 'start-run',
                  disabled: props.busy || props.switchingClient || Boolean(activeRun) || !sourceReady || (smallTrialActive && !smallTrialConsistent),
                  onClick: start,
                },
                activeRun
                  ? '跑批进行中…'
                  : riskWalled
                    ? riskResumeAllowed
                      ? '已阻断：风控熔断（需人工恢复）'
                      : '已阻断：' + SOURCE_STATUS_LABELS.state_abnormal
                    : realSource
                      ? '开始真实只读跑批（' + (SOURCE_LABELS[source] || source) + '）'
                      : '开始跑批（离线样例）',
              ),
            ),
            h(
              'div',
              { className: 'ds-col', 'data-testid': 'source-hint' },
              realSource
                ? h(
                    'div',
                    {
                      className:
                        sourceInfo && sourceInfo.available && !riskWalled ? 'ds-notice' : 'ds-warn',
                    },
                    (SOURCE_LABELS[source] || source) +
                      '：' +
                      (riskWalled
                        ? riskResumeAllowed
                          ? SOURCE_STATUS_LABELS.risk_wall
                          : SOURCE_STATUS_LABELS.state_abnormal
                        : sourceStatusLabel(sourceInfo)) +
                      (riskWalled
                        ? riskResumeAllowed
                          ? '（所有抓取源暂时被后端 409 阻断，请到「看板与设置」→「就绪体检与熔断状态」由人工解除熔断）'
                          : '（风险状态异常，按不放行处理，不会自动清理；请人工检查本机风险状态）'
                        : sourceInfo && sourceInfo.reason
                          ? '（' + sourceInfo.reason + '）'
                          : '') +
                      (source === 'bsk'
                        ? bskLimitsHint(sourceInfo && sourceInfo.limits)
                        : '；逐请求原子预留并扣减预算，单次调用有明确上界；仅 App V2 只读搜索/图文详情/评论三个只读 GET；分页/重试由批选项控制，默认不翻页不重试。') +
                      (sourceInfo && sourceInfo.detail ? ' ' + sourceInfo.detail : ''),
                  )
                : riskWalled
                  ? h(
                      'div',
                      { className: 'ds-warn', 'data-testid': 'source-wall-hint' },
                      riskResumeAllowed
                        ? '抓取源：风控熔断（需人工恢复）生效中，离线样例与真实只读线均被后端 409 统一阻断；请到「看板与设置」→「就绪体检与熔断状态」由人工解除熔断。'
                        : '抓取源：风险状态异常（不放行）生效中，离线样例与真实只读线均被后端 409 统一阻断；不会自动清理，请人工检查本机风险状态。',
                    )
                  : h(
                      'div',
                      { className: 'ds-muted' },
                      '抓取源：离线样例（合成素材，未访问任何真实平台）。真实 BSK 免费线与 TikHub 付费线需在「看板与设置」按就绪状态与限额选用，未就绪时不会回退样例或伪装成功。',
                    ),
            ),
          )
        : h(
            'div',
            { className: 'ds-error' },
            '未发现可用行业包（无默认回退）。请在当前工作区 packs/ 下新增行业包文件夹，模板目录 _template 不展示。',
          ),
    ),
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '后台异步跑批'),
      activeRun
        ? h(
            'div',
            { className: 'ds-banner' },
            h('span', { className: 'ds-chip ds-chip-warn' }, STAGE_LABELS[activeRun.stage] || activeRun.stage),
            h('strong', null, activeRun.run_id),
            h('span', { className: 'ds-muted' }, activeRun.pack.name + '@' + activeRun.pack.version),
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'stop-run',
                disabled: props.busy || props.switchingClient,
                onClick: () => stop(activeRun),
              },
              '立即停止',
            ),
          )
        : h('div', { className: 'ds-muted' }, '当前没有进行中的后台任务。提交后立即返回 run_id，刷新页面不会丢失状态。'),
      runs.length
        ? h(
            'ul',
            null,
            runs.map((run) => {
              const counts = run.counts || {}
              const active = run.status === 'queued' || run.status === 'running'
              const label = STAGE_LABELS[run.stage] || run.stage || run.status
              return h(
                'li',
                { key: run.run_id, className: 'ds-lead', 'data-testid': 'run-' + run.run_id },
                h(
                  'div',
                  { className: 'ds-lead-head' },
                  h('strong', null, run.run_id),
                  h('span', { className: 'ds-chip' }, run.pack.name + '@' + run.pack.version),
                  h('span', { className: 'ds-chip ' + (active ? 'ds-chip-warn' : run.status === 'failed' || run.status === 'interrupted' ? 'ds-chip-bad' : 'ds-chip-ok') }, label),
                  h('span', { className: 'ds-chip' }, SOURCE_LABELS[run.source] || (run.synthetic === false ? String(run.source || '真实来源') : '离线样例')),
                ),
                h(
                  'div',
                  { className: 'ds-row ds-muted' },
                  h('span', null, '任务 ' + run.task_id),
                  h('span', null, '创建 ' + formatAge(run.created_at)),
                  run.batch_id ? h('span', null, '批次 ' + run.batch_id) : null,
                  run.marker ? h('span', null, '标记 ' + run.marker) : null,
                ),
                run.plan && Array.isArray(run.plan.queries) && run.plan.queries.length
                  ? h(
                      'div',
                      {
                        className: 'ds-muted',
                        'data-testid': 'run-queries-' + run.run_id,
                      },
                      (run.plan.planner_mode === 'llm_digested' ? 'AI 消化检索词：' : '规则检索词：') +
                        run.plan.queries.join(' · ') +
                        (run.plan.intent_summary ? '（诉求：' + run.plan.intent_summary + '）' : ''),
                    )
                  : null,
                h(
                  'div',
                  { className: 'ds-grid' },
                  h(Metric, { label: '已入库', value: String(counts.observations_ingested || 0) + '/' + String(counts.observations_total || 0) }),
                  h(Metric, { label: '发现/抓到', value: String(counts.discovered_total || 0) + '/' + String(counts.fetched_total || 0) }),
                  h(Metric, { label: '已判', value: String(counts.judged_total || 0) + '/' + String(counts.leads_total || 0) }),
                  h(Metric, { label: '待审核', value: counts.pending_review || 0 }),
                  h(Metric, { label: '自动拒绝', value: counts.rejected || 0 }),
                  h(Metric, { label: '待重判', value: counts.needs_rejudge || 0 }),
                  h(Metric, { label: '缓存命中', value: counts.cache_hits || 0 }),
                  h(Metric, { label: '技术失败', value: counts.technical_failures || 0 }),
                  h(Metric, { label: '已过滤', value: counts.filtered_total || 0 }),
                  h(Metric, { label: '已读跳过', value: counts.skipped_reads || 0 }),
                  h(Metric, { label: '请求/计费', value: String(counts.requests_made || 0) + '/' + String(counts.billable_requests || 0) }),
                  h(Metric, { label: '成本(美分)', value: counts.cost_cents || 0 }),
                  h(Metric, { label: '加载次数', value: counts.loads_used || 0 }),
                ),
                run.notice ? h('div', { className: 'ds-muted' }, run.notice) : null,
                counts.circuit_open ? h('div', { className: 'ds-error' }, '已触发熔断：需人工解除后才能再次从该来源抓取。') : null,
                counts.budget_exhausted ? h('div', { className: 'ds-warn' }, '预算耗尽已停止；未超支，未发起新请求。') : null,
                counts.load_limit_reached ? h('div', { className: 'ds-warn' }, '已达到持久化加载总上限；未发起新请求。') : null,
                counts.early_stopped ? h('div', { className: 'ds-muted' }, '零产出/已读跳过/重复触发早停；未继续加载或重试。') : null,
                run.error ? h('div', { className: 'ds-error' }, '异常：' + run.error) : null,
                run.status === 'interrupted' ? h('div', { className: 'ds-warn' }, '服务重启或停止导致任务中断，状态已明确记录；可重新发起样例跑批。') : null,
                run.status === 'stopped' ? h('div', { className: 'ds-muted' }, '任务已按停止请求中途停止。') : null,
                active
                  ? h(
                      'div',
                      { className: 'ds-split' },
                      h(
                        'button',
                        {
                          type: 'button',
                          'data-testid': 'stop-run-' + run.run_id,
                          disabled: props.busy || props.switchingClient,
                          onClick: () => stop(run),
                        },
                        '立即停止',
                      ),
                    )
                  : null,
              )
            }),
          )
        : h('div', { className: 'ds-muted' }, props.loading ? '载入中…' : '暂无跑批记录。'),
    ),
  )
}

function ReviewView(props) {
  const data = props.data
  const queue = data.queue || { queue: [], count: 0 }
  const pending = data.leadsPending || []
  const retry = () => {
    props.act(
      () => requestJson(API + '/rejudge/run', { method: 'POST', body: {} }),
      (doc) => {
        const rewritten = (doc.results || []).filter((item) => item.status === 'rewritten').length
        const failing = (doc.results || []).filter((item) => item.status === 'still_failing').length
        const skipped = (doc.results || []).filter((item) => item.status === 'skipped').length
        const protectedCount = (doc.results || []).filter((item) => item.status === 'protected').length
        return '重判完成：处理 ' + doc.processed + ' 条，成功回写 ' + rewritten + ' 条，仍失败 ' + failing + ' 条，跳过 ' + skipped + ' 条，保护 ' + protectedCount + ' 条（仅技术失败项）'
      },
    )
  }
  const review = (lead, decision, reasonCode, reasonText) => {
    if (props.busy) return
    const body = {
      actor: 'human',
      scope: 'review_only',
      decision,
      task_id: lead.task_id,
      content_revision: lead.content_revision,
    }
    if (decision === 'reject') {
      body.reason_code = reasonCode || 'human_reject'
      body.reason_text = reasonText || ''
    }
    props.act(
      () => requestJson(API + '/leads/' + encodeURIComponent(lead.lead_code) + '/review', { method: 'POST', body }),
      () =>
        decision === 'pass'
          ? '已通过（仅审核，进入待推送；未创建外发授权）：' + lead.lead_code
          : '已拒绝并记录拒因（' + (reasonCode || 'human_reject') + '）：' + lead.lead_code,
    )
  }
  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: queue.count > 0 ? 'ds-banner' : 'ds-card' },
      h(
        'div',
        { className: 'ds-row' },
        h('span', { className: 'ds-title' }, '待重判'),
        h('span', { className: 'ds-chip' }, String(queue.count || 0) + ' 条技术失败'),
        queue.count > 0
          ? h(
              'button',
              {
                type: 'button',
                'data-primary': 'true',
                'data-testid': 'rejudge-run',
                disabled: props.busy,
                onClick: retry,
              },
              '一键重试判定',
            )
          : null,
      ),
      h('div', { className: 'ds-muted' }, '仅人工点击后重判超时/解析失败等技术失败项；已人审或已交付的线索受保护，不会覆盖，也不会自动重判。'),
      (queue.queue || []).length
        ? h(
            'ul',
            null,
            (queue.queue || []).slice(0, 10).map((item) =>
              h(
                'li',
                { key: String(item.judgment_id), className: 'ds-row ds-muted', 'data-testid': 'rejudge-item-' + String(item.judgment_id) },
                h('span', null, '错误 ' + String(item.error_code || '—')),
                h('span', null, String(item.failure_reason || '')),
                h('span', null, '累计失败 ' + String(item.failure_count || 0) + ' 次'),
                item.next_retry_at ? h('span', null, '最早重试 ' + formatAge(item.next_retry_at)) : null,
                item.judge_version ? h('span', null, String(item.judge_version)) : null,
              ),
            ),
          )
        : null,
    ),
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '待审核线索（' + pending.length + '）'),
      pending.length
        ? h(
            'ul',
            null,
            pending.map((lead) =>
              h(LeadRow, {
                key: lead.lead_id,
                lead,
                busy: props.busy,
                onReview: review,
              }),
            ),
          )
        : h('div', { className: 'ds-muted' }, props.loading ? '载入中…' : '暂无待审核线索。先到「任务」视图发起一次离线样例跑批。'),
    ),
  )
}

function PushCard(props) {
  const item = props.item
  const targets = props.targets || []
  const [target, setTarget] = React.useState(targets.length ? targets[0].id : 'simulated_local')
  const [confirm, setConfirm] = React.useState(null)
  const [feedbackBusy, setFeedbackBusy] = React.useState(false)
  const busy = Boolean(props.busy) || feedbackBusy
  const statusLabel = DELIVERY_STATUS_LABELS[item.status] || item.status
  const chooseTarget = () => {
    if (!targets.some((entry) => entry.id === target)) return targets.length ? targets[0].id : 'simulated_local'
    return target
  }
  const targetLabel = (id) => {
    const found = targets.find((entry) => entry.id === id)
    if (found) return found.label
    if (id === item.target && item.target_label) return item.target_label
    return String(id || '（未指定）')
  }
  React.useEffect(() => {
    setConfirm(null)
  }, [item.lead_code, item.content_revision, item.target, item.task_ref, item.status])
  const authorizeConfirmValid = Boolean(
    confirm &&
      confirm.mode === 'authorize' &&
      confirm.lead_code === item.lead_code &&
      confirm.target === chooseTarget() &&
      confirm.content_revision === item.content_revision &&
      confirm.quote === (item.quote || item.text || ''),
  )
  const executeConfirmValid = Boolean(
    confirm &&
      confirm.mode === 'execute' &&
      confirm.lead_code === item.lead_code &&
      confirm.task_ref === item.task_ref &&
      confirm.target === item.target &&
      confirm.content_revision === item.content_revision &&
      confirm.quote === (item.quote || item.text || ''),
  )
  const authorize = () => {
    if (busy || !authorizeConfirmValid || !confirm) return
    const body = {
      actor: 'human',
      confirm: true,
      lead_code: item.lead_code,
      target: confirm.target,
      scope: 'im_card',
      content_revision: confirm.content_revision,
    }
    props.act(
      () => requestJson(API + '/deliveries/authorize', { method: 'POST', body }),
      (doc) => doc.status === 'delivered'
        ? '模拟交付完成：' + (doc.delivery_ref || '') + '（本地模拟出口，无真实外发）'
        : '已记录结果：' + (doc.status || '') + '（无真实外发）',
    ).then(() => setConfirm(null))
  }
  const executePending = () => {
    if (busy || !item.task_ref || !executeConfirmValid || !confirm) return
    const snap = confirm
    props.act(
      () => requestJson(API + '/deliveries/' + encodeURIComponent(item.task_ref) + '/execute', {
        method: 'POST',
        body: {
          actor: 'human',
          confirm: true,
          target: snap.target,
          content_revision: snap.content_revision,
        },
      }),
      (doc) => doc.status === 'delivered'
        ? '模拟交付完成：' + (doc.delivery_ref || '') + '（无真实外发）'
        : '执行结果：' + (doc.status || '') + (doc.reason ? '（' + doc.reason + '）' : ''),
    ).then(() => setConfirm(null))
  }
  const cancel = () => {
    if (busy || !item.task_ref) return
    props.act(
      () => requestJson(API + '/deliveries/' + encodeURIComponent(item.task_ref) + '/cancel', {
        method: 'POST',
        body: { actor: 'human', reason: 'sidebar_cancel' },
      }),
      (doc) => '已撤销待推送授权：' + (doc.authorization_id || item.task_ref || ''),
    )
  }
  const withdraw = () => {
    if (busy || item.status !== 'awaiting_authorize') return
    props.act(
      () => requestJson(API + '/deliveries/' + encodeURIComponent(item.lead_code) + '/cancel', {
        method: 'POST',
        body: { actor: 'human', reason: 'sidebar_withdraw' },
      }),
      (doc) =>
        '已从待推送撤出：' +
        (doc.lead_code || item.lead_code) +
        '（仅本地记录，零授权/零任务/零交付，不会发生任何外发）',
    )
  }
  const feedback = (letter) => {
    if (busy || !item.delivery_ref) return
    setFeedbackBusy(true)
    props.act(
      () => requestJson(API + '/deliveries/' + encodeURIComponent(item.delivery_ref) + '/feedback', {
        method: 'POST',
        body: { actor: 'human', reply: letter },
      }),
      (doc) => '已登记回执 ' + letter + '（' + (doc.feedback && doc.feedback.state ? doc.feedback.state : '') + '）；A 不计入成交，仅 D 计为成交。',
    ).then(() => setFeedbackBusy(false))
  }
  const preview = item.preview || {}
  return h(
    'li',
    { className: 'ds-lead', 'data-testid': 'push-' + item.lead_code },
    h(
      'div',
      { className: 'ds-lead-head' },
      h('strong', null, item.lead_code),
      h('span', { className: 'ds-chip ' + (item.status === 'delivered' ? 'ds-chip-ok' : item.status === 'needs_reconcile' || item.status === 'failed' ? 'ds-chip-bad' : 'ds-chip-warn') }, statusLabel),
      h('span', { className: 'ds-chip' }, '本地模拟出口 · 无真实外发'),
      item.feedback ? h('span', { className: 'ds-chip' }, '回执 ' + item.feedback.reply + ' / ' + item.feedback.state) : null,
    ),
    h(
      'div',
      { className: 'ds-row ds-muted' },
      h('span', null, '任务 ' + item.task_id),
      h('span', { 'data-testid': 'push-revision-' + item.lead_code }, '版本 ' + item.content_revision),
      item.target
        ? h('span', { 'data-testid': 'push-target-' + item.lead_code }, '实际目标 ' + targetLabel(item.target) + '（' + item.target + '）')
        : h('span', null, '目标 ' + targetLabel(chooseTarget()) + '（' + chooseTarget() + '）'),
      h('span', null, '批次 ' + item.batch_id),
    ),
    h('div', { className: 'ds-text' }, item.text || ''),
    safeLink(item),
    h(
      'div',
      { className: 'ds-evidence' },
      '推送内容预览（原样引用）：\n' + String(item.quote || item.text || '') + '\n来源链接：' + String(item.source_url || '（无）'),
    ),
    item.status === 'awaiting_authorize'
      ? h(
          'div',
          { className: 'ds-col' },
          h(
            'div',
            { className: 'ds-row' },
            h('span', { className: 'ds-muted' }, '模拟出口目标'),
            h(
              'select',
              {
                'data-testid': 'target-select-' + item.lead_code,
                value: chooseTarget(),
                disabled: busy || Boolean(confirm),
                onChange: (event) => {
                  setTarget(event.target.value)
                  setConfirm(null)
                },
              },
              targets.map((entry) => h('option', { key: entry.id, value: entry.id }, entry.label)),
            ),
          ),
          h(
            'div',
            { className: 'ds-split' },
            h(
              'button',
              {
                type: 'button',
                'data-primary': 'true',
                'data-testid': 'push-confirm-open-' + item.lead_code,
                disabled: busy || !targets.length,
                onClick: () =>
                  setConfirm({
                    mode: 'authorize',
                    lead_code: item.lead_code,
                    target: chooseTarget(),
                    target_label: targetLabel(chooseTarget()),
                    content_revision: item.content_revision,
                    quote: item.quote || item.text || '',
                    source_url: item.source_url || '',
                  }),
              },
              '确认推送执行卡',
            ),
          ),
        )
      : null,
    item.can_execute && item.status !== 'awaiting_authorize'
      ? h(
          'div',
          { className: 'ds-split' },
          h(
            'button',
            {
              type: 'button',
              'data-primary': 'true',
              'data-testid': 'push-execute-confirm-open-' + item.lead_code,
              disabled: busy || !item.task_ref,
              onClick: () =>
                setConfirm({
                  mode: 'execute',
                  lead_code: item.lead_code,
                  task_ref: item.task_ref,
                  target: item.target,
                  target_label: targetLabel(item.target),
                  content_revision: item.content_revision,
                  quote: item.quote || item.text || '',
                  source_url: item.source_url || '',
                }),
            },
            item.status === 'failed' ? '确认重试模拟推送（无真实外发）' : '确认执行模拟推送（无真实外发）',
          ),
          item.can_cancel
            ? h('button', { type: 'button', 'data-testid': 'push-cancel-' + item.lead_code, disabled: busy, onClick: cancel }, '取消/撤销授权')
            : null,
        )
      : null,
    authorizeConfirmValid || executeConfirmValid
      ? h(
          'div',
          { className: 'ds-confirm', 'data-testid': 'push-confirm-panel-' + item.lead_code },
          h(
            'div',
            { className: 'ds-subtitle' },
            executeConfirmValid ? '二次确认：执行/重试待推送任务（仅本地模拟出口，无真实外发）' : '二次确认：仅本地模拟出口，无真实外发',
          ),
          h(
            'div',
            { className: 'ds-evidence', 'data-testid': 'push-confirm-summary-' + item.lead_code },
            '实际目标：' +
              confirm.target_label +
              '（' +
              confirm.target +
              '）\n内容版本：' +
              confirm.content_revision +
              '\n推送内容预览（原样引用）：\n' +
              confirm.quote +
              '\n来源链接：' +
              (confirm.source_url || '（无）'),
          ),
          h('div', { className: 'ds-muted' }, '将按以上实际目标、内容与版本写入本工作区模拟交付记录；不会调用企微/飞书或任何外部服务，也不代表真实推送成功。切换目标或内容版本会使本确认失效，必须重新核对。'),
          h(
            'div',
            { className: 'ds-split' },
            h(
              'button',
              {
                type: 'button',
                'data-primary': 'true',
                'data-testid': executeConfirmValid
                  ? 'push-execute-confirm-final-' + item.lead_code
                  : 'push-confirm-final-' + item.lead_code,
                disabled: busy,
                onClick: executeConfirmValid ? executePending : authorize,
              },
              '我已核对目标、内容与版本，确认模拟推送',
            ),
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'push-confirm-cancel-' + item.lead_code,
                disabled: busy,
                onClick: () => setConfirm(null),
              },
              '取消',
            ),
          ),
        )
      : null,
    item.status === 'needs_reconcile'
      ? h(
          'div',
          { className: 'ds-banner' },
          h('span', { className: 'ds-chip ds-chip-bad' }, '待核对（禁止盲发）'),
          h('span', { className: 'ds-muted' }, '上次结果不明，不自动重发；可先核对后撤销授权。'),
          item.can_cancel
            ? h('button', { type: 'button', disabled: busy, onClick: cancel }, '取消/撤销授权')
            : null,
        )
      : null,
    item.status === 'awaiting_authorize'
      ? h(
          'div',
          { className: 'ds-row' },
          h(
            'button',
            {
              type: 'button',
              'data-testid': 'push-withdraw-' + item.lead_code,
              disabled: busy,
              onClick: withdraw,
            },
            '取消/撤出待推送',
          ),
          h('span', { className: 'ds-muted' }, '普通通过仅进入待推送，未授权前不会产生任何交付记录；取消/撤出待推送仅本地记录，不会发生任何外发。'),
        )
      : null,
    item.status === 'delivered'
      ? h(
          'div',
          { className: 'ds-col' },
          h(
            'div',
            { className: 'ds-row ds-muted' },
            h('span', null, '交付编号 ' + (item.delivery_ref || '')),
            h('span', null, '本地模拟交付（无真实外发）'),
          ),
          h(
            'div',
            { className: 'ds-split' },
            h('button', { type: 'button', 'data-testid': 'feedback-A-' + item.lead_code, disabled: busy, onClick: () => feedback('A') }, 'A 已联系'),
            h('button', { type: 'button', 'data-testid': 'feedback-B-' + item.lead_code, disabled: busy, onClick: () => feedback('B') }, 'B 未联系'),
            h('button', { type: 'button', 'data-testid': 'feedback-C-' + item.lead_code, disabled: busy, onClick: () => feedback('C') }, 'C 不感兴趣'),
            h('button', { type: 'button', 'data-testid': 'feedback-D-' + item.lead_code, disabled: busy, onClick: () => feedback('D') }, 'D 已成单'),
          ),
        )
      : null,
    item.status === 'revoked' || item.status === 'blocked'
      ? h('div', { className: 'ds-muted' }, '该待推送授权已撤销或被阻断，不会再执行本地模拟出口。')
      : null,
    h('div', { className: 'ds-muted' }, '交付预览文本：' + String(preview.text || item.text || '').slice(0, 120)),
  )
}

function PushView(props) {
  const data = props.data
  const deliveries = data.deliveries || { items: [], targets: [] }
  const items = deliveries.items || []
  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '待推送与本地模拟交付'),
      h('div', { className: 'ds-muted' }, deliveries.notice || '本地模拟出口：仅写入本工作区记录，无真实外发。'),
      h('div', { className: 'ds-muted' }, '普通通过仅进入待推送；需选择模拟目标、核对预览并二次确认后才会写入本地模拟交付记录。'),
    ),
    items.length
      ? h(
          'ul',
          null,
          items.map((item) =>
            h(PushCard, {
              key: item.lead_code + ':' + item.content_revision,
              item,
              targets: deliveries.targets || [],
              busy: props.busy,
              act: props.act,
            }),
          ),
        )
      : h('div', { className: 'ds-card ds-muted' }, props.loading ? '载入中…' : '暂无待推送线索。先到「待审核」通过一条线索；普通通过不会隐式授权或发卡。'),
  )
}

function LeadsView(props) {
  const data = props.data
  const packs = data.packs || []
  const runs = data.runs || []
  const [stateFilter, setStateFilter] = React.useState('')
  const [taskFilter, setTaskFilter] = React.useState('')
  const [packFilter, setPackFilter] = React.useState('')
  const [leads, setLeads] = React.useState(null)
  const [loading, setLoading] = React.useState(false)
  const [filterError, setFilterError] = React.useState(null)
  const [exported, setExported] = React.useState([])
  const [reloadTick, setReloadTick] = React.useState(0)
  React.useEffect(() => {
    let cancelled = false
    setLeads(null)
    setLoading(true)
    setFilterError(null)
    requestJson(
      API +
        '/leads' +
        withQuery('', { limit: 300, state: stateFilter, task_id: taskFilter, pack: packFilter }),
    )
      .then((doc) => {
        if (!cancelled) setLeads(doc.leads || [])
      })
      .catch((error) => {
        if (!cancelled) setFilterError(errorText(error))
      })
      .then(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [stateFilter, taskFilter, packFilter, props.nonce, reloadTick])
  const loadLeads = () => setReloadTick((value) => value + 1)
  const exportReport = (format) => {
    const basename = 'leads-' + Date.now().toString(36)
    props.act(
      () => requestJson(API + '/export', { method: 'POST', body: { format, basename } }),
      (doc) => {
        const list = doc.exports || []
        setExported(list)
        return (
          '导出完成：' +
          list.map((entry) => entry.relative_path + '（' + entry.rows + ' 条）').join('；') +
          '；导出范围：当前工作区全部已通过项（不受上方筛选影响）'
        )
      },
    )
  }
  const feedbackLead = (lead, letter, deliveryRef) => {
    if (props.busy || !deliveryRef) return
    props.act(
      () =>
        requestJson(API + '/deliveries/' + encodeURIComponent(deliveryRef) + '/feedback', {
          method: 'POST',
          body: { actor: 'human', reply: letter },
        }),
      (doc) =>
        '已登记回执 ' +
        letter +
        '（' +
        (doc.feedback && doc.feedback.state ? doc.feedback.state : '') +
        '）；A 不计入成交，仅 D 计为成交。',
    )
  }
  const tasks = []
  const seenTasks = {}
  const addTask = (value) => {
    if (!value || seenTasks[value]) return
    seenTasks[value] = true
    tasks.push(value)
  }
  ;(data.leads || []).forEach((lead) => addTask(lead.task_id))
  runs.forEach((run) => addTask(run.task_id))
  const rows = leads === null ? data.leads || [] : leads
  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '线索库筛选与导出'),
      h(
        'div',
        { className: 'ds-row' },
        h(
          'select',
          { 'data-testid': 'leads-state-filter', value: stateFilter, onChange: (event) => setStateFilter(event.target.value) },
          STATES.map((entry) => h('option', { key: entry.value, value: entry.value }, entry.label)),
        ),
        h(
          'select',
          { 'data-testid': 'leads-task-filter', value: taskFilter, onChange: (event) => setTaskFilter(event.target.value) },
          h('option', { value: '' }, '全部任务'),
          tasks.map((task) => h('option', { key: task, value: task }, task)),
        ),
        h(
          'select',
          { 'data-testid': 'leads-pack-filter', value: packFilter, onChange: (event) => setPackFilter(event.target.value) },
          h('option', { value: '' }, '全部行业包'),
          packs.map((item) => {
            const value = item.name + '@' + item.version
            return h('option', { key: value, value }, item.display_name + '（' + value + '）')
          }),
        ),
      ),
      h(
        'div',
        { className: 'ds-split' },
        h(
          'button',
          { type: 'button', 'data-testid': 'export-csv', disabled: props.busy, onClick: () => exportReport('csv') },
          '导出 CSV',
        ),
        h(
          'button',
          { type: 'button', 'data-testid': 'export-html', disabled: props.busy, onClick: () => exportReport('html') },
          '导出 HTML',
        ),
        h('button', { type: 'button', disabled: props.busy || loading, onClick: loadLeads }, '重新筛选'),
      ),
      h(
        'div',
        { className: 'ds-muted', 'data-testid': 'export-scope-label' },
        '导出范围：当前工作区全部已通过线索（固定导出全工作区已通过项，不受上方状态/任务/包筛选影响）。',
      ),
      filterError ? h('div', { className: 'ds-error' }, '筛选失败：' + filterError) : null,
      exported.length
        ? h(
            'div',
            { className: 'ds-col' },
            exported.map((entry) =>
              h(
                'div',
                { key: entry.relative_path, className: 'ds-row' },
                h('span', { className: 'ds-path' }, entry.path),
                h(CopyButton, {
                  value: entry.path,
                  busy: props.busy,
                  onCopied: () => props.setNotice('已复制导出路径：' + entry.relative_path),
                  onCopyError: (reason) => props.setNotice({ kind: 'error', text: '复制失败：' + reason }),
                }),
              ),
            ),
          )
        : null,
    ),
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '线索列表（' + rows.length + ' 条）'),
      loading
        ? h('div', { className: 'ds-muted' }, '筛选中…')
        : rows.length
          ? h(
              'ul',
              null,
              rows.map((lead) =>
                h(LeadRow, {
                  key: lead.lead_id,
                  lead,
                  busy: props.busy,
                  onFeedback: feedbackLead,
                  onGotoTuning: props.onGotoTuning,
                }),
              ),
            )
          : h('div', { className: 'ds-muted' }, props.loading ? '载入中…' : '当前筛选条件下暂无线索。'),
    ),
  )
}

function PreferencesPanel(props) {
  const packs = props.packs || []
  const emptyForm = { work_mode: 'any', contract_entity: 'any', excluded_subtypes: '', min_budget_note: '', extra_exclusions: '' }
  const [localPackKey, setLocalPackKey] = React.useState('')
  const [doc, setDoc] = React.useState(null)
  const [loading, setLoading] = React.useState(false)
  const [loadError, setLoadError] = React.useState(null)
  const [boundKey, setBoundKey] = React.useState('')
  const [reloadTick, setReloadTick] = React.useState(0)
  const [form, setForm] = React.useState(emptyForm)
  const [selected, setSelected] = React.useState({})
  const packKey = panelPackKey(packs, props.selectedPackKey, localPackKey)
  const choosePack = (value) => {
    setLocalPackKey(value)
    if (typeof props.onSelectPackKey === 'function') props.onSelectPackKey(value)
  }
  const selectedPack = packs.find((item) => packKeyOf(item) === packKey) || null
  React.useEffect(() => {
    if (!selectedPack) {
      setDoc(null)
      setLoading(false)
      setLoadError(null)
      setBoundKey('')
      setForm(emptyForm)
      setSelected({})
      return undefined
    }
    let cancelled = false
    const expectedName = selectedPack.name
    const expectedVersion = selectedPack.version
    const expectedKey = expectedName + '@' + expectedVersion
    // Clear the previous pack's form immediately; only a response matching this
    // exact pack/version may bind the form and enable writes.
    setDoc(null)
    setSelected({})
    setForm(emptyForm)
    setLoadError(null)
    setLoading(true)
    setBoundKey('')
    requestJson(
      API +
        '/packs/' +
        encodeURIComponent(expectedName) +
        '/preferences' +
        withQuery('', { version: expectedVersion }),
    )
      .then((result) => {
        if (cancelled) return
        const responsePack = result && result.pack
        if (!responsePack || responsePack.name !== expectedName || responsePack.version !== expectedVersion) {
          throw new Error('偏好响应与当前选择行业包不一致，已丢弃过期结果')
        }
        if (
          (props.expectedClient && result.client && result.client !== props.expectedClient) ||
          (props.expectedWorkspace && result.workspace && result.workspace !== props.expectedWorkspace)
        ) {
          throw new Error('偏好响应与本工作区不一致，已丢弃过期结果')
        }
        setDoc(result)
        setBoundKey(expectedKey)
        const prefs = result.preferences || {}
        setForm({
          work_mode: prefs.work_mode || 'any',
          contract_entity: prefs.contract_entity || 'any',
          excluded_subtypes: (prefs.excluded_subtypes || []).join('\n'),
          min_budget_note: prefs.min_budget_note || '',
          extra_exclusions: (prefs.extra_exclusions || []).join('\n'),
        })
        setSelected({})
      })
      .catch((error) => {
        if (cancelled) return
        setLoadError(errorText(error))
        setBoundKey('')
      })
      .then(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [selectedPack && selectedPack.name, selectedPack && selectedPack.version, props.nonce, reloadTick, props.scopeKey])
  const bound = Boolean(
    selectedPack &&
      doc &&
      boundKey === selectedPack.name + '@' + selectedPack.version &&
      doc.pack &&
      doc.pack.name === selectedPack.name &&
      doc.pack.version === selectedPack.version &&
      !loading,
  )
  const splitLines = (text) =>
    String(text || '')
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean)
  const save = () => {
    if (!selectedPack || !bound || props.busy) return
    const body = {
      actor: 'human',
      confirm: true,
      version: selectedPack.version,
      preferences: {
        work_mode: form.work_mode,
        contract_entity: form.contract_entity,
        excluded_subtypes: splitLines(form.excluded_subtypes),
        min_budget_note: form.min_budget_note.trim(),
        extra_exclusions: splitLines(form.extra_exclusions),
      },
    }
    props.act(
      () =>
        requestJson(
          API + '/packs/' + encodeURIComponent(selectedPack.name) + '/preferences' + withQuery('', { version: selectedPack.version }),
          { method: 'POST', body },
        ),
      (result) => (result.applied ? '客户私有偏好已保存（仅本工作区当前包，留空项零额外限制）' : '偏好未写入（' + (result.result && result.result.no_op ? '无变化/已清空' : '无变化') + '）'),
    )
  }
  const clear = () => {
    if (!selectedPack || !bound || props.busy) return
    props.act(
      () =>
        requestJson(
          API + '/packs/' + encodeURIComponent(selectedPack.name) + '/preferences' + withQuery('', { version: selectedPack.version }),
          { method: 'POST', body: { actor: 'human', confirm: true, clear: true, version: selectedPack.version } },
        ),
      () => '已清空本包客户私有偏好（恢复公共默认；已确认建议保留在覆盖文件中）',
    )
  }
  const confirmSuggestions = () => {
    if (!selectedPack || !bound || props.busy) return
    const ids = Object.keys(selected).filter((key) => selected[key])
    if (!ids.length) {
      props.setNotice({ kind: 'error', text: '请显式勾选至少一条建议；空勾选不会应用任何建议。' })
      return
    }
    props.act(
      () =>
        requestJson(
          API +
            '/packs/' +
            encodeURIComponent(selectedPack.name) +
          '/suggestions/confirm' +
          withQuery('', { version: selectedPack.version }),
          { method: 'POST', body: { actor: 'human', confirm: true, version: selectedPack.version, selected_suggestions: ids } },
        ),
      (result) => {
        const applied = (result.applied_suggestions || []).length
        const unapplied = (result.unapplied_suggestions || []).length
        return (
          '已应用勾选的 ' +
          applied +
          ' 条建议' +
          (unapplied
            ? '；未生效 ' + unapplied + ' 条（上限 8 条，底线优先与有效频次排序）'
            : '；全部勾选已生效') +
          '（显式命中才排除；上限 8 条，底线优先）'
        )
      },
    )
  }
  const fields = (bound && doc && doc.fields) || []
  const fieldByKey = {}
  fields.forEach((field) => {
    fieldByKey[field.key] = field
  })
  const renderField = (key, control) => {
    const field = fieldByKey[key]
    return h(
      'div',
      { className: 'ds-field' },
      h('span', { className: 'ds-subtitle' }, field ? field.label : key),
      control,
      field && field.placeholder ? h('span', { className: 'ds-muted' }, field.placeholder) : null,
    )
  }
  const optionsFor = (key) => {
    const field = fieldByKey[key]
    if (field && field.options) return field.options
    if (key === 'work_mode') {
      return [
        { value: 'any', label: '不限（默认）' },
        { value: 'remote_only', label: '仅接远程' },
      ]
    }
    return [
      { value: 'any', label: '不限（默认）' },
      { value: 'individual_only', label: '仅个人接单' },
      { value: 'company_only', label: '仅公司主体对接' },
    ]
  }
  const suggestions = (bound && doc && doc.suggestions) || []
  return h(
    'div',
    { className: 'ds-card', 'data-testid': 'preferences-panel' },
    h('div', { className: 'ds-title' }, '客户私有偏好（五项选填底线卡）'),
    h('div', { className: 'ds-muted' }, '留空 = 零侵入按公共底座正常运行；显式命中才排除，未写明不拒单；仅本工作区当前行业包生效。所有写入需人工确认。'),
    packs.length
      ? h(
          'div',
          { className: 'ds-row' },
          h('span', { className: 'ds-muted' }, '当前行业包'),
          h(
            'select',
            {
              'data-testid': 'preferences-pack-select',
              value: packKey,
              onChange: (event) => choosePack(event.target.value),
              disabled: props.busy,
            },
            packs.map((item) => {
              const value = item.name + '@' + item.version
              return h('option', { key: value, value }, item.display_name + '（' + value + '）')
            }),
          ),
          h('button', { type: 'button', disabled: props.busy || loading, onClick: () => setReloadTick((value) => value + 1) }, '刷新偏好与建议'),
        )
      : h('div', { className: 'ds-muted' }, '暂无可选行业包。'),
    h(
      'div',
      { className: 'ds-muted', 'data-testid': 'preferences-bound-state' },
      loading
        ? '载入偏好中…（读取并校验当前行业包成功前禁止写入）'
        : loadError
          ? '偏好读取失败，当前禁止写入'
          : bound
            ? '已绑定 ' + selectedPack.name + '@' + selectedPack.version + '（表单与当前包版本一致，可保存）'
            : '等待当前行业包偏好读取完成…',
    ),
    loadError ? h('div', { className: 'ds-error' }, '偏好读取失败：' + loadError) : null,
    loading ? h('div', { className: 'ds-muted' }, '载入偏好中…') : null,
    doc && bound
      ? h(
          'div',
          { className: 'ds-pref-grid' },
          renderField(
            'work_mode',
            h(
              'select',
              {
                'data-testid': 'pref-work_mode',
                value: form.work_mode,
                onChange: (event) => setForm(Object.assign({}, form, { work_mode: event.target.value })),
              },
              optionsFor('work_mode').map((option) => h('option', { key: option.value, value: option.value }, option.label)),
            ),
          ),
          renderField(
            'contract_entity',
            h(
              'select',
              {
                'data-testid': 'pref-contract_entity',
                value: form.contract_entity,
                onChange: (event) => setForm(Object.assign({}, form, { contract_entity: event.target.value })),
              },
              optionsFor('contract_entity').map((option) => h('option', { key: option.value, value: option.value }, option.label)),
            ),
          ),
          renderField(
            'excluded_subtypes',
            h('textarea', {
              'data-testid': 'pref-excluded_subtypes',
              value: form.excluded_subtypes,
              placeholder: '每行一项；留空表示不限制',
              onChange: (event) => setForm(Object.assign({}, form, { excluded_subtypes: event.target.value })),
            }),
          ),
          renderField(
            'min_budget_note',
            h('input', {
              'data-testid': 'pref-min_budget_note',
              value: form.min_budget_note,
              placeholder: '例如：预算明确低于3000元；留空表示不限制',
              onChange: (event) => setForm(Object.assign({}, form, { min_budget_note: event.target.value })),
            }),
          ),
          renderField(
            'extra_exclusions',
            h('textarea', {
              'data-testid': 'pref-extra_exclusions',
              value: form.extra_exclusions,
              placeholder: '每行一项；留空表示不限制',
              onChange: (event) => setForm(Object.assign({}, form, { extra_exclusions: event.target.value })),
            }),
          ),
          h(
            'div',
            { className: 'ds-split' },
            h(
              'button',
              { type: 'button', 'data-primary': 'true', 'data-testid': 'preferences-save', disabled: props.busy || !bound, onClick: save },
              '保存偏好（显式确认写入）',
            ),
            h(
              'button',
              { type: 'button', 'data-testid': 'preferences-clear', disabled: props.busy || !bound, onClick: clear },
              '清空偏好（恢复公共默认）',
            ),
          ),
          h(
            'div',
            { className: 'ds-muted' },
            '当前生效提示词 ' + ((doc.overrides && doc.overrides.feedback_hints && doc.overrides.feedback_hints.length) || 0) + ' 条（上限 8 条，客户底线优先置顶）；反馈排除 ' + ((doc.overrides && doc.overrides.feedback_exclude && doc.overrides.feedback_exclude.length) || 0) + ' 条。',
          ),
          doc.overrides && doc.overrides.has_override
            ? h(
                'div',
                { className: 'ds-evidence' },
                '已生效提示词：\n' + (doc.overrides.feedback_hints || []).join('\n'),
              )
            : h('div', { className: 'ds-muted' }, '尚未写入任何私有偏好覆盖文件（零侵入）。'),
          h('div', { className: 'ds-subtitle' }, '待确认建议（服务端按当前工作区包重算：至少 2 次有效重复，自动去噪）'),
          suggestions.length
            ? h(
                'div',
                { className: 'ds-prefs-list' },
                suggestions.map((suggestion) =>
                  h(
                    'label',
                    { key: suggestion.suggestion_id, className: 'ds-check', 'data-testid': 'suggestion-' + suggestion.suggestion_id },
                    h('input', {
                      type: 'checkbox',
                      checked: Boolean(selected[suggestion.suggestion_id]),
                      onChange: (event) =>
                        setSelected(Object.assign({}, selected, { [suggestion.suggestion_id]: event.target.checked })),
                    }),
                    h(
                      'span',
                      null,
                      h('strong', null, suggestion.label + '（' + suggestion.count + ' 次）'),
                      h('span', { className: 'ds-chip' }, suggestion.apply_mode || 'explicit_only'),
                      h('div', { className: 'ds-muted' }, suggestion.hint_text || ''),
                    ),
                  ),
                ),
              )
            : h('div', { className: 'ds-muted' }, '暂无达到阈值的待确认建议（单次拒绝只记直方图，不会自动写入）。'),
          h(
            'div',
            { className: 'ds-row' },
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'suggestions-confirm',
                disabled: props.busy || !bound || !suggestions.length || !Object.keys(selected).some((key) => selected[key]),
                onClick: confirmSuggestions,
              },
              '确认应用已勾选建议',
            ),
            h('span', { className: 'ds-muted' }, '只应用显式勾选的有效建议 ID；遗漏或空勾选不会退化成全量应用。'),
          ),
        )
      : null,
  )
}

function QueryPlanPanel(props) {
  const packs = props.packs || []
  const [localPackKey, setLocalPackKey] = React.useState('')
  const [goal, setGoal] = React.useState('')
  const [city, setCity] = React.useState('')
  const [plan, setPlan] = React.useState(null)
  const [busyLocal, setBusyLocal] = React.useState(false)
  const [error, setError] = React.useState('')
  const selectedKeyRef = React.useRef ? React.useRef('') : { current: '' }
  const localPreviewSeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const previewSeqRef = props.previewSeqRef || localPreviewSeqRef
  const requestSeqRef = previewSeqRef
  const scopeKeyRef = React.useRef ? React.useRef(String(props.scopeKey || '')) : { current: String(props.scopeKey || '') }
  const goalRef = React.useRef ? React.useRef('') : { current: '' }
  const cityRef = React.useRef ? React.useRef('') : { current: '' }
  const packKey = panelPackKey(packs, props.selectedPackKey, localPackKey)
  const choosePack = (value) => {
    setLocalPackKey(value)
    if (typeof props.onSelectPackKey === 'function') props.onSelectPackKey(value)
  }
  const selected = packs.find((item) => packKeyOf(item) === packKey) || null
  const selectedKey = selected ? packKeyOf(selected) : ''
  selectedKeyRef.current = selectedKey
  scopeKeyRef.current = String(props.scopeKey || '')
  goalRef.current = goal
  cityRef.current = city
  React.useEffect(() => {
    previewSeqRef.current += 1
    setPlan(null)
    setError('')
    setBusyLocal(false)
  }, [selectedKey, props.scopeKey])
  React.useEffect(() => {
    previewSeqRef.current += 1
    goalRef.current = ''
    cityRef.current = ''
    setGoal('')
    setCity('')
    setPlan(null)
    setError('')
    setBusyLocal(false)
  }, [props.scopeKey])
  const changeGoal = (value) => {
    goalRef.current = value
    previewSeqRef.current += 1
    setGoal(value)
    setPlan(null)
    setError('')
    setBusyLocal(false)
  }
  const changeCity = (value) => {
    cityRef.current = value
    previewSeqRef.current += 1
    setCity(value)
    setPlan(null)
    setError('')
    setBusyLocal(false)
  }
  const previewQueryPlan = () => {
    if (!selected || busyLocal || props.busy || props.switchingClient) return
    const requestKey = selectedKey
    const requestGoal = goal.trim()
    const requestCity = city.trim()
    const requestScope = String(props.scopeKey || scopeKeyRef.current || '')
    const seq = previewSeqRef.current + 1
    previewSeqRef.current = seq
    setBusyLocal(true)
    setError('')
    requestJson(
      API +
        '/query-plan' +
        withQuery('', {
          pack: selected.name,
          version: selected.version,
          goal: requestGoal,
          city: requestCity,
        }),
    )
      .then((doc) => {
        const currentScope = scopeKeyRef.current
        if (seq !== previewSeqRef.current || selectedKeyRef.current !== requestKey) return
        if (requestScope !== currentScope || !responseScopeMatches(currentScope, doc)) return
        if (goalRef.current.trim() !== requestGoal || cityRef.current.trim() !== requestCity) return
        const nextPlan = doc.plan || null
        if (!nextPlan || !nextPlan.pack || packKeyOf(nextPlan.pack) !== requestKey) {
          setPlan(null)
          setError('调词计划响应与当前行业包不一致，已丢弃过期结果')
          return
        }
        setPlan(nextPlan)
        setError('')
        props.onDone && props.onDone('已生成本任务/行业包的拒因调词预览（仅预览，不调用模型、不发起抓取、不自动重判或应用偏好）')
      })
      .catch((failure) => {
        const currentScope = scopeKeyRef.current
        if (seq !== previewSeqRef.current || selectedKeyRef.current !== requestKey) return
        if (requestScope !== currentScope) return
        if (goalRef.current.trim() !== requestGoal || cityRef.current.trim() !== requestCity) return
        setPlan(null)
        setError(errorText(failure))
      })
      .then(() => {
        if (
          seq === previewSeqRef.current &&
          selectedKeyRef.current === requestKey &&
          goalRef.current.trim() === requestGoal &&
          cityRef.current.trim() === requestCity
        ) {
          setBusyLocal(false)
        }
      })
  }
  const visiblePlan = plan && plan.pack && packKeyOf(plan.pack) === selectedKey ? plan : null
  return h(
    'div',
    { className: 'ds-card', 'data-testid': 'query-plan-panel' },
    h('div', { className: 'ds-title' }, '拒因调词与词表对账（仅当前任务/行业包）'),
    h(
      'div',
      { className: 'ds-row' },
      h(
        'select',
        {
          'data-testid': 'query-plan-pack',
          value: packKey,
          onChange: (event) => choosePack(event.target.value),
        },
        packs.map((item) =>
          h('option', { key: item.name + '@' + item.version, value: item.name + '@' + item.version }, item.display_name + '（' + item.name + '@' + item.version + '）'),
        ),
      ),
      h('input', { value: goal, 'data-testid': 'query-plan-goal', placeholder: '目标（选填）', onChange: (event) => changeGoal(event.target.value) }),
      h('input', { value: city, 'data-testid': 'query-plan-city', placeholder: '目标城市（选填）', onChange: (event) => changeCity(event.target.value) }),
      h(
        'button',
        {
          type: 'button',
          'data-testid': 'query-plan-preview',
          disabled: busyLocal || props.busy || props.switchingClient || !selected,
          onClick: previewQueryPlan,
        },
        '预览调词计划',
      ),
    ),
    h(
      'div',
      { className: 'ds-muted', 'data-testid': 'query-plan-split-hint' },
      '提示：直接用自然语言描述目标客户与诉求；真实跑批前会自动结合当前行业包与目标城市消化生成小红书买家检索词（可用「词」锁定精确词）。',
    ),
    error ? h('div', { className: 'ds-error' }, '调词计划失败：' + error) : null,
    visiblePlan
      ? h(
          'div',
          { className: 'ds-col', 'data-testid': 'query-plan-result' },
          h('div', { className: 'ds-muted' }, '基础词：' + (visiblePlan.base_queries || []).join(' ｜ ')),
          h('div', { className: 'ds-muted' }, '本轮查询：' + (visiblePlan.queries || []).join(' ｜ ')),
          (() => {
            const rejectHistogram = visiblePlan.reject_histogram || {}
            const histogramKeys = Object.keys(rejectHistogram)
            const histogramText = histogramKeys.length
              ? histogramKeys.map((key) => key + '×' + rejectHistogram[key]).join('，')
              : '暂无（0 次）'
            const minCount = Number(visiblePlan.min_tuning_count || 2)
            return h(
              'div',
              { className: 'ds-muted', 'data-testid': 'query-plan-reject-histogram' },
              '当前拒因直方图：' +
                histogramText +
                '（本工作区同包、按批隔离统计；同类拒因满 ' +
                String(minCount) +
                ' 次后可生成调词/偏好建议，仍需人工确认生效，不会自动重判或自动应用）',
            )
          })(),
          (visiblePlan.tuning || []).length
            ? h(
                'ul',
                null,
                (visiblePlan.tuning || []).map((entry) =>
                  h(
                    'li',
                    { key: entry.code, className: 'ds-row ds-muted' },
                    h('span', null, '拒因 ' + entry.code + ' ×' + entry.count),
                    h('span', { className: 'ds-chip' }, entry.action),
                    entry.added_terms && entry.added_terms.length ? h('span', null, '追加 ' + entry.added_terms.join('、')) : null,
                    h('span', null, entry.note || ''),
                  ),
                ),
              )
            : h('div', { className: 'ds-muted' }, '当前拒因直方图未达到调词阈值，本轮不自动改写查询词。'),
          h(
            'div',
            { className: 'ds-muted' },
            '早停阈值：空搜索 ' +
              String((visiblePlan.early_stop && visiblePlan.early_stop.max_empty_searches) || '—') +
              ' 次 / 重复 ' +
              String((visiblePlan.early_stop && visiblePlan.early_stop.max_duplicate_searches) || '—') +
              ' 次；词表对账：零产出 ' +
              String(((visiblePlan.word_audit && visiblePlan.word_audit.zero_yield) || []).length) +
              ' 个，已移除 ' +
              String(((visiblePlan.word_audit && visiblePlan.word_audit.removed) || []).length) +
              ' 个',
          ),
        )
      : null,
  )
}

function InsightsView(props) {
  const data = props.data
  const workspace = data.workspace || {}
  const workspaceStorage = workspace.storage || {}
  const scopeKey = String(workspaceStorage.mode || '') + '/' + String(workspaceStorage.workspace || '') + '/' + String(workspaceStorage.client || '')
  const readiness = data.readiness || {}
  const status = data.status || {}
  const funnel = (status.status && status.status.funnel) || status.funnel || {}
  const feedback = funnel.feedback || {}
  const risk = readiness.risk || {}
  const riskWalled = riskWallActive(risk)
  const riskResumeAllowed = riskResumable(risk)
  const readinessSources = readiness.sources || []
  const bskSource = readinessSources.find((entry) => entry.id === 'bsk') || {}
  const tikhubSource = readinessSources.find((entry) => entry.id === 'tikhub') || {}
  const tikhubBudget = tikhubSource.budget || {}
  const [testingLlm, setTestingLlm] = React.useState(false)
  const [llmResult, setLlmResult] = React.useState(null)
  const [budgetUsd, setBudgetUsd] = React.useState(
    Number(tikhubBudget.budget_cents || 0) > 0
      ? tikhubBudget.budget_usd === undefined || tikhubBudget.budget_usd === null
        ? ''
        : String(tikhubBudget.budget_usd)
      : '',
  )
  const resumeInFlightRef = React.useRef ? React.useRef(false) : { current: false }
  React.useEffect(() => {
    resumeInFlightRef.current = false
  }, [scopeKey])
  const budgetUsdReady = !(!budgetUsd.trim() || !(Number(budgetUsd.trim()) > 0))
  const copied = (value) => props.setNotice('已复制路径：' + value)
  const copyError = (reason) => props.setNotice({ kind: 'error', text: '复制失败：' + reason })
  const testLlm = () => {
    if (testingLlm || props.busy) return
    setTestingLlm(true)
    setLlmResult(null)
    requestJson(API + '/settings/test-llm', { method: 'POST', body: { actor: 'human' } })
      .then((doc) => {
        setLlmResult(doc)
        props.setNotice({
          kind: doc.ok ? 'info' : 'error',
          text: doc.ok
            ? '真实模型连通检测通过（耗时 ' + String(doc.latency_ms || 0) + ' ms）；未返回密钥或地址'
            : '真实模型连通检测失败：' + String(doc.error_code || doc.error || '未知错误') + '；未回退样例判官',
        })
      })
      .catch((failure) => {
        props.setNotice({ kind: 'error', text: '真实模型连通检测失败：' + errorText(failure) })
      })
      .then(() => setTestingLlm(false))
  }
  const configureTikhub = (enabled) => {
    if (props.busy) return
    if (enabled && !budgetUsdReady) {
      props.setNotice({ kind: 'error', text: '请先输入大于 0 的美元上限后再手动开闸' })
      return
    }
    const body = { actor: 'human', confirm: true, source: 'tikhub', enabled }
    if (enabled) body.budget_usd = budgetUsd.trim()
    props.act(
      () => requestJson(API + '/settings/sources', { method: 'POST', body }),
      (doc) =>
        doc.enabled
          ? '付费源已开闸（仅本工作区设置，不发起任何请求）：预算上限 $' +
            String((doc.budget && doc.budget.budget_usd) || '0.00') +
            '，当前状态 ' +
            sourceStatusLabel(doc, riskWalled)
          : '付费源已关闭；本次操作不发起任何请求，样例源不受影响。',
    )
  }
  const resumeRisk = () => {
    if (props.busy || props.switchingClient) return
    if (resumeInFlightRef.current) return
    resumeInFlightRef.current = true
    let pending
    try {
      pending = props.act(
        () => requestJson(API + '/risk/resume', { method: 'POST', body: { actor: 'human' } }),
        (doc) => {
          const notice =
            doc && doc.notice
              ? String(doc.notice)
              : '人工解除熔断清除熔断墙并重置环境失败计数/冷却；已用额度、当日计数、累计命中与加载计数保持不变。'
          const changed = Boolean(doc && doc.changed)
          return {
            text:
              notice +
              (changed
                ? ''
                : '（当前没有可解除的熔断墙；已用额度/当日计数/累计命中/加载计数与冷却不会重置）'),
            riskResume: true,
            riskChanged: changed,
          }
        },
      )
    } catch (error) {
      resumeInFlightRef.current = false
      throw error
    }
    Promise.resolve(pending).then(
      () => {
        resumeInFlightRef.current = false
      },
      () => {
        resumeInFlightRef.current = false
      },
    )
  }
  const risks = [
    ['总线索', funnel.total_leads],
    ['待审核', funnel.pending_review],
    ['待重判', funnel.needs_rejudge],
    ['未判定/中止', funnel.unresolved || 0],
    ['自动拒绝', funnel.rejected_auto],
    ['已通过', funnel.approved],
    ['人工拒绝', funnel.rejected_human],
    ['待推送', funnel.pending_push],
    ['已模拟交付', funnel.delivered_cards],
    ['待执行任务', funnel.pending_delivery_tasks],
    ['A 已联系', feedback.A],
    ['B 未联系', feedback.B],
    ['C 不感兴趣', feedback.C],
    ['D 已成单', feedback.D],
    ['待反馈', feedback.pending_feedback],
  ]
  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '看板 · 漏斗与回执'),
      h(
        'div',
        { className: 'ds-grid' },
        risks.map((entry) => h(Metric, { key: entry[0], label: entry[0], value: entry[1] || 0 })),
      ),
      h(
        'div',
        { className: 'ds-muted' },
        '口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝；待推送为「已通过」中尚未交付的子集。',
      ),
      h('div', { className: 'ds-muted' }, 'A 已联系不计为成交；仅 D 自成单。回执登记经本工作区本地记录与防重校验。'),
    ),
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '本机数据存放（路径可复制）'),
      h(
        'div',
        { className: 'ds-col' },
        (workspace.paths || []).map((entry) =>
          h(
            'div',
            { key: entry.label, className: 'ds-row' },
            h('span', { className: 'ds-muted' }, entry.label),
            h('span', { className: 'ds-path', 'data-testid': 'path-' + entry.label }, entry.path),
            h(CopyButton, { value: entry.path, busy: props.busy, onCopied: copied, onCopyError: copyError }),
          ),
        ),
        h(
          'div',
          { className: 'ds-row ds-muted' },
          h('span', null, '数据库大小 ' + formatBytes(workspace.storage && workspace.storage.db_size_bytes)),
          h('span', null, '导出历史 ' + ((workspace.exports && workspace.exports.length) || 0) + ' 条'),
        ),
        h('div', { className: 'ds-subtitle' }, '导出历史'),
        (workspace.exports || []).length
          ? h(
              'ul',
              null,
              (workspace.exports || []).map((entry) =>
                h(
                  'li',
                  { key: entry.export_id, className: 'ds-lead' },
                  h(
                    'div',
                    { className: 'ds-lead-head' },
                    h('span', { className: 'ds-chip' }, entry.kind),
                    h('span', null, entry.relative_path),
                    h('span', { className: 'ds-muted' }, entry.item_count + ' 条 · ' + formatBytes(entry.size_bytes)),
                  ),
                  h(
                    'div',
                    { className: 'ds-row' },
                    h('span', { className: 'ds-path' }, entry.path),
                    h(CopyButton, { value: entry.path, busy: props.busy, onCopied: copied, onCopyError: copyError }),
                  ),
                  h('span', { className: 'ds-muted' }, '导出时间 ' + formatAge(entry.exported_at)),
                ),
              ),
            )
          : h('div', { className: 'ds-muted' }, '暂无导出记录。可在「线索库」导出 CSV / HTML。'),
      ),
    ),
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '就绪体检与熔断状态'),
      h(
        'div',
        { className: 'ds-row' },
        h(
          'span',
          {
            className:
              'ds-chip ' +
              (risk.abnormal || riskWalled || risk.walled || risk.tripped || risk.blocked_reason
                ? 'ds-chip-bad'
                : 'ds-chip-ok'),
          },
          risk.abnormal
            ? SOURCE_STATUS_LABELS.state_abnormal
            : riskWalled && riskResumeAllowed
              ? '风控熔断（需人工恢复）'
              : riskWalled
                ? '已熔断（不可人工解除）'
                : risk.walled || risk.tripped
                  ? '已熔断（人工恢复）'
                  : risk.blocked_reason
                    ? '已阻断：' + risk.blocked_reason
                    : '正常',
        ),
        h('span', { className: 'ds-chip' }, '累计命中 ' + (risk.risk_hits === undefined ? '—' : risk.risk_hits)),
        h('span', { className: 'ds-chip' }, '今日 ' + (risk.rounds_today === undefined ? '—' : risk.rounds_today) + '/' + (risk.daily_limit === undefined ? '—' : risk.daily_limit)),
        h('span', { className: 'ds-chip' }, '冷却 ' + (risk.cooldown_s === undefined ? '—' : risk.cooldown_s) + 's'),
      ),
      riskWalled && riskResumeAllowed
        ? h(
            'div',
            { className: 'ds-error', 'data-testid': 'risk-wall-banner' },
            '风控熔断（需人工恢复）：所有抓取源（含 BSK 免费只读线、TikHub 付费只读线与离线样例）启动都会被后端 409 阻断；请确认后点击「人工解除熔断」。',
          )
        : null,
      risk.abnormal
        ? h(
            'div',
            { className: 'ds-error', 'data-testid': 'risk-abnormal-banner' },
            '风险状态异常：按不放行处理，不会自动清理。',
          )
        : risk.wall_reason
          ? h('div', { className: 'ds-error' }, '熔断原因：' + risk.wall_reason)
          : risk.blocked_reason
            ? h(
                'div',
                { className: 'ds-warn' },
                '阻断原因：' +
                  risk.blocked_reason +
                  (riskResumeAllowed
                    ? '；人工恢复清除熔断墙并重置环境失败计数/冷却，不重置额度或当日计数。'
                    : '；当前不可人工解除，按不放行处理。'),
              )
            : h('div', { className: 'ds-muted' }, '当前无熔断；真实判官、BSK 免费只读线与 TikHub 付费线按本工作区配置与限额就绪，未就绪时不会回退样例。'),
      riskResumeAllowed
        ? h(
            'div',
            { className: 'ds-row' },
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'risk-resume-btn',
                disabled: props.busy || props.switchingClient,
                onClick: resumeRisk,
              },
              '人工解除熔断',
            ),
            h(
              'span',
              { className: 'ds-muted' },
              '不会重置已用额度、当日计数、累计命中与 BSK 加载计数；仅清除熔断墙并重置环境失败计数/冷却。',
            ),
          )
        : null,
      h(
        'div',
        { className: 'ds-col' },
        (readiness.sources || []).map((source) =>
          h(
            'div',
            { key: source.id, className: 'ds-col', 'data-testid': 'source-status-' + source.id },
            h(
              'div',
              { className: 'ds-row' },
              h(
                'span',
                {
                  className:
                    'ds-chip ' +
                    (riskWalled ? 'ds-chip-bad' : source.available ? 'ds-chip-ok' : 'ds-chip-warn'),
                },
                riskWalled
                  ? risk.abnormal
                    ? SOURCE_STATUS_LABELS.state_abnormal
                    : SOURCE_STATUS_LABELS.risk_wall
                  : sourceStatusLabel(source),
              ),
              h('span', null, source.label),
              h(
                'span',
                { className: 'ds-muted' },
                source.id +
                  (source.configured ? ' · 已检测到配置项' : ' · 未配置') +
                  (source.reason ? ' · 原因 ' + source.reason : '') +
                  (source.detail ? ' · ' + source.detail : ''),
              ),
            ),
            source.id === 'bsk' && source.login_guide
              ? h('div', { className: 'ds-muted', 'data-testid': 'bsk-login-guide' }, '登录/隔离指引：' + source.login_guide)
              : null,
            source.id === 'bsk' && source.missing_keys && source.missing_keys.length
              ? h('div', { className: 'ds-warn' }, '缺少配置项：' + source.missing_keys.join('、') + '（仅读取本工作区 secrets.env）')
              : null,
            source.id === 'bsk' && source.limits
              ? h(
                  'div',
                  { className: 'ds-muted' },
                  bskLimitsSummary(source.limits),
                )
              : null,
            source.id === 'tikhub' && source.budget
              ? h(
                  'div',
                  { className: 'ds-muted', 'data-testid': 'tikhub-cost-summary' },
                  '付费预算：上限 $' +
                    String(source.budget.budget_usd || '0.00') +
                    '（' +
                    String(source.budget.budget_cents || 0) +
                    ' 美分），已用 $' +
                    String(source.budget.spent_usd || '0.00') +
                    '，预留 $' +
                    String(source.budget.reserved_usd || '0.00') +
                    '，可用 $' +
                    String(source.budget.available_usd || '0.00') +
                    '；单次 $' +
                    String(source.cost_usd || '0.01') +
                    '；全局 API 单批上限 ≤' +
                    String((source.limits && source.limits.batch_max_requests) || '—') +
                    '；小批试跑本批 ≤' +
                    String(
                      ((source.limits && source.limits.small_trial) || TIKHUB_SMALL_TRIAL_OPTIONS)
                        .max_requests,
                    ) +
                    ' 次（' +
                    String(
                      ((source.limits && source.limits.small_trial) || TIKHUB_SMALL_TRIAL_OPTIONS)
                        .max_queries,
                    ) +
                    ' 查询/' +
                    String(
                      ((source.limits && source.limits.small_trial) || TIKHUB_SMALL_TRIAL_OPTIONS)
                        .max_notes,
                    ) +
                    ' 详情/每篇 1 次首屏评论，0 重试，最高 $' +
                    String(
                      ((source.limits && source.limits.small_trial) || {})
                        .estimated_max_cost_usd || '0.05',
                    ) +
                    '）' +
                    (source.trial && source.trial.active
                      ? '；本次试跑累计 ' +
                        String(source.trial.requests_used || 0) +
                        '/' +
                        String(source.trial.max_requests || 0) +
                        ' 次，试跑预算 ' +
                        String(source.trial.budget_cents || 0) +
                        ' 美分'
                      : '；累计按显式预算') +
                    '，不翻页',
                )
              : null,
          ),
        ),
        h(
          'div',
          { className: 'ds-col' },
          h(
            'div',
            { className: 'ds-row' },
            h('span', { className: 'ds-chip ' + ((readiness.judge && readiness.judge.available) ? 'ds-chip-ok' : 'ds-chip-warn') }, '真实判官'),
            h(
              'span',
              null,
              readiness.judge && readiness.judge.real_model_ready ? '已配置（OpenAI 兼容）' : '未配置（真实来源不回退样例）',
            ),
            h('span', { className: 'ds-muted' }, (readiness.judge && readiness.judge.detail) || ''),
          ),
          readiness.judge && readiness.judge.error_code
            ? h('div', { className: 'ds-warn' }, '模型配置原因：' + readiness.judge.error_code)
            : null,
          h(
            'div',
            { className: 'ds-row' },
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'test-llm',
                disabled: props.busy || testingLlm,
                onClick: testLlm,
              },
              testingLlm ? '检测中…' : '检测模型连通',
            ),
            llmResult
              ? h(
                  'span',
                  { className: 'ds-muted', 'data-testid': 'test-llm-result' },
                  (llmResult.ok ? '连通正常' : '连通失败：' + String(llmResult.error_code || llmResult.error || 'error')) +
                    '（' +
                    String(llmResult.latency_ms || 0) +
                    'ms；不回传密钥/地址/原文）',
                )
              : null,
          ),
        ),
        h(
          'div',
          { className: 'ds-card', 'data-testid': 'tikhub-controls' },
          h('div', { className: 'ds-subtitle' }, 'TikHub 付费源开关与预算（人类显式操作）'),
          h(
            'div',
            { className: 'ds-row' },
            h('span', { className: 'ds-muted' }, '预算上限（美元）'),
            h('input', {
              value: budgetUsd,
              'data-testid': 'tikhub-budget-input',
              placeholder: '例如 0.42',
              onChange: (event) => setBudgetUsd(event.target.value),
            }),
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'tikhub-open',
                disabled: props.busy || !budgetUsdReady,
                onClick: () => configureTikhub(true),
              },
              '开闸并设置预算',
            ),
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'tikhub-close',
                disabled: props.busy || !tikhubSource.enabled,
                onClick: () => configureTikhub(false),
              },
              '关闭付费源',
            ),
          ),
          !budgetUsdReady
            ? h(
                'div',
                { className: 'ds-warn', 'data-testid': 'tikhub-budget-hint' },
                '请先输入大于 0 的美元上限后再手动开闸',
              )
            : null,
          h(
            'div',
            { className: 'ds-muted' },
            '默认锁闭零请求。仅本工作区、人工确认（actor=human, confirm=true）、凭据与正数预算共同满足后才会请求；开闸/关闸本身不发起任何网络请求，样例源不受影响。当前状态：' +
              (riskWalled
                ? risk.abnormal
                  ? SOURCE_STATUS_LABELS.state_abnormal
                  : SOURCE_STATUS_LABELS.risk_wall
                : sourceStatusLabel(tikhubSource)) +
              '，已用 $' +
              String(tikhubBudget.spent_usd || '0.00') +
              ' / 上限 $' +
              String(tikhubBudget.budget_usd || '0.00'),
          ),
        ),
        (readiness.sinks || []).map((sink) =>
          h(
            'div',
            { key: sink.id, className: 'ds-row' },
            h('span', { className: 'ds-chip ' + (sink.available ? 'ds-chip-ok' : 'ds-chip-warn') }, sink.available ? '可用' : '未接入'),
            h('span', null, sink.label),
            h('span', { className: 'ds-muted' }, sink.status + (sink.simulated ? ' · 仅本地模拟，无真实外发' : '') + (sink.configured ? ' · 已检测到配置项' : ' · 未配置')),
          ),
        ),
      ),
    ),
    h(QueryPlanPanel, {
      packs: data.packs || [],
      selectedPackKey: props.selectedPackKey,
      onSelectPackKey: props.onSelectPackKey,
      scopeKey: props.scopeKey !== undefined ? String(props.scopeKey || '') : scopeKey,
      switchingClient: Boolean(props.switchingClient),
      previewSeqRef: props.previewSeqRef,
      busy: props.busy || testingLlm,
      onDone: (text) => props.setNotice({ kind: 'info', text }),
    }),
    h(PreferencesPanel, {
      packs: data.packs || [],
      selectedPackKey: props.selectedPackKey,
      onSelectPackKey: props.onSelectPackKey,
      scopeKey: props.scopeKey !== undefined ? String(props.scopeKey || '') : scopeKey,
      expectedWorkspace: workspaceStorage.workspace || '',
      expectedClient: workspaceStorage.client || '',
      busy: props.busy,
      nonce: props.nonce,
      act: props.act,
      setNotice: props.setNotice,
    }),
  )
}

function DeepSalePanel() {
  const [data, setData] = React.useState(null)
  const [loading, setLoading] = React.useState(true)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState(null)
  const [notice, setNotice] = React.useState(null)
  const [view, setView] = React.useState('tasks')
  const [nonce, setNonce] = React.useState(0)
  const [packSelection, setPackSelection] = React.useState({ key: '', source: '' })
  const [switchingClient, setSwitchingClient] = React.useState(false)
  const refreshSeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const runsPollSeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const previewSeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const activeScopeRef = React.useRef ? React.useRef('') : { current: '' }
  const actSeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const actInFlightRef = React.useRef ? React.useRef(false) : { current: false }
  const selectedPackKey = packSelection.key
  const setSelectedPackKey = (value) => {
    const available = ((data && data.packs) || []).some((entry) => packKeyOf(entry) === value)
    if (!available) return
    setPackSelection((current) => ({ key: value, source: 'manual', scope: (current && current.scope) || '' }))
  }

  const refresh = React.useCallback(() => {
    const seq = refreshSeqRef.current + 1
    refreshSeqRef.current = seq
    runsPollSeqRef.current += 1
    const requestScope = activeScopeRef.current
    setSwitchingClient(true)
    setLoading(true)
    return Promise.all([
      requestJson(API + '/status'),
      requestJson(API + '/packs'),
      requestJson(API + '/runs'),
      requestJson(API + '/rejudge/queue'),
      requestJson(API + '/deliveries'),
      requestJson(API + '/leads' + withQuery('', { state: 'pending_review', limit: 300 })),
      requestJson(API + '/workspace'),
      requestJson(API + '/readiness'),
    ])
      .then(([status, packs, runs, queue, deliveries, pending, workspace, readiness]) => {
        if (seq !== refreshSeqRef.current) return
        if (requestScope !== activeScopeRef.current) return
        const nextPacks = packs.packs || []
        const nextRuns = runs.runs || []
        const nextScope = scopeKeyFromDocuments(workspace, status)
        const responses = [status, packs, runs, queue, deliveries, pending, workspace, readiness]
        if (nextScope && !responses.every((document) => responseScopeMatches(nextScope, document))) {
          return
        }
        const previousScope = activeScopeRef.current
        const scopeChanged = Boolean(previousScope) && Boolean(nextScope) && nextScope !== previousScope
        if (scopeChanged) {
          runsPollSeqRef.current += 1
          previewSeqRef.current += 1
          actSeqRef.current += 1
          actInFlightRef.current = false
        }
        if (nextScope) activeScopeRef.current = nextScope
        setPackSelection((current) => resolvePackSelection(current, nextPacks, nextRuns, nextScope))
        setData({
          status,
          packs: nextPacks,
          runs: nextRuns,
          queue: queue || { queue: [], count: 0 },
          deliveries: deliveries || { items: [], targets: [] },
          leadsPending: pending.leads || [],
          leads: pending.leads || [],
          workspace,
          readiness,
        })
        if (scopeChanged) {
          setNotice(null)
          setError(null)
          setBusy(false)
        } else {
          setNotice((current) => nextStopNotice(current, nextRuns))
          setError(null)
        }
        setNonce((value) => value + 1)
      })
      .catch((failure) => {
        if (seq !== refreshSeqRef.current) return
        if (requestScope !== activeScopeRef.current) return
        setError(errorText(failure))
      })
      .then(() => {
        if (seq !== refreshSeqRef.current) return
        setLoading(false)
        setSwitchingClient(false)
      })
  }, [])

  React.useEffect(() => {
    refresh()
  }, [refresh])

  const activeRunId = data
    ? (data.runs || []).filter((run) => run.status === 'queued' || run.status === 'running').map((run) => run.run_id)[0] || ''
    : ''
  const refreshRuns = React.useCallback(() => {
    const seq = runsPollSeqRef.current + 1
    runsPollSeqRef.current = seq
    const requestScope = activeScopeRef.current
    return requestJson(API + '/runs')
      .then((doc) => {
        if (seq !== runsPollSeqRef.current) return null
        if (requestScope !== activeScopeRef.current) return null
        if (!responseScopeMatches(activeScopeRef.current, doc)) return null
        const nextRuns = doc.runs || []
        setData((previous) => (previous ? Object.assign({}, previous, { runs: nextRuns }) : previous))
        setNotice((current) => nextStopNotice(current, nextRuns))
        return nextRuns.some((run) => run.status === 'queued' || run.status === 'running')
      })
      .catch(() => null)
  }, [])
  React.useEffect(() => {
    if (!activeRunId) return undefined
    const pollRuns = () => {
      refreshRuns().then((stillActive) => {
        if (stillActive === false) {
          clearInterval(timer)
          refresh()
        }
      })
    }
    const timer = setInterval(() => {
      pollRuns()
    }, 500)
    return () => clearInterval(timer)
  }, [activeRunId, refresh, refreshRuns])

  const act = React.useCallback(
    (operation, message) => {
      if (actInFlightRef.current) return Promise.resolve(null)
      const seq = actSeqRef.current + 1
      actSeqRef.current = seq
      actInFlightRef.current = true
      const requestScope = activeScopeRef.current
      setBusy(true)
      setNotice(null)
      return Promise.resolve()
        .then(operation)
        .then((document) => {
          if (actSeqRef.current !== seq) return null
          if (requestScope !== activeScopeRef.current) return null
          if (!responseScopeMatches(activeScopeRef.current, document)) return null
          const result = typeof message === 'function' ? message(document) : message || '操作成功'
          if (result && typeof result === 'object') {
            if (!responseScopeMatches(activeScopeRef.current, result)) return null
            setNotice(Object.assign({ kind: 'info' }, result))
          } else {
            setNotice({ kind: 'info', text: String(result) })
          }
          return refresh()
        })
        .catch((failure) => {
          if (actSeqRef.current !== seq) return null
          if (requestScope !== activeScopeRef.current) return null
          setNotice({ kind: 'error', text: '操作失败：' + errorText(failure) })
          return refresh().catch(() => {})
        })
        .then(() => {
          if (actSeqRef.current !== seq) return null
          actInFlightRef.current = false
          setBusy(false)
          return null
        })
    },
    [refresh],
  )

  const switchView = (next) => {
    setView(next)
    refresh()
  }

  const refreshAll = () => {
    setNotice((current) => (current && current.kind === 'info' ? null : current))
    refresh()
  }

  const gotoInsights = (lead) => {
    const packKey =
      lead && lead.pack_name && lead.pack_version
        ? lead.pack_name + '@' + lead.pack_version
        : ''
    const available = ((data && data.packs) || []).some((entry) => packKeyOf(entry) === packKey)
    if (packKey && available) {
      setPackSelection((current) => ({ key: packKey, source: 'manual', scope: (current && current.scope) || '' }))
    }
    setView('insights')
    refresh()
  }

  const identity = data && data.status ? data.status : null
  const activeScopeKey = data ? scopeKeyFromDocuments(data.workspace, data.status) : ''
  const connected = Boolean(data) && !error
  const packSelectionHint =
    data && selectedPackKey
      ? packSelection.source === 'fallback'
        ? '本工作区无有效历史任务包，已明确回退到首个可用行业包：' + selectedPackKey
        : packSelection.source === 'recent'
          ? '已按本工作区最近有效任务包选中：' + selectedPackKey
          : '当前手动选择行业包：' + selectedPackKey
      : ''
  return h(
    'div',
    { id: STYLE_ID, 'data-testid': 'deepsale-root' },
    h('style', null, STYLE),
    h(
      'div',
      { className: 'ds-card' },
      h(
        'div',
        { className: 'ds-row' },
        h('span', { className: 'ds-title' }, 'DeepSale OSS'),
        identity ? h('span', { className: 'ds-chip' }, String(identity.mode || '') + '/' + String(identity.client || '')) : null,
        h('span', { className: connected ? 'ds-ok' : 'ds-bad' }, loading && !data ? '连接中…' : connected ? '● 已连接本实例引擎' : '● 引擎不可用'),
      ),
      identity
        ? h(
            'div',
            { className: 'ds-row ds-muted' },
            h('span', null, '工作区 ' + String(identity.workspace || '')),
            h('span', null, '实例 ' + String(identity.instance_id || '')),
            h('span', null, data && data.readiness && data.readiness.real_integrations_ready ? '真实能力已按配置就绪（来源与判官按工作区）' : '离线样例模式'),
          )
        : h('div', { className: 'ds-muted' }, '尚未取得本实例身份。'),
      h(
        'div',
        { className: 'ds-tabs' },
        VIEWS.map((entry) =>
          h(
            'button',
            {
              key: entry.id,
              type: 'button',
              'data-testid': 'tab-' + entry.id,
              'data-active': view === entry.id ? 'true' : 'false',
              onClick: () => switchView(entry.id),
            },
            entry.label,
          ),
        ),
        h('button', { type: 'button', 'data-testid': 'refresh-all', disabled: busy || loading, onClick: refreshAll }, '刷新'),
      ),
    ),
    error
      ? h('div', { className: 'ds-error' }, 'DeepSale 引擎查询失败：' + error + '\n不会显示旧缓存，也不会假装成功。')
      : null,
    notice ? h('div', { className: noticeClass(notice), 'data-testid': 'notice' }, noticeText(notice)) : null,
    !data && loading ? h('div', { className: 'ds-card ds-muted' }, '载入本机工作区数据…') : null,
    packSelectionHint
      ? h('div', { className: 'ds-muted', 'data-testid': 'selected-pack-hint' }, packSelectionHint)
      : null,
    data
      ? h(
          'div',
          { className: 'ds-col', 'data-testid': 'view-' + view },
          view === 'tasks'
            ? h(TasksView, {
                data,
                busy,
                act,
                loading,
                nonce,
                setNotice,
                selectedPackKey,
                onSelectPackKey: setSelectedPackKey,
                scopeKey: activeScopeKey,
                switchingClient,
              })
            : view === 'review'
              ? h(ReviewView, { data, busy, act, loading })
              : view === 'push'
                ? h(PushView, { data, busy, act, loading })
                : view === 'leads'
                  ? h(LeadsView, {
                      data,
                      busy,
                      act,
                      loading,
                      nonce,
                      setNotice,
                      onGotoTuning: gotoInsights,
                    })
                  : h(InsightsView, {
                      data,
                      busy,
                      act,
                      nonce,
                      setNotice,
                      selectedPackKey,
                      onSelectPackKey: setSelectedPackKey,
                      scopeKey: activeScopeKey,
                      switchingClient,
                      previewSeqRef,
                    }),
        )
      : null,
  )
}

const DeepSaleIcon = (props) => {
  const size = (props && props.size) || 18
  return h(
    'svg',
    {
      width: size,
      height: size,
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      strokeWidth: 1.8,
      strokeLinecap: 'round',
      strokeLinejoin: 'round',
      'aria-hidden': 'true',
    },
    h('path', { d: 'M3 17l5-6 4 3 4-6 5 4' }),
    h('circle', { cx: 8, cy: 11, r: 1.4 }),
    h('path', { d: 'M3 21h18' }),
  )
}

/**
 * Entry point the host module loader calls.
 * @param {object} ctx the browser Cordis context
 */
function apply(ctx) {
  if (!ctx || !ctx.slots || typeof ctx.slots.register !== 'function') return
  if (typeof ctx.slots.inject === 'function') {
    ctx.slots.inject('sidebar.panellist', () =>
      ctx.slots.register(
        { name: 'sidebar.panellist', id: PANEL_ID, order: 30, label: () => 'DeepSale OSS' },
        DeepSaleIcon,
      ),
    )
    ctx.slots.inject('main', () =>
      ctx.slots.register({ name: 'main', key: PANEL_ID }, DeepSalePanel),
    )
    return
  }
  // A minimal context (tests) may register directly.
  ctx.slots.register(
    { name: 'sidebar.panellist', id: PANEL_ID, order: 30, label: () => 'DeepSale OSS' },
    DeepSaleIcon,
  )
  ctx.slots.register({ name: 'main', key: PANEL_ID }, DeepSalePanel)
}

module.exports = {
  name: 'deepsale-client',
  inject: ['slots'],
  apply,
  DeepSalePanel,
  DeepSaleIcon,
  LeadRow,
  safeSourceUrl,
  formatAge,
  nextStopNotice,
  runPackKey,
  packKeyOf,
  recentValidPackKey,
  resolvePackSelection,
  panelPackKey,
  TIKHUB_SMALL_TRIAL_OPTIONS,
  TIKHUB_SMALL_TRIAL_SINGLE_OPTIONS,
  resolveSmallTrialQuote,
  smallTrialSummaryText,
  smallTrialPayloadOptions,
  TasksView,
  PushCard,
  PushView,
  LeadsView,
  QueryPlanPanel,
  PreferencesPanel,
  InsightsView,
  formatBytes,
  PANEL_ID,
  VIEWS,
  QUICK_REJECT_REASONS,
  DELIVERY_STATUS_LABELS,
  STAGE_LABELS,
  SOURCE_LABELS,
  SOURCE_STATUS_LABELS,
  sourceStatusLabel,
  riskWallActive,
}
return module.exports}})
