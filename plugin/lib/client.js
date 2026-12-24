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
  { id: 'review', label: '线索处理' },
  { id: 'leads', label: '线索库' },
  { id: 'dashboard', label: '数据看板' },
  { id: 'insights', label: '设置' },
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


const DELIVERY_STATUS_LABELS = {
  awaiting_authorize: '待推送',
  pending_execute: '已授权待执行（本地模拟）',
  sending: '本地模拟中',
  delivered: '已本地模拟交付',
  failed: '本地模拟失败（可重试）',
  needs_reconcile: '待核对（暂停执行）',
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
  request_limit_reached: '已达请求上限',
  risk_wall: '风控熔断（需人工恢复）',
  cooldown: '失败冷却中',
  load_cap_reached: '已达加载总上限',
  batch_cooldown: '批间冷却中',
  state_abnormal: '状态异常（不放行）',
}

const SOURCE_REASON_LABELS = {
  usage_state_abnormal: '用量状态异常',
  risk_state_abnormal: '风控状态异常',
  risk_wall: '风控熔断',
  wall: '风控熔断',
  cooldown_active: '失败冷却中',
  load_limit_reached: '已达加载上限',
  batch_cooldown: '批间冷却中',
  budget_state_abnormal: '预算状态异常',
  egress_state_abnormal: '出站状态异常',
  trial_state_abnormal: '试跑状态异常',
  egress_closed: '付费源未开闸',
  credential_missing: '缺少凭据',
  invalid_call_cost_cents: '单次成本配置异常',
  budget_missing: '缺少预算',
  request_limit_reached: '已达请求上限',
  budget_below_unit_cost: '预算低于单次成本',
  status_unavailable: '状态读取失败',
}

function sourceReasonLabel(reason) {
  const raw = reason === undefined || reason === null ? '' : String(reason).trim()
  if (!raw) return ''
  return SOURCE_REASON_LABELS[raw] || '来源当前受限'
}

const RISK_REASON_LABELS = {
  wall: '风控熔断',
  daily_limit: '今日轮次限额已用尽',
  cooldown: '失败冷却中',
  state_abnormal: '风控状态异常（按不放行）',
  risk_blocked: '风控阻断',
}

function riskReasonLabel(reason) {
  const raw = reason === undefined || reason === null ? '' : String(reason).trim()
  if (!raw) return ''
  return RISK_REASON_LABELS[raw] || '已触发风控保护（需人工确认）'
}

const LLM_ERROR_LABELS = {
  PROBE_FAILED: '端点未返回有效连通响应',
  TIMEOUT: '连接超时',
  NETWORK_ERROR: '网络不可达',
  TRANSPORT_ERROR: '传输异常',
  redirect_forbidden: '端点发生重定向（安全拦截）',
  invalid_response: '端点响应格式无效',
  response_unreadable: '端点响应无法读取',
  api_error: '模型接口返回错误',
  http_error: '模型接口请求失败',
  NO_MODEL_AVAILABLE: '没有可用模型',
  STOPPED: '检测已停止',
  llm_not_configured: '真实模型尚未配置完成',
}

function llmErrorLabel(code) {
  const raw = code === undefined || code === null ? '' : String(code).trim()
  if (!raw) return '连通检测未通过'
  if (LLM_ERROR_LABELS[raw]) return LLM_ERROR_LABELS[raw]
  if (/^http_\d+$/.test(raw)) return '模型接口返回 HTTP ' + raw.slice(5) + ' 错误'
  return '连通检测未通过'
}

function llmFailureLabel(failure) {
  const message = String((failure && failure.message) || failure || '').trim()
  if (!message) return '连通检测未通过'
  const code = message.split('：')[0].trim()
  if (LLM_ERROR_LABELS[code]) return LLM_ERROR_LABELS[code]
  if (/^http_\d+$/.test(code)) return '模型接口返回 HTTP ' + code.slice(5) + ' 错误'
  if (code === 'llm_not_configured') return '真实模型尚未配置完成'
  if (/^[A-Z][A-Z0-9_]+$/.test(code)) return '连通检测未通过'
  if (/[一-鿿]/.test(message)) return message
  return '网络异常或端点不可达'
}

function budgetDraftFromSource(source) {
  const budget = (source && source.budget) || {}
  return Number(budget.budget_cents || 0) > 0
    ? budget.budget_usd === undefined || budget.budget_usd === null
      ? ''
      : String(budget.budget_usd)
    : ''
}

const SINK_STATUS_LABELS = {
  ready: '可用',
  not_implemented: '2C 接入',
  disabled: '未启用',
  not_configured: '未配置',
  unavailable: '未接入',
}

const FEEDBACK_LABELS = {
  A: 'A 已联系',
  B: 'B 未联系',
  C: 'C 不感兴趣',
  D: 'D 已成单',
}

const FEEDBACK_STATE_LABELS = {
  contacted: '已联系',
  not_contacted: '未联系',
  not_interested: '不感兴趣',
  deal: '已成单',
}

function feedbackLabel(entry) {
  if (!entry || typeof entry !== 'object') return ''
  const reply = String(entry.reply || '').trim().toUpperCase()
  if (reply && FEEDBACK_LABELS[reply]) return FEEDBACK_LABELS[reply]
  const state = String(entry.state || '').trim()
  if (state && FEEDBACK_STATE_LABELS[state]) return FEEDBACK_STATE_LABELS[state]
  return reply || '已登记'
}

function runStatusLabel(status) {
  return STAGE_LABELS[status] || '状态更新'
}

function sourceStatusLabel(source, riskWalled) {
  if (riskWalled) return SOURCE_STATUS_LABELS.risk_wall
  if (!source) return '未知'
  if (source.available) return '可用'
  return SOURCE_STATUS_LABELS[source.status] || '当前不可用'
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

function defaultRunSource(readiness) {
  if (riskWallActive(readiness && readiness.risk)) return 'sample'
  const sources = (readiness && readiness.sources) || []
  const bsk = sources.find((entry) => entry && entry.id === 'bsk')
  return bsk && bsk.available === true ? 'bsk' : 'sample'
}

// The host main panel is a height-constrained flex column under an overflow-hidden
// ancestor, so the plugin root itself owns the bounded vertical scroll container.
const STYLE = `
#deepsale-oss-root {
  --ds-bg: #ededf0;
  --ds-surface: #ffffff;
  --ds-surface-2: #f7f7f9;
  --ds-line: #e0e1e6;
  --ds-line-soft: #ececf0;
  --ds-text: #1c2024;
  --ds-text-2: #60646c;
  --ds-text-3: #7c8088;
  --ds-brand: #3fa9f5;
  --ds-accent: #40a8f8;
  --ds-accent-strong: #0090ff;
  --ds-accent-soft: #e6f4fe;
  --ds-accent-line: #acd8fc;
  --ds-ok: #30a46c;
  --ds-ok-soft: #e6f6eb;
  --ds-ok-line: #adddc0;
  --ds-ok-text: #218358;
  --ds-warn: #ffc53d;
  --ds-warn-soft: #fff7c2;
  --ds-warn-line: #f3d673;
  --ds-warn-text: #ab6400;
  --ds-err: #e5484d;
  --ds-err-soft: #feebec;
  --ds-err-line: #ffc8cd;
  --ds-err-text: #ce2c31;
  --ds-shadow-1: 0 1px 2px rgba(16, 24, 40, .04), 0 1px 3px rgba(16, 24, 40, .06);
  --ds-shadow-2: 0 4px 12px rgba(16, 24, 40, .08), 0 2px 4px rgba(16, 24, 40, .04);
  --ds-shadow-3: -16px 0 48px rgba(16, 24, 40, .12);
  display: flex;
  flex-direction: column;
  flex: 1 1 auto;
  height: 100%;
  max-height: 100%;
  min-height: 0;
  overflow-x: hidden;
  overflow-y: auto;
  overscroll-behavior: contain;
  gap: 10px;
  padding: 10px;
  width: 100%;
  max-width: 100%;
  box-sizing: border-box;
  position: relative;
  container-type: inline-size;
  container-name: dsroot;
  background: #ededf0;
  background: var(--ds-bg);
  color: var(--ds-text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 13px;
  line-height: 1.55;
  -webkit-font-smoothing: antialiased;
}
#deepsale-oss-root *,
#deepsale-oss-root *::before,
#deepsale-oss-root *::after { box-sizing: border-box; }
#deepsale-oss-root > * { flex-shrink: 0; }
#deepsale-oss-root > style { display: none; }
#deepsale-oss-root h1,
#deepsale-oss-root h2,
#deepsale-oss-root h3,
#deepsale-oss-root h4 { margin: 0; }
#deepsale-oss-root button { font: inherit; cursor: pointer; }
#deepsale-oss-root button:disabled { cursor: not-allowed; }
#deepsale-oss-root a { color: var(--ds-accent-strong); text-decoration: none; }
#deepsale-oss-root a:hover { text-decoration: underline; }

/* ── 外壳：左侧品牌导航 + 右侧主面板 ─────────────────────────── */
#deepsale-oss-root .ds-app {
  flex: 1 1 auto;
  width: 100%;
  height: 100%;
  min-height: 0;
  max-height: 100%;
  display: grid;
  grid-template-columns: 236px minmax(0, 1fr);
  gap: 10px;
  overflow: hidden;
  position: relative;
}
#deepsale-oss-root .ds-nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 12px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line);
  border-radius: 12px;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
}
#deepsale-oss-root .ds-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 40px;
  padding: 0 10px 10px;
  font-size: 14px;
  font-weight: 650;
  letter-spacing: -.01em;
  color: var(--ds-text);
  white-space: nowrap;
}
#deepsale-oss-root .ds-brand svg { color: var(--ds-brand); flex: 0 0 auto; }
#deepsale-oss-root .ds-brand-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
#deepsale-oss-root .ds-nav-refresh {
  margin-left: auto;
  width: 24px;
  height: 24px;
  padding: 0;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: 6px;
  background: transparent;
  color: var(--ds-text-3);
  font-size: 14px;
  line-height: 1;
}
#deepsale-oss-root .ds-nav-refresh:hover:not(:disabled) { color: var(--ds-text); background: #f1f1f3; }
#deepsale-oss-root .ds-nav-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  height: 34px;
  padding: 0 10px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--ds-text-2);
  font-size: 13.5px;
  font-weight: 400;
  text-align: left;
  transition: background .14s ease, color .14s ease;
}
#deepsale-oss-root .ds-nav-item > span {
  display: flex;
  align-items: center;
  gap: 9px;
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
#deepsale-oss-root .ds-nav-item svg { flex: 0 0 auto; opacity: .9; }
#deepsale-oss-root .ds-nav-item:hover { background: #f1f1f3; color: var(--ds-text); }
#deepsale-oss-root .ds-nav-item.on { background: #ececef; color: var(--ds-text); font-weight: 600; }
#deepsale-oss-root .ds-nav-item .badge {
  height: auto;
  padding: 0 2px;
  background: transparent;
  color: var(--ds-text-3);
  font-size: 11.5px;
  font-weight: 400;
}
#deepsale-oss-root .ds-nav-foot {
  margin-top: auto;
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 4px 2px;
  border-top: 1px solid var(--ds-line);
  font-size: 11.5px;
  color: var(--ds-text-3);
  min-width: 0;
}
#deepsale-oss-root .ds-eng { display: flex; align-items: center; gap: 6px; min-width: 0; }
#deepsale-oss-root .ds-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #b9bbc6;
  box-shadow: 0 0 0 3px #f0f0f3;
  flex: 0 0 auto;
}
#deepsale-oss-root .ds-dot.on { background: var(--ds-ok); box-shadow: 0 0 0 3px var(--ds-ok-soft); }
#deepsale-oss-root .ds-nav-scope { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-main {
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  overscroll-behavior: contain;
  padding: 28px 30px 48px;
  background: var(--ds-bg);
  border: 1px solid var(--ds-line);
  border-radius: 12px;
}

/* ── 页头 / 通用排版 ─────────────────────────────────────────── */
#deepsale-oss-root .ds-vhead {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 20px;
}
#deepsale-oss-root .ds-vhead h1 {
  font-size: 21px;
  font-weight: 650;
  letter-spacing: -.02em;
  line-height: 1.3;
}
#deepsale-oss-root .ds-vhead .ds-meta { margin-top: 5px; font-size: 12.5px; color: var(--ds-text-3); }
#deepsale-oss-root .ds-vhead-right { display: flex; align-items: center; gap: 8px; flex: 0 0 auto; flex-wrap: wrap; }
#deepsale-oss-root .ds-col { display: flex; flex-direction: column; gap: 10px; min-width: 0; }
#deepsale-oss-root .ds-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; min-width: 0; }
#deepsale-oss-root .ds-split { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; min-width: 0; }
#deepsale-oss-root .ds-muted { color: var(--ds-text-3); }
#deepsale-oss-root .ds-title { font-weight: 650; font-size: 14px; color: var(--ds-text); }
#deepsale-oss-root .ds-subtitle { font-weight: 600; font-size: 12.5px; color: var(--ds-text); }
#deepsale-oss-root .ds-note { margin-top: 8px; font-size: 12px; color: var(--ds-text-3); line-height: 1.55; }
#deepsale-oss-root .ds-ok { color: var(--ds-ok-text); }
#deepsale-oss-root .ds-bad { color: var(--ds-err-text); font-weight: 600; }
#deepsale-oss-root .ds-warn { color: var(--ds-warn-text); }
#deepsale-oss-root .ds-text { white-space: pre-wrap; line-height: 1.6; overflow-wrap: anywhere; }
#deepsale-oss-root .ds-path {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11.5px;
  white-space: pre-wrap;
  word-break: break-all;
  background: var(--ds-surface-2);
  border-radius: 6px;
  padding: 3px 6px;
}
#deepsale-oss-root .ds-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(110px, 1fr)); gap: 10px; }
#deepsale-oss-root .ds-metric {
  padding: 9px 10px;
  background: var(--ds-surface-2);
  border-radius: 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
#deepsale-oss-root .ds-metric > span { font-size: 12px; color: var(--ds-text-2); }
#deepsale-oss-root .ds-metric b { font-size: 20px; font-weight: 650; line-height: 1.2; font-variant-numeric: tabular-nums; }

/* ── 卡片 / 按钮 / 徽标 ───────────────────────────────────────── */
#deepsale-oss-root .card,
#deepsale-oss-root .ds-card {
  padding: 16px 18px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line-soft);
  border-radius: 14px;
  box-shadow: var(--ds-shadow-1);
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
#deepsale-oss-root .card-h {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  min-width: 0;
}
#deepsale-oss-root .card h2,
#deepsale-oss-root .ds-card .ds-title { font-size: 14px; font-weight: 650; margin: 0; }
#deepsale-oss-root .card h3 { font-size: 15px; font-weight: 650; margin-bottom: 4px; }
#deepsale-oss-root .btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 30px;
  padding: 0 12px;
  border: 1px solid var(--ds-line);
  border-radius: 8px;
  background: var(--ds-surface);
  color: var(--ds-text);
  font-size: 12.5px;
  font-weight: 500;
  white-space: nowrap;
  box-shadow: var(--ds-shadow-1);
  transition: background .14s ease, border-color .14s ease, color .14s ease;
  max-width: 100%;
}
#deepsale-oss-root .btn:hover:not(:disabled) { background: #f6f6f8; border-color: #cdced6; }
#deepsale-oss-root .btn:focus-visible { outline: 2px solid var(--ds-accent-line); outline-offset: 1px; }
#deepsale-oss-root .btn:disabled { opacity: .5; cursor: not-allowed; box-shadow: none; }
#deepsale-oss-root .btn.primary,
#deepsale-oss-root .btn[data-primary="true"] {
  background: var(--ds-accent);
  border-color: var(--ds-accent);
  color: #fff;
  font-weight: 600;
}
#deepsale-oss-root .btn.primary:hover:not(:disabled),
#deepsale-oss-root .btn[data-primary="true"]:hover:not(:disabled) { background: #2e9deb; border-color: #2e9deb; color: #fff; }
#deepsale-oss-root .btn.ghost { background: transparent; box-shadow: none; border-color: transparent; color: var(--ds-text-2); }
#deepsale-oss-root .btn.ghost:hover:not(:disabled) { background: #f1f1f3; color: var(--ds-text); }
#deepsale-oss-root .mini {
  height: 24px;
  padding: 0 9px;
  border-radius: 7px;
  border: 1px solid var(--ds-line);
  background: var(--ds-surface);
  color: var(--ds-text);
  font-size: 11.5px;
  white-space: nowrap;
}
#deepsale-oss-root .mini:hover:not(:disabled) { background: #f6f6f8; }
#deepsale-oss-root .mini:disabled { opacity: .5; }
#deepsale-oss-root .badge,
#deepsale-oss-root .ds-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border: 0;
  border-radius: 5px;
  background: #f3f3f5;
  color: #71717a;
  font-size: 11px;
  font-weight: 500;
  line-height: 1.45;
  white-space: nowrap;
  max-width: 100%;
}
#deepsale-oss-root .badge.ok,
#deepsale-oss-root .ds-chip-ok { background: #f0f6f2; color: #3f7a56; }
#deepsale-oss-root .badge.warn,
#deepsale-oss-root .ds-chip-warn { background: #f6f3ec; color: #8a6a32; }
#deepsale-oss-root .badge.err,
#deepsale-oss-root .ds-chip-bad { background: #f7f0f0; color: #8f4a4a; }
#deepsale-oss-root .badge.acc { background: #eff5fa; color: #3a6f96; }

/* ── 表单 ─────────────────────────────────────────────────────── */
#deepsale-oss-root input,
#deepsale-oss-root select,
#deepsale-oss-root textarea {
  font: inherit;
  color: var(--ds-text);
  background: var(--ds-surface);
  border: 1px solid var(--ds-line);
  border-radius: 8px;
  padding: 7px 10px;
  min-width: 0;
  max-width: 100%;
  box-sizing: border-box;
}
#deepsale-oss-root input,
#deepsale-oss-root select { height: 32px; padding-top: 0; padding-bottom: 0; }
#deepsale-oss-root textarea { width: 100%; min-height: 64px; resize: vertical; line-height: 1.6; }
#deepsale-oss-root input:focus,
#deepsale-oss-root select:focus,
#deepsale-oss-root textarea:focus {
  outline: none;
  border-color: var(--ds-accent);
  box-shadow: 0 0 0 3px var(--ds-accent-soft);
}
#deepsale-oss-root input[type="checkbox"] {
  width: auto;
  height: auto;
  padding: 0;
  box-shadow: none;
  flex: 0 0 auto;
  margin-top: 2px;
}
#deepsale-oss-root input::placeholder,
#deepsale-oss-root textarea::placeholder { color: #9a9da6; }
#deepsale-oss-root .ds-row > input,
#deepsale-oss-root .ds-row > select { flex: 1 1 140px; }
#deepsale-oss-root .ds-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1 1 180px; }
#deepsale-oss-root .ds-label { font-size: 12px; font-weight: 500; color: var(--ds-text-2); }
#deepsale-oss-root .ds-check { display: flex; gap: 7px; align-items: flex-start; min-width: 0; font-size: 12.5px; color: var(--ds-text-2); }
#deepsale-oss-root .ds-input { width: 100%; }
#deepsale-oss-root .ds-rowbtns { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; min-width: 0; }

/* ── 提示条 ───────────────────────────────────────────────────── */
#deepsale-oss-root .ds-error {
  border: 1px solid var(--ds-err-line);
  border-radius: 10px;
  padding: 9px 12px;
  color: var(--ds-err-text);
  background: var(--ds-err-soft);
  white-space: pre-wrap;
  font-size: 12.5px;
  line-height: 1.55;
}
#deepsale-oss-root .ds-notice {
  border: 1px solid var(--ds-accent-line);
  border-radius: 10px;
  padding: 9px 12px;
  background: var(--ds-accent-soft);
  color: #245c87;
  white-space: pre-wrap;
  font-size: 12.5px;
  line-height: 1.55;
}
#deepsale-oss-root .ds-review-filter {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  white-space: normal;
}
#deepsale-oss-root .ds-banner {
  border: 1px solid var(--ds-warn-line);
  border-radius: 10px;
  padding: 9px 12px;
  background: var(--ds-warn-soft);
  color: var(--ds-warn-text);
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 12.5px;
}
#deepsale-oss-root .ds-confirm {
  border: 1px dashed var(--ds-accent);
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: #f7fbff;
}
#deepsale-oss-root .ds-evidence {
  background: var(--ds-surface-2);
  border-radius: 8px;
  padding: 8px 10px;
  white-space: pre-wrap;
  line-height: 1.55;
  font-size: 12px;
  color: var(--ds-text-2);
  overflow-wrap: anywhere;
}
#deepsale-oss-root .ds-sim-notice {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 9px 12px;
  border: 1px solid var(--ds-accent-line);
  border-radius: 10px;
  background: var(--ds-accent-soft);
  color: #245c87;
  font-size: 12.5px;
}
#deepsale-oss-root .ds-fold {
  border: 1px solid var(--ds-line-soft);
  border-radius: 10px;
  background: var(--ds-surface-2);
  padding: 8px 10px;
}
#deepsale-oss-root details.ds-more,
#deepsale-oss-root details.ds-advanced,
#deepsale-oss-root details.ds-run-debug,
#deepsale-oss-root details.ds-settings-fold { margin-top: 8px; }
#deepsale-oss-root details > summary {
  cursor: pointer;
  font-size: 12px;
  color: var(--ds-text-3);
  user-select: none;
  outline: none;
}
#deepsale-oss-root details > summary:hover { color: var(--ds-text-2); }
#deepsale-oss-root details[open] > summary { margin-bottom: 8px; color: var(--ds-text-2); }
#deepsale-oss-root details.ds-advanced,
#deepsale-oss-root details.ds-run-debug,
#deepsale-oss-root details.ds-settings-fold {
  border: 1px solid var(--ds-line-soft);
  border-radius: 10px;
  padding: 8px 10px;
  background: var(--ds-surface-2);
}
#deepsale-oss-root details.ds-more > summary { padding: 2px 0; }

/* ── 页内标签 / 筛选 ─────────────────────────────────────────── */
#deepsale-oss-root .ftabs,
#deepsale-oss-root .ds-ftabs {
  display: flex;
  gap: 0;
  padding: 2px;
  margin-bottom: 14px;
  background: #e8e8ec;
  border-radius: 9px;
  width: fit-content;
  max-width: 100%;
  flex-wrap: wrap;
}
#deepsale-oss-root .ftabs button,
#deepsale-oss-root .ds-ftabs button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 11px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--ds-text-2);
  font-size: 12.5px;
  font-weight: 500;
}
#deepsale-oss-root .ftabs button:hover,
#deepsale-oss-root .ds-ftabs button:hover { color: var(--ds-text); }
#deepsale-oss-root .ftabs button.on,
#deepsale-oss-root .ds-ftabs button.on { background: var(--ds-surface); color: var(--ds-text); font-weight: 600; box-shadow: var(--ds-shadow-1); }
#deepsale-oss-root .ftabs .n,
#deepsale-oss-root .ds-ftabs .n { font-size: 11.5px; color: var(--ds-text-3); font-variant-numeric: tabular-nums; }
#deepsale-oss-root .filters,
#deepsale-oss-root .ds-filters { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; min-width: 0; }
#deepsale-oss-root .filters .flabel,
#deepsale-oss-root .ds-filters .ds-filter-label { font-size: 11.5px; color: var(--ds-text-3); }

/* ── 线索处理流水线 / 列表行 ─────────────────────────────────── */
#deepsale-oss-root .pipeline,
#deepsale-oss-root .ds-pipeline {
  display: flex;
  align-items: stretch;
  gap: 6px;
  flex-wrap: wrap;
  margin: 0 0 14px;
}
#deepsale-oss-root .pstep,
#deepsale-oss-root .ds-pstep {
  flex: 1 1 96px;
  min-width: 84px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 9px 11px;
  border: 1px solid var(--ds-line);
  border-radius: 10px;
  background: var(--ds-surface);
  color: var(--ds-text);
  text-align: left;
  font: inherit;
}
#deepsale-oss-root button.pstep:hover,
#deepsale-oss-root button.ds-pstep:hover { border-color: var(--ds-accent-line); background: #f7fbff; }
#deepsale-oss-root .pstep.on,
#deepsale-oss-root .ds-pstep.on { border-color: var(--ds-accent); box-shadow: inset 0 0 0 1px var(--ds-accent); }
#deepsale-oss-root .pstep .pn,
#deepsale-oss-root .ds-pstep .pn { font-size: 21px; font-weight: 650; line-height: 1.15; font-variant-numeric: tabular-nums; }
#deepsale-oss-root .pstep .pl,
#deepsale-oss-root .ds-pstep .pl { font-size: 12px; color: var(--ds-text-2); }
#deepsale-oss-root .parrow { align-self: center; color: #b9bbc6; font-size: 16px; }
#deepsale-oss-root .list,
#deepsale-oss-root .ds-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  padding: 0 18px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line);
  border-radius: 14px;
  list-style: none;
  margin: 0;
}
#deepsale-oss-root .row.flow,
#deepsale-oss-root .ds-flow-row {
  display: grid;
  grid-template-columns: 104px 84px minmax(0, 1fr) auto 24px;
  align-items: center;
  gap: 14px;
  min-height: 56px;
  padding: 8px 4px;
  background: transparent;
  border: 0;
  border-top: 1px solid var(--ds-line-soft);
  border-radius: 0;
  box-shadow: none;
  color: var(--ds-text);
  text-align: left;
  width: 100%;
  font: inherit;
  cursor: pointer;
}
#deepsale-oss-root .row.flow:first-child,
#deepsale-oss-root .ds-flow-row:first-child { border-top: 0; }
#deepsale-oss-root .row.flow:hover,
#deepsale-oss-root .ds-flow-row:hover { background: #fafafb; }
#deepsale-oss-root .ds-flow-code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: var(--ds-text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-cell { display: flex; align-items: center; gap: 7px; min-width: 0; }
#deepsale-oss-root .ds-packdot { width: 7px; height: 7px; border-radius: 50%; background: #8b8d98; flex: 0 0 auto; }
#deepsale-oss-root .ds-packdot[data-pack="design"] { background: #0090ff; }
#deepsale-oss-root .ds-packdot[data-pack="travel"] { background: #30a46c; }
#deepsale-oss-root .ds-packdot[data-pack="aivideo"] { background: #e2a336; }
#deepsale-oss-root .ds-flow-pack { font-size: 12.5px; color: var(--ds-text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-copy { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
#deepsale-oss-root .ds-flow-copy b { font-size: 13px; font-weight: 560; color: var(--ds-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-copy span { font-size: 11.5px; color: var(--ds-text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-next { font-size: 12px; color: var(--ds-text-3); white-space: nowrap; }
#deepsale-oss-root .ds-chev { color: var(--ds-text-3); text-align: right; font-size: 15px; line-height: 1; }

/* 审核卡 / 抽屉 */
#deepsale-oss-root .ds-lead {
  border: 1px solid var(--ds-line-soft);
  border-radius: 14px;
  padding: 14px 16px;
  background: var(--ds-surface);
  box-shadow: var(--ds-shadow-1);
  display: flex;
  flex-direction: column;
  gap: 9px;
  min-width: 0;
  list-style: none;
}
#deepsale-oss-root .ds-lead-head { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; min-width: 0; }
#deepsale-oss-root .ds-lead-code { font-size: 12.5px; font-weight: 650; color: var(--ds-text-2); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
#deepsale-oss-root .ds-lead-info { display: flex; flex-direction: column; gap: 7px; min-width: 0; }
#deepsale-oss-root .ds-lead-links { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; min-width: 0; }
#deepsale-oss-root .ds-lead-links a,
#deepsale-oss-root .ds-lead-links .ds-link-disabled { white-space: nowrap; }
#deepsale-oss-root .ds-comment-locator { font-size: 11.5px; line-height: 1.5; color: var(--ds-text-3); overflow-wrap: anywhere; }
#deepsale-oss-root .ds-lead-text { font-size: 13.5px; line-height: 1.65; white-space: pre-wrap; overflow-wrap: anywhere; color: var(--ds-text); }
#deepsale-oss-root .ds-lead-meta { display: flex; gap: 10px; flex-wrap: wrap; font-size: 11.5px; color: var(--ds-text-3); }
#deepsale-oss-root .ds-table-summary .badge { margin-right: 4px; }
#deepsale-oss-root .ds-lead-reason {
  padding: 7px 10px;
  border-radius: 8px;
  background: var(--ds-err-soft);
  color: var(--ds-err-text);
  font-size: 12px;
  line-height: 1.55;
}
#deepsale-oss-root .ds-reason-note { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 11.5px; color: var(--ds-text-3); }
#deepsale-oss-root .ds-review-actions {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px solid var(--ds-line-soft);
}
#deepsale-oss-root .ds-review-actions textarea { min-height: 48px; }
#deepsale-oss-root .ds-review-actions .ds-rowbtns { margin-top: 2px; }
#deepsale-oss-root .ds-feedback-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }

#deepsale-oss-root .ds-drawer-layer { position: absolute; inset: 0; z-index: 39; pointer-events: none; }
#deepsale-oss-root .ds-drawer-mask {
  position: absolute;
  inset: 0;
  background: rgba(17, 24, 39, .16);
  pointer-events: auto;
  animation: ds-fade .18s ease;
}
#deepsale-oss-root .ds-drawer {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: min(520px, 92%);
  display: flex;
  flex-direction: column;
  background: var(--ds-surface);
  border-left: 1px solid var(--ds-line);
  box-shadow: -12px 0 32px rgba(17, 24, 39, .14);
  pointer-events: auto;
  animation: ds-slide .18s ease;
  z-index: 40;
}
@keyframes ds-fade { from { opacity: 0; } to { opacity: 1; } }
@keyframes ds-slide { from { transform: translateX(16px); opacity: .6; } to { transform: none; opacity: 1; } }
#deepsale-oss-root .ds-dhead {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--ds-line);
}
#deepsale-oss-root .ds-dh1 { min-width: 0; flex: 1 1 auto; }
#deepsale-oss-root .ds-dh1 b {
  display: block;
  font-size: 15px;
  font-weight: 650;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
#deepsale-oss-root .ds-dh2 { margin-top: 4px; display: flex; align-items: center; gap: 6px; flex-wrap: wrap; font-size: 12px; color: var(--ds-text-3); }
#deepsale-oss-root .ds-close {
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  padding: 0;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--ds-text-3);
  font-size: 18px;
  line-height: 1;
}
#deepsale-oss-root .ds-close:hover { background: #f1f1f3; color: var(--ds-text); }
#deepsale-oss-root .ds-dbody { flex: 1 1 auto; overflow-y: auto; padding: 14px 18px 22px; min-height: 0; }
#deepsale-oss-root .ds-drawer .ds-lead { border: 0; box-shadow: none; padding: 0; border-radius: 0; }
#deepsale-oss-root .ds-drawer .ds-lead-head { display: none; }
#deepsale-oss-root .ds-drawer .ds-more { margin-top: 4px; }

/* 线索库表格 */
#deepsale-oss-root table.libtable,
#deepsale-oss-root table.ds-table {
  width: 100%;
  border-collapse: separate;
  border-spacing: 0;
  background: var(--ds-surface);
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid var(--ds-line-soft);
  box-shadow: none;
}
#deepsale-oss-root table th {
  text-align: left;
  padding: 9px 12px;
  background: var(--ds-surface-2);
  border-bottom: 1px solid var(--ds-line);
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: .02em;
  color: var(--ds-text-3);
  white-space: nowrap;
}
#deepsale-oss-root table td {
  padding: 10px 12px;
  border-bottom: 1px solid var(--ds-line-soft);
  font-size: 12.5px;
  vertical-align: middle;
}
#deepsale-oss-root table tbody tr:last-child td { border-bottom: 0; }
#deepsale-oss-root table tbody tr:hover td { background: #fafafb; }
#deepsale-oss-root table.ds-table .ds-table-summary { max-width: 420px; }
#deepsale-oss-root table.ds-table .ds-table-title {
  display: block;
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 560;
  color: var(--ds-text);
  background: transparent;
  border: 0;
  padding: 0;
  text-align: left;
  font-size: 12.5px;
}
#deepsale-oss-root .ds-table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; }
#deepsale-oss-root .ds-table-meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 11.5px; color: var(--ds-text-3); }
#deepsale-oss-root .ds-lib-toolbar { gap: 12px; }
#deepsale-oss-root .ds-lib-search { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
#deepsale-oss-root .ds-lib-search input { flex: 1 1 240px; max-width: 100%; }
#deepsale-oss-root .ds-lib-search select { flex: 0 1 150px; }
#deepsale-oss-root .ds-lib-controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }

/* 任务页 */
#deepsale-oss-root .split,
#deepsale-oss-root .ds-task-split {
  display: grid;
  grid-template-columns: 300px minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}
#deepsale-oss-root .jlist,
#deepsale-oss-root .ds-task-list { display: flex; flex-direction: column; gap: 8px; min-width: 0; }
#deepsale-oss-root .task-list-label {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  color: var(--ds-text-2);
  font-size: 12px;
  padding: 0 2px 2px;
}
#deepsale-oss-root .jcard,
#deepsale-oss-root .ds-task-card {
  padding: 12px 14px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line-soft);
  border-radius: 14px;
  box-shadow: var(--ds-shadow-1);
  cursor: pointer;
  transition: border-color .14s ease, box-shadow .14s ease;
  min-width: 0;
}
#deepsale-oss-root .jcard:hover,
#deepsale-oss-root .ds-task-card:hover { border-color: var(--ds-accent-line); box-shadow: var(--ds-shadow-2); }
#deepsale-oss-root .jcard.on,
#deepsale-oss-root .ds-task-card.on { border-color: var(--ds-accent); box-shadow: 0 0 0 1px var(--ds-accent) inset; }
#deepsale-oss-root .jc-h { display: flex; align-items: center; gap: 6px; font-size: 11.5px; color: var(--ds-text-3); }
#deepsale-oss-root .jc-dot { width: 6px; height: 6px; border-radius: 50%; background: #c9c9cf; flex: 0 0 auto; }
#deepsale-oss-root .jc-dot.on { background: #18a058; }
#deepsale-oss-root .jc-time { white-space: nowrap; }
#deepsale-oss-root .jc-state { margin-left: auto; white-space: nowrap; }
#deepsale-oss-root .jg { margin: 4px 0 8px; font-size: 13px; font-weight: 550; color: var(--ds-text); line-height: 1.5; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
#deepsale-oss-root .jm { display: flex; align-items: center; gap: 8px; font-size: 11.5px; color: var(--ds-text-3); flex-wrap: wrap; }
#deepsale-oss-root .ds-task-detail { gap: 12px; }
#deepsale-oss-root .jd-h { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; min-width: 0; }
#deepsale-oss-root .jd-h > div:first-child { flex: 1 1 260px; min-width: 0; }
#deepsale-oss-root .jd-h h3 { margin: 0 0 4px; font-size: 15px; font-weight: 650; line-height: 1.45; overflow-wrap: anywhere; }
#deepsale-oss-root .jd-h .meta { font-size: 12px; color: var(--ds-text-3); display: flex; gap: 8px; flex-wrap: wrap; }
#deepsale-oss-root .jd-acts { flex: 0 0 auto; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
#deepsale-oss-root .ds-task-status {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--ds-line-soft);
  font-size: 12.5px;
  color: var(--ds-text-2);
}
#deepsale-oss-root .ds-task-status b { color: var(--ds-text); font-weight: 600; }
#deepsale-oss-root .ds-batch-metrics {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(104px, 1fr));
  gap: 8px;
  margin: 0;
}
#deepsale-oss-root .ds-batch-metrics > div { padding: 8px 10px; background: var(--ds-surface-2); border-radius: 8px; min-width: 0; }
#deepsale-oss-root .ds-batch-metrics dt { color: var(--ds-text-2); font-size: 11.5px; margin: 0; }
#deepsale-oss-root .ds-batch-metrics dd { margin: 3px 0 0; font-size: 20px; font-weight: 650; font-variant-numeric: tabular-nums; line-height: 1.2; }
#deepsale-oss-root .ds-composer { gap: 10px; }
#deepsale-oss-root .ds-composer .ds-goal { min-height: 88px; font-size: 13.5px; }
#deepsale-oss-root .ds-composer-row { align-items: flex-start; gap: 10px; }
#deepsale-oss-root .ds-composer-actions { margin-top: 4px; }
#deepsale-oss-root .ds-run-debug { font-size: 11.5px; }
#deepsale-oss-root .ds-run-debug-body { display: flex; flex-direction: column; gap: 5px; color: var(--ds-text-3); overflow-wrap: anywhere; }
#deepsale-oss-root .ds-batch-history { margin-top: 4px; }

/* 看板 */
#deepsale-oss-root .kpis,
#deepsale-oss-root .ds-kpis {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 12px;
  margin-bottom: 16px;
}
#deepsale-oss-root .kpi,
#deepsale-oss-root .ds-kpi {
  padding: 14px 16px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line-soft);
  border-radius: 14px;
  box-shadow: var(--ds-shadow-1);
  min-width: 0;
}
#deepsale-oss-root .kpi .v,
#deepsale-oss-root .ds-kpi .v { font-size: 24px; font-weight: 650; letter-spacing: -.02em; font-variant-numeric: tabular-nums; line-height: 1.2; }
#deepsale-oss-root .kpi .l,
#deepsale-oss-root .ds-kpi .l { margin-top: 2px; font-size: 12px; font-weight: 500; color: var(--ds-text-2); }
#deepsale-oss-root .kpi .d { margin-top: 4px; font-size: 11px; color: var(--ds-text-3); }
#deepsale-oss-root .boardcard {
  padding: 16px 18px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line-soft);
  border-radius: 14px;
  box-shadow: var(--ds-shadow-1);
  min-width: 0;
}
#deepsale-oss-root .boardcard h3 { font-size: 13.5px; font-weight: 650; margin-bottom: 12px; }
#deepsale-oss-root .an-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
#deepsale-oss-root .brow { display: grid; grid-template-columns: 96px 1fr 52px; align-items: center; gap: 10px; padding: 6px 0; font-size: 12.5px; color: var(--ds-text-2); }
#deepsale-oss-root .brow .bname { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
#deepsale-oss-root .brow .bnum { text-align: right; font-variant-numeric: tabular-nums; color: var(--ds-text-3); }
#deepsale-oss-root .bw { height: 7px; border-radius: 99px; background: #f1f1f4; overflow: hidden; display: block; }
#deepsale-oss-root .bw > i { display: block; height: 100%; border-radius: 99px; background: var(--ds-accent); }
#deepsale-oss-root .bw > i.c-g { background: #8fc3a2; }
#deepsale-oss-root .bw > i.c-e { background: #e0a8a4; }
#deepsale-oss-root .bw > i.c-n { background: #d6d6db; }
#deepsale-oss-root .bw > i.c-a { background: #e8c98a; }
#deepsale-oss-root .ds-board-note { font-size: 12px; color: var(--ds-text-3); line-height: 1.6; margin-top: 8px; }

/* 设置 */
#deepsale-oss-root .settings,
#deepsale-oss-root .ds-settings { display: flex; flex-direction: column; gap: 14px; }
#deepsale-oss-root .sgroup {
  padding: 18px;
  background: var(--ds-surface);
  border: 1px solid var(--ds-line-soft);
  border-radius: 14px;
  box-shadow: var(--ds-shadow-1);
  min-width: 0;
}
#deepsale-oss-root .sgroup h3 {
  font-size: 12px;
  font-weight: 600;
  letter-spacing: .03em;
  color: var(--ds-text-3);
  margin-bottom: 12px;
}
#deepsale-oss-root .srow {
  display: grid;
  grid-template-columns: 150px minmax(0, 1fr);
  gap: 12px;
  align-items: start;
  padding: 10px 0;
  border-top: 1px solid var(--ds-line-soft);
}
#deepsale-oss-root .sgroup > .srow:first-of-type { border-top: 0; padding-top: 0; }
#deepsale-oss-root .sgroup > .srow:last-child { padding-bottom: 0; }
#deepsale-oss-root .srow .lbl { font-size: 12.5px; color: var(--ds-text-2); }
#deepsale-oss-root .srow .ds-setting-value { min-width: 0; display: flex; flex-direction: column; gap: 4px; }
#deepsale-oss-root .ds-settings .ds-card,
#deepsale-oss-root .ds-settings .ds-card[data-testid="preferences-panel"],
#deepsale-oss-root .ds-settings .ds-card[data-testid="query-plan-panel"] { display: flex; }
#deepsale-oss-root .sgroup .ds-card { border: 0; box-shadow: none; padding: 0; background: transparent; border-radius: 0; }
#deepsale-oss-root .ds-readiness-list { display: flex; flex-direction: column; gap: 10px; }
#deepsale-oss-root .ds-source-item {
  border: 1px solid var(--ds-line-soft);
  border-radius: 10px;
  padding: 10px 12px;
  background: var(--ds-surface-2);
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
#deepsale-oss-root .ds-exports { display: flex; flex-direction: column; gap: 8px; }
#deepsale-oss-root .ds-export-row {
  border: 1px solid var(--ds-line-soft);
  border-radius: 10px;
  padding: 9px 11px;
  background: var(--ds-surface-2);
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
#deepsale-oss-root .ds-debug-block {
  font-size: 11.5px;
  color: var(--ds-text-3);
  overflow-wrap: anywhere;
  display: flex;
  flex-direction: column;
  gap: 5px;
}
#deepsale-oss-root .ds-prefills { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; }

/* 空态 */
#deepsale-oss-root .empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 5px;
  padding: 36px 24px;
  text-align: center;
  color: var(--ds-text-3);
  background: var(--ds-surface);
  border: 1px dashed var(--ds-line);
  border-radius: 14px;
  font-size: 12.5px;
}
#deepsale-oss-root .empty b { font-size: 13.5px; font-weight: 600; color: var(--ds-text-2); }

/* 旧组件兼容 */
#deepsale-oss-root .ds-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
#deepsale-oss-root .ds-pref-grid { display: flex; flex-direction: column; gap: 10px; }
#deepsale-oss-root .ds-prefs-list { display: flex; flex-direction: column; gap: 6px; }
#deepsale-oss-root .ds-check label,
#deepsale-oss-root label.ds-check { cursor: pointer; }
#deepsale-oss-root .ds-prefs-list .ds-check { display: flex; gap: 8px; padding: 8px 10px; background: var(--ds-surface-2); border-radius: 8px; }
#deepsale-oss-root .ds-prefs-list .ds-check > span { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
#deepsale-oss-root .ds-confirm .ds-evidence { margin: 0; }

/* 响应式：兼容近几版 Chromium 的容器查询，同时保留视口断点兜底 */
@container dsroot (max-width: 1040px) {
  #deepsale-oss-root .ds-app { grid-template-columns: 176px minmax(0, 1fr); }
  #deepsale-oss-root .ds-main { padding: 22px 22px 40px; }
  #deepsale-oss-root .kpis,
  #deepsale-oss-root .ds-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  #deepsale-oss-root .split,
  #deepsale-oss-root .ds-task-split { grid-template-columns: 240px minmax(0, 1fr); }
}
@container dsroot (max-width: 900px) {
  #deepsale-oss-root .ds-leads-table th:nth-child(2),
  #deepsale-oss-root .ds-leads-table td:nth-child(2),
  #deepsale-oss-root .ds-leads-table th:nth-child(5),
  #deepsale-oss-root .ds-leads-table td:nth-child(5) { display: none; }
  #deepsale-oss-root .ds-leads-table th,
  #deepsale-oss-root .ds-leads-table td { padding-left: 8px; padding-right: 8px; }
  #deepsale-oss-root .ds-leads-table .ds-table-summary,
  #deepsale-oss-root .ds-leads-table .ds-table-title { max-width: none; }
}
@container dsroot (max-width: 760px) {
  #deepsale-oss-root .ds-app { grid-template-columns: 64px minmax(0, 1fr); }
  #deepsale-oss-root .ds-nav { padding: 10px 8px; }
  #deepsale-oss-root .ds-brand { justify-content: center; padding: 0 0 8px; gap: 0; }
  #deepsale-oss-root .ds-brand-name,
  #deepsale-oss-root .ds-nav-item .ds-nav-label,
  #deepsale-oss-root .ds-nav-foot .ds-nav-scope { display: none; }
  #deepsale-oss-root .ds-nav-item { justify-content: center; padding: 0; }
  #deepsale-oss-root .ds-nav-item > span { justify-content: center; }
  #deepsale-oss-root .ds-nav-item .badge { display: none; }
  #deepsale-oss-root .ds-nav-refresh { margin-left: 0; position: absolute; top: 14px; right: 10px; width: 20px; height: 20px; }
  #deepsale-oss-root .ds-nav-foot { align-items: center; padding: 8px 0 0; }
  #deepsale-oss-root .ds-eng > span:last-child { display: none; }
  #deepsale-oss-root .ds-main { padding: 16px 14px 32px; }
  #deepsale-oss-root .split,
  #deepsale-oss-root .ds-task-split { grid-template-columns: minmax(0, 1fr); }
  #deepsale-oss-root .jlist,
  #deepsale-oss-root .ds-task-list { position: static; max-height: none; overflow: visible; }
  #deepsale-oss-root .kpis,
  #deepsale-oss-root .ds-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  #deepsale-oss-root .an-grid { grid-template-columns: minmax(0, 1fr); }
  #deepsale-oss-root .srow { grid-template-columns: minmax(0, 1fr); gap: 4px; }
  #deepsale-oss-root .ds-flow-row { grid-template-columns: 88px 72px minmax(0, 1fr) auto; }
  #deepsale-oss-root .ds-flow-row .ds-flow-next { display: none; }
  #deepsale-oss-root .ds-drawer { width: 100%; }
  #deepsale-oss-root .ds-vhead { align-items: flex-start; flex-wrap: wrap; }
  #deepsale-oss-root .ds-vhead h1 { font-size: 19px; }
}
@container dsroot (max-width: 520px) {
  #deepsale-oss-root .ds-app { grid-template-columns: 52px minmax(0, 1fr); }
  #deepsale-oss-root .kpis,
  #deepsale-oss-root .ds-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  #deepsale-oss-root .ds-drawer { width: 100%; }
  #deepsale-oss-root .ds-flow-row {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 10px;
    padding: 9px 4px;
  }
  #deepsale-oss-root .ds-flow-copy { flex: 1 1 100%; order: 3; }
  #deepsale-oss-root .ds-drawer .ds-lead-text { font-size: 13px; }
  #deepsale-oss-root .ds-prefills { grid-template-columns: minmax(0, 1fr); }
}
@media (max-width: 1080px) {
  #deepsale-oss-root .kpis,
  #deepsale-oss-root .ds-kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  #deepsale-oss-root .split,
  #deepsale-oss-root .ds-task-split { grid-template-columns: 240px minmax(0, 1fr); }
}
@media (max-width: 820px) {
  #deepsale-oss-root .ds-app { grid-template-columns: 64px minmax(0, 1fr); }
  #deepsale-oss-root .ds-brand { justify-content: center; padding: 0 0 8px; gap: 0; }
  #deepsale-oss-root .ds-brand-name,
  #deepsale-oss-root .ds-nav-item .ds-nav-label,
  #deepsale-oss-root .ds-nav-foot .ds-nav-scope { display: none; }
  #deepsale-oss-root .ds-nav-item { justify-content: center; padding: 0; }
  #deepsale-oss-root .ds-nav-item > span { justify-content: center; }
  #deepsale-oss-root .ds-nav-item .badge { display: none; }
  #deepsale-oss-root .ds-main { padding: 18px 16px 36px; }
  #deepsale-oss-root .split,
  #deepsale-oss-root .ds-task-split { grid-template-columns: minmax(0, 1fr); }
  #deepsale-oss-root .an-grid { grid-template-columns: minmax(0, 1fr); }
  #deepsale-oss-root .srow { grid-template-columns: minmax(0, 1fr); gap: 4px; }
  #deepsale-oss-root .ds-drawer { width: 100%; }
}
@media (max-width: 560px) {
  #deepsale-oss-root { padding: 6px; gap: 8px; }
  #deepsale-oss-root .ds-app { grid-template-columns: 52px minmax(0, 1fr); gap: 6px; }
  #deepsale-oss-root .ds-main { padding: 14px 12px 30px; border-radius: 10px; }
  #deepsale-oss-root .kpis,
  #deepsale-oss-root .ds-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  #deepsale-oss-root .grid { gap: 8px; }
  #deepsale-oss-root .ds-grid { grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); }
  #deepsale-oss-root .ds-flow-row { display: flex; flex-wrap: wrap; gap: 4px 10px; padding: 9px 4px; }
  #deepsale-oss-root .ds-flow-copy { flex: 1 1 100%; order: 3; }
  #deepsale-oss-root .list,
  #deepsale-oss-root .ds-list { padding: 0 10px; }
  #deepsale-oss-root .ds-prefills { grid-template-columns: minmax(0, 1fr); }
}

`
function requestError(code, detail, status) {
  const error = new Error(String(code || 'request_failed'))
  error.code = String(code || '')
  error.status = status
  if (detail === undefined || detail === null) {
    error.detail = ''
  } else if (typeof detail === 'string') {
    error.detail = detail
  } else {
    try {
      error.detail = JSON.stringify(detail)
    } catch (failure) {
      error.detail = ''
    }
  }
  return error
}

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
      throw requestError('invalid_response', 'non_json_http_' + response.status, response.status)
    }
    if (!response.ok || document.ok === false) {
      throw requestError(document.error || 'http_' + response.status, document.detail, response.status)
    }
    return document
  })
}

const ERROR_LABELS = {
  unauthorized: '当前会话未通过引擎鉴权，请刷新或在设置中检查连接',
  unauthorized_actor: '仅人工显式操作可执行该动作',
  confirmation_required: '需要人工二次确认后才能继续',
  confirm_required: '需要人工二次确认后才能继续',
  invalid_confirm: '二次确认信息无效，请重新确认后再操作',
  risk_state_abnormal: '风险状态异常，已按不放行处理；不会自动清理或重置',
  risk_blocked: '触发风控保护，当前操作已阻断；请确认风控状态后由人工处理',
  risk_record_failed: '风险保护记录写入失败，操作已中止',
  judge_not_configured: '真实判官模型尚未配置完成；请先在设置完成模型配置',
  llm_not_configured: '模型尚未配置完成；请先在设置完成模型配置',
  run_in_progress: '已有跑批正在进行，请等待结束或先停止当前跑批',
  run_start_failed: '跑批启动失败，请稍后重试',
  run_not_found: '未找到对应跑批记录，请刷新任务列表',
  invalid_options: '启动选项已失效或发生变化，请刷新后重新确认',
  small_trial_quote_stale: '小批试跑报价已变化；请刷新页面确认最新单价与本批费用上限后重试',
  small_trial_quote_invalid: '小批试跑报价无效；请刷新页面确认最新单价与本批费用上限后重试',
  small_trial_quote_required: '小批试跑需要先确认报价；请刷新页面确认最新单价与本批费用上限后重试',
  source_not_available: '当前来源未就绪，无法启动；请在设置查看来源状态',
  source_not_configurable: '该来源不支持此配置',
  scope_not_available: '当前工作区暂不支持该操作',
  egress_state_abnormal: '付费源状态异常，已保持关闭',
  budget_state_abnormal: '付费源预算状态异常，已保持关闭',
  trial_state_abnormal: '试跑状态异常，已保持关闭',
  budget_required: '请先填写有效的预算上限',
  budget_conflict: '预算已被其他操作更新，请刷新后重试',
  budget_precision_invalid: '预算精度不符合要求，请调整后重试',
  invalid_budget: '预算金额无效，请重新填写',
  invalid_budget_usd: '预算金额无效，请重新填写',
  trial_budget_exceeded: '试跑预算超出上限，已拒绝',
  enabled_must_be_boolean: '开关参数无效，请刷新后重试',
  review_conflict: '该线索已被其他人审处理或版本已变化，请刷新后重试',
  review_rejected: '该审核操作无法应用到当前线索，请刷新后重试',
  decision_invalid: '审核决定无效，请刷新后重试',
  content_revision_invalid: '线索版本无效，请刷新后重试',
  content_revision_stale: '线索内容已更新，请刷新后重审',
  judgment_protected: '该线索已有人工决定或交付记录，不能再被技术结果覆盖',
  human_approval_required: '需要先有人工审核通过记录才能继续',
  authorization_required: '需要先完成人工授权确认',
  authorization_invalid: '授权信息与当前线索不一致，请刷新后重新确认',
  delivery_refused: '发送前检查未通过，本次交付已拒绝',
  delivery_blocked: '当前交付被阻断，请刷新后查看状态',
  delivery_not_found: '未找到该交付记录，请刷新后重试',
  delivery_not_awaiting_authorize: '该交付当前状态不允许授权或执行，请刷新后重试',
  delivery_scope_invalid: '交付范围无效，已拒绝',
  delivery_withdrawn: '该交付已撤回，不能继续操作',
  already_delivered: '该线索已交付，不能重复执行',
  payload_hash_changed: '交付内容已变化，请重新确认授权',
  feedback_invalid: '回执信息无效，请刷新后重试',
  feedback_requires_simulated_delivery: '仅本地模拟交付可填写回执',
  invalid_delivery_id: '交付记录标识无效，请刷新后重试',
  invalid_execute: '执行参数无效，请刷新后重试',
  invalid_lead_id: '线索标识无效，请刷新后重试',
  invalid_scope: '操作范围无效，请刷新后重试',
  invalid_task_id: '任务标识无效，请刷新后重试',
  invalid_workspace_id: '工作区标识无效，请刷新后重试',
  task_unknown: '未找到对应任务，请刷新任务列表',
  task_not_found: '未找到对应任务，请刷新任务列表',
  task_invalid: '任务信息无效，请刷新后重试',
  task_mismatch: '任务与线索不匹配，请刷新后重试',
  task_pack_mismatch: '任务与行业包不匹配，请刷新后重试',
  task_context_mismatch: '任务上下文不一致，请刷新后重试',
  lead_missing: '未找到对应线索，请刷新后重试',
  lead_required: '请先选择线索',
  target_required: '请先选择交付目标',
  target_changed: '交付目标已变化，请重新确认',
  target_not_available: '所选交付目标当前不可用',
  pack_not_found: '未找到对应行业包，请刷新后重试',
  pack_required: '请先选择行业包',
  invalid_pack: '行业包信息无效，请刷新后重试',
  invalid_pack_filter: '行业包筛选无效，请刷新后重试',
  invalid_pack_name: '行业包名称无效',
  invalid_pack_version: '行业包版本无效',
  pack_install_failed: '行业包安装失败，请刷新后重试',
  pack_identity_mismatch: '行业包身份不一致，已拒绝',
  pack_declaration_invalid: '行业包声明无效，已拒绝',
  pack_must_be_an_object: '行业包内容格式无效',
  invalid_selected_suggestions: '已选偏好建议无效，请刷新后重试',
  selected_suggestions_required: '请先选择要应用的偏好建议',
  too_many_suggestions: '选择的偏好建议过多，请调整后重试',
  unknown_selected_suggestion: '偏好建议已失效，请刷新后重试',
  invalid_clear: '清空参数无效，请刷新后重试',
  invalid_client_preferences: '客户偏好信息无效，请刷新后重试',
  invalid_max_queries: '调词数量上限无效，请调整后重试',
  invalid_limit: '查询数量无效',
  format_invalid: '导出格式无效，请选择 CSV 或 HTML',
  invalid_format: '导出格式无效，请选择 CSV 或 HTML',
  basename_invalid: '导出文件名无效，请重新生成',
  path_escape: '导出路径超出允许范围，已拒绝',
  export_directory_unavailable: '导出目录不可用，请检查导出设置',
  field_not_allowed: '请求包含不支持的字段，请刷新后重试',
  object_keys_invalid: '请求参数格式无效，请刷新后重试',
  invalid_response: '本地服务返回格式异常，请稍后重试',
  engine_unreachable: '无法连接本地 DeepSale 引擎，请确认引擎运行正常后重试',
  identity_mismatch: '插件与本地引擎身份不一致，已拒绝连接',
  proof_invalid: '本地引擎身份校验失败，已拒绝连接',
  unknown_path: '本地服务接口不可用，请确认插件版本',
  route_not_allowed: '当前操作不被允许',
  method_not_allowed: '当前操作方式不被允许',
  bad_url: '请求地址无效',
  body_too_large: '请求内容过大，已拒绝',
  body_must_be_an_object: '请求内容格式无效',
  body_not_json: '请求内容格式无效',
  body_unreadable: '请求内容读取失败',
  unreadable: '返回内容读取失败',
}

function errorLabelForCode(code) {
  const raw = code === undefined || code === null ? '' : String(code).trim()
  if (!raw) return '操作未完成，请稍后重试'
  if (ERROR_LABELS[raw]) return ERROR_LABELS[raw]
  if (/^http_\d+$/.test(raw)) return '本地服务暂时不可用，请稍后重试'
  if (/_mismatch$/.test(raw)) return '当前工作区、客户端或任务上下文不一致，请刷新后重试'
  if (/_too_long$/.test(raw)) return '输入内容过长，请精简后重试'
  if (/^invalid_/.test(raw) || /_invalid$/.test(raw)) return '请求参数无效，请刷新后重试'
  if (/_required$/.test(raw)) return '缺少必要参数，请刷新后重试'
  return '操作未完成，请稍后重试；如持续失败，请查看设置页的就绪状态'
}

const DETAIL_ERROR_CODES = ['small_trial_quote_stale', 'small_trial_quote_invalid', 'small_trial_quote_required']

function errorLabelForDetail(detail) {
  const raw = typeof detail === 'string' ? detail.trim() : ''
  if (!raw) return ''
  for (const token of DETAIL_ERROR_CODES) {
    if (raw === token || raw.startsWith(token + ':') || raw.endsWith(':' + token)) {
      return ERROR_LABELS[token]
    }
  }
  return ''
}

function errorText(error) {
  const explicitDetail = error && typeof error === 'object' ? errorLabelForDetail(error.detail) : ''
  if (explicitDetail) return explicitDetail
  const explicitCode = error && typeof error.code === 'string' ? error.code.trim() : ''
  if (explicitCode) return errorLabelForCode(explicitCode)
  const text = String((error && error.message) || error || '').trim()
  if (!text) return '操作未完成，请稍后重试'
  if (ERROR_LABELS[text]) return ERROR_LABELS[text]
  if (/Failed to fetch|fetch failed|NetworkError|Load failed|network error/i.test(text)) {
    return ERROR_LABELS.engine_unreachable
  }
  if (text === '空内容') return '没有可复制的内容'
  if (text === 'copy failed') return '请手动选择文本复制'
  if (/返回体不是 JSON|not valid json|unexpected token|unexpected end/i.test(text)) {
    return ERROR_LABELS.invalid_response
  }
  if (/^[a-z][a-z0-9_]*$/i.test(text)) return errorLabelForCode(text)
  return '操作未完成，请稍后重试；如持续失败，请查看设置页的就绪状态'
}

const RUN_ERROR_LABELS = [
  [/daemon_not_running/i, '本机 BSK 守护进程未运行，真实抓取无法启动；请先启动本机 BSK 守护进程并确认浏览器已连接后重试'],
  [/browser_offline/i, '本机浏览器离线或未连接；请打开已登录小红书的浏览器后重试'],
  [/cli_argument_error/i, '本机 BSK 命令参数异常；请检查插件与 BSK 版本是否匹配'],
  [/circuit_open/i, '已触发风控熔断；需在设置中由人工解除后再重试'],
  [/budget_exhausted/i, '预算已耗尽，已安全停止，未超支'],
  [/human_required/i, '需要人工处理（例如完成登录或风控确认），已停止'],
  [/tikhub_.*auth_failed|tikhub_auth_failed/i, 'TikHub 鉴权失败；请检查 TikHub Token 与来源状态'],
  [/bsk_config_error/i, 'BSK 配置异常；请到设置检查来源配置'],
  [/source_not_available/i, '当前抓取源不可用，已停止'],
  [/environment_error:\s*bsk_cli_exit/i, '本机 BSK 命令执行失败（环境未就绪）；请检查设置中的就绪体检'],
]

function runErrorLabel(raw) {
  const text = raw === undefined || raw === null ? '' : String(raw).trim()
  if (!text) return ''
  for (const [pattern, label] of RUN_ERROR_LABELS) {
    if (pattern.test(text)) return label
  }
  return ''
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
    return Object.assign({}, current, {
      text: '跑批已结束（当前状态：' + runStatusLabel(run.status) + '）',
      runStatus: run.status,
    })
  }
  return Object.assign({}, current, {
    text: '已请求停止跑批（当前状态：' + runStatusLabel(run.status) + '）',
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

function safeLink(lead, options) {
  const sourceText = lead && (lead.source_url === undefined || lead.source_url === null) ? '' : String(lead.source_url)
  if (!sourceText) return null
  const sourceHref = safeSourceUrl(sourceText)
  const label = (options && options.label) || '打开原帖'
  const title = (options && options.title) || '在新标签页打开原帖'
  const className = (options && options.className) || 'ds-original-link'
  const disabledLabel = (options && options.disabledLabel) || '原帖链接不可用'
  if (sourceHref) {
    return h(
      'a',
      {
        className: className,
        href: sourceHref,
        target: '_blank',
        rel: 'noopener noreferrer',
        title: title,
      },
      label,
    )
  }
  return h('span', { className: 'ds-muted ds-link-disabled' }, disabledLabel)
}

function isCommentLead(lead) {
  return Boolean(
    lead &&
      lead.object_type !== undefined &&
      lead.object_type !== null &&
      String(lead.object_type) === 'comment',
  )
}

function commentLocatorOf(lead) {
  if (!lead) return null
  const raw = lead.comment_locator
  if (raw && typeof raw === 'object' && !Array.isArray(raw)) {
    const parent =
      raw.parent_stable_source_id !== undefined && raw.parent_stable_source_id !== null
        ? String(raw.parent_stable_source_id)
        : lead.parent_stable_source_id
          ? String(lead.parent_stable_source_id)
          : ''
    const commentId = raw.comment_id !== undefined && raw.comment_id !== null ? String(raw.comment_id) : ''
    const stable =
      raw.stable_source_id !== undefined && raw.stable_source_id !== null
        ? String(raw.stable_source_id)
        : lead.stable_source_id
          ? String(lead.stable_source_id)
          : ''
    if (!parent && !commentId && !stable) return null
    return { parent, comment_id: commentId, stable_source_id: stable }
  }
  if (!isCommentLead(lead)) return null
  const parent = lead.parent_stable_source_id ? String(lead.parent_stable_source_id) : ''
  const stable = lead.stable_source_id ? String(lead.stable_source_id) : ''
  let commentId = ''
  if (stable) {
    if (parent && stable.indexOf(parent + ':') === 0) commentId = stable.slice(parent.length + 1)
    else commentId = stable
  }
  if (!parent && !commentId && !stable) return null
  return { parent, comment_id: commentId, stable_source_id: stable }
}

function commentLocatorText(lead) {
  if (!isCommentLead(lead)) return ''
  const locator = commentLocatorOf(lead)
  if (!locator) return '评论线索（无独立评论链接，请在父帖评论区核对）'
  const parts = []
  if (locator.parent) parts.push('父帖 ' + locator.parent)
  if (locator.comment_id) parts.push('评论 ' + locator.comment_id)
  else if (locator.stable_source_id) parts.push('评论对象 ' + locator.stable_source_id)
  const ownLink = lead && lead.source_url ? String(lead.source_url) : ''
  const suffix = ownLink ? '' : '（无独立评论链接，请在父帖评论区按作者与原文核对）'
  return '评论定位：' + parts.join(' · ') + suffix
}

function leadTypeBadge(lead) {
  if (!isCommentLead(lead)) return null
  return h(
    'span',
    { className: 'badge', 'data-testid': 'lead-type-badge-' + String((lead && lead.lead_code) || '') },
    '评论',
  )
}

function leadLinkArea(lead, options) {
  if (!lead) return null
  const opts = options || {}
  const comment = isCommentLead(lead)
  const directUrl = lead.source_url ? String(lead.source_url) : ''
  const parentUrl = lead.parent_source_url ? String(lead.parent_source_url) : ''
  const directLabel = opts.directLabel || (comment ? '打开评论链接' : '打开原帖')
  const directTitle = opts.directTitle || (comment ? '在新标签页打开该评论的来源链接' : '在新标签页打开原帖')
  const parentLabel = opts.parentLabel || '打开父帖'
  const direct = directUrl ? safeLink(lead, { label: directLabel, title: directTitle }) : null
  const parent = parentUrl
    ? safeLink(
        { source_url: parentUrl },
        {
          label: parentLabel,
          title: '在新标签页打开评论所属父帖',
          className: 'ds-original-link ds-parent-link',
          disabledLabel: '父帖链接不可用',
        },
      )
    : null
  const locator = comment ? commentLocatorText(lead) : ''
  if (!direct && !parent && !locator) return null
  return h(
    'div',
    { className: 'ds-lead-links' },
    comment
      ? h(
          'span',
          { className: 'badge', 'data-testid': 'lead-type-inline-' + String(lead.lead_code || '') },
          '评论',
        )
      : null,
    direct,
    parent,
    locator
      ? h(
          'span',
          { className: 'ds-comment-locator', 'data-testid': 'comment-locator-' + String(lead.lead_code || '') },
          locator,
        )
      : null,
  )
}

const PLATFORM_LABELS = {
  xiaohongshu: '小红书',
  boss_zhipin: 'BOSS直聘',
}

const LEAD_STATE_LABELS = {
  pending_review: '待审核',
  needs_rejudge: '待重判',
  unresolved: '未判定/中止',
  rejected_auto: '自动拒绝',
  approved: '已通过',
  rejected_human: '人工拒绝',
}

function platformLabel(value) {
  const key = value === undefined || value === null ? '' : String(value)
  return PLATFORM_LABELS[key] || '其他来源'
}

function leadStateLabel(value) {
  const key = value === undefined || value === null ? '' : String(value)
  return LEAD_STATE_LABELS[key] || '状态未知'
}

const CLASSIFICATION_LABELS = {
  buyer_active: '买家主动需求',
  seller_ad: '商家/同行广告',
  past_recap: '过往复盘/已结束',
  guide_share: '攻略分享/非买家',
  peer_or_job_seeker: '同行/求职者',
  noise: '非买家需求（噪声）',
}

const WINDOW_LABELS = {
  open: '需求时间有效',
  closed: '需求时间未开放',
  expired: '需求已过期',
  unknown: '需求时间不明确',
}

const REJECT_CODE_LABELS = {
  expired: '已超出任务时间范围',
  event_date_expired: '活动时间已过期',
  author_comment_closed: '作者已在评论区说明结束',
  feedback_excluded: '命中客户反馈排除词',
  guide_in_title: '标题为攻略/复盘，无买家诉求',
  task_mismatch: '与任务需求不匹配',
  not_worth_following: '跟进价值不足',
  no_verified_demand_evidence: '缺少可核实的购买需求证据',
  no_demand: '未发现明确购买需求',
  human_reject: '人工拒绝',
  excluded: '命中行业包排除条件',
  stale_in_list: '列表信息已过期',
  closed_in_title: '标题显示已结束',
  price_in_title: '标题为价格/报价类内容',
  seller_voice_in_title: '标题为商家/同行口吻',
  middleman_in_title: '标题为中介/渠道口吻',
  fulltime_onsite_position: '全职坐班岗位，非外包需求',
  seller_self_promotion: '商家自我推广',
}

// Map backend reject codes to short human labels; raw codes and English
// backend reason templates never reach the default visible UI.
function rejectCodeLabel(code) {
  const raw = code === undefined || code === null ? '' : String(code).trim()
  if (!raw) return ''
  if (REJECT_CODE_LABELS[raw]) return REJECT_CODE_LABELS[raw]
  if (raw.indexOf('semantic_classification:') === 0) {
    const key = raw.slice('semantic_classification:'.length)
    return CLASSIFICATION_LABELS[key] || '非买家需求（其他）'
  }
  if (raw.indexOf('semantic_window:') === 0) {
    const key = raw.slice('semantic_window:'.length)
    return WINDOW_LABELS[key] || '需求时间不符'
  }
  if (raw.indexOf('excluded_side:') === 0) return '不属于目标需求方'
  return '其他原因'
}

function rejectReasonLabel(lead) {
  if (!lead || typeof lead !== 'object') return ''
  const decisionText =
    lead.decision && lead.decision.reason_text ? String(lead.decision.reason_text).trim() : ''
  if (decisionText) return decisionText
  const reject = lead.reject_reason
  if (!reject) return ''
  const code = typeof reject === 'string' ? reject : reject.code
  return rejectCodeLabel(code)
}

const TUNING_ACTION_LABELS = {
  append_buyer_cue: '追加买家线索词',
  append_demand_token: '追加需求形态词',
  prepend_city: '前置目标城市',
  append_budget: '追加预算词',
  no_change: '保持查询不变',
}

function tuningActionLabel(action) {
  const key = action === undefined || action === null ? '' : String(action)
  return TUNING_ACTION_LABELS[key] || '保持查询不变'
}

const APPLY_MODE_LABELS = {
  explicit_only: '仅人工确认生效',
}

function applyModeLabel(value) {
  const key = value === undefined || value === null ? '' : String(value)
  return APPLY_MODE_LABELS[key] || '仅人工确认生效'
}

function packLabelForLead(lead, packs) {
  if (!lead) return '行业包'
  let name = ''
  let version = ''
  let display = ''
  if (lead.pack && typeof lead.pack === 'object') {
    name = String(lead.pack.name || '')
    version = String(lead.pack.version || '')
    display = String(lead.pack.display_name || '')
  } else if (typeof lead.pack === 'string' && lead.pack) {
    const parts = lead.pack.split('@')
    name = parts[0] || ''
    version = parts[1] || ''
  }
  if (!name) name = String(lead.pack_name || '')
  if (!version) version = String(lead.pack_version || '')
  if (display) return display
  if (name && Array.isArray(packs)) {
    const exact = packs.find(
      (item) => String(item.name) === name && (!version || String(item.version) === version),
    )
    const byName = exact || packs.find((item) => String(item.name) === name)
    if (byName) return String(byName.display_name || byName.name)
  }
  return name || '行业包'
}

function ReviewActions(props) {
  const inputRef = React.useRef ? React.useRef(null) : { current: null }
  const busy = Boolean(props.busy)
  const reject = (code, text) => {
    if (!props.onReview || busy) return
    props.onReview(props.lead, 'reject', code, text)
  }
  return h(
    'div',
    { className: 'ds-review-actions' },
    h('label', { className: 'ds-label' }, '拒绝原因（选填）'),
    h('textarea', {
      ref: inputRef,
      defaultValue: '',
      'data-testid': 'review-reason-input',
      placeholder: '可写下拒绝原因（自然语言，选填），例如：原因说明；留空也可直接拒绝。',
      disabled: busy,
    }),
    h(
      'div',
      { className: 'ds-rowbtns' },
      h(
        'button',
        {
          type: 'button',
          className: 'btn primary',
          'data-primary': 'true',
          'data-testid': 'review-pass',
          disabled: busy,
          onClick: () => {
            if (!props.onReview || busy) return
            props.onReview(props.lead, 'pass')
          },
        },
        '通过',
      ),
      h(
        'button',
        {
          type: 'button',
          className: 'btn',
          'data-testid': 'review-reject',
          disabled: busy,
          onClick: () => {
            if (!props.onReview || busy) return
            const node = inputRef.current
            const text = node && typeof node.value === 'string' ? node.value.trim() : ''
            reject('human_reject', text)
          },
        },
        '拒绝',
      ),
    ),
    h('div', { className: 'ds-note' }, '通过仅记录审核结论并进入待推送，不会自动外发；拒绝原因可留空。'),
  )
}

function leadInfo(lead, packs) {
  const extended = lead.extended && typeof lead.extended === 'object' ? lead.extended : null
  const claims = (lead.claims && lead.claims.claims) || []
  const unknowns = (lead.claims && lead.claims.unknowns) || []
  const evidence = claims.map((claim) => String(claim.kind || '') + '：' + String(claim.value || '') + '（原文「' + String(claim.quote || '') + '」）')
  const rejectText = lead.reject_reason ? rejectReasonLabel(lead) : ''
  const decisionText = lead.decision && lead.decision.reason_text ? String(lead.decision.reason_text).trim() : ''
  const hasDiagnostics = Boolean(
    (extended && Object.keys(extended).length) ||
      evidence.length ||
      unknowns.length ||
      lead.failure_reason ||
      rejectText ||
      decisionText,
  )
  return h(
    'div',
    { className: 'ds-lead-info' },
    h('div', { className: 'ds-lead-text' }, lead.text || ''),
    h(
      'div',
      { className: 'ds-lead-meta' },
      h('span', null, '行业包：' + packLabelForLead(lead, packs)),
      h('span', null, '来源：' + platformLabel(lead.platform)),
      isCommentLead(lead) && lead.author_display
        ? h('span', null, '评论作者：' + String(lead.author_display))
        : null,
      lead.city ? h('span', null, '城市：' + String(lead.city)) : null,
      h('span', null, '发布：' + formatAge(lead.published_at)),
    ),
    h(
      'div',
      { className: 'ds-row' },
      lead.state === 'rejected_human'
        ? h('span', { className: 'badge err' }, '人工拒因已记录（仅本工作区同包按批统计）')
        : null,
      lead.decision_actor ? h('span', { className: 'badge' }, '已人工审核') : null,
      lead.delivery_count ? h('span', { className: 'badge ok' }, '本地模拟交付 ' + String(lead.delivery_count) + ' 次') : null,
      lead.feedback_code ? h('span', { className: 'badge acc' }, '回执 ' + String(lead.feedback_code)) : null,
    ),
    leadLinkArea(lead),
    decisionText
      ? h('div', { className: 'ds-lead-reason' }, '人工拒绝原因：' + decisionText)
      : lead.state === 'rejected_human'
        ? h('div', { className: 'ds-lead-reason' }, '人工拒绝（未填写原因）')
        : null,
    rejectText
      ? h('div', { className: 'ds-lead-reason' }, '判定未通过：' + rejectText)
      : null,
    hasDiagnostics
      ? h(
          'details',
          { className: 'ds-more' },
          h('summary', null, '详情与诊断'),
          h(
            'div',
            { className: 'ds-debug-block' },
            rejectText ? h('div', null, '拒因记录：' + rejectText) : null,
            decisionText ? h('div', null, '人工拒因：' + decisionText) : null,
            extended && Object.keys(extended).length
              ? h('div', null, '扩展字段：' + JSON.stringify(extended))
              : null,
            evidence.length ? h('div', null, '证据引用：\n' + evidence.join('\n')) : null,
            unknowns.length ? h('div', null, '未知项：' + unknowns.join('、')) : null,
            lead.failure_reason
              ? h(
                  'div',
                  null,
                  '技术失败：' +
                    (lead.error_code ? '[' + String(lead.error_code) + '] ' : '') +
                    String(lead.failure_reason) +
                    (lead.failure_count ? '（累计 ' + String(lead.failure_count) + ' 次）' : '') +
                    (lead.next_retry_at ? '；最早可重试时点 ' + formatAge(lead.next_retry_at) : '') +
                    '；待重判，不计质量拒绝',
                )
              : null,
          ),
        )
      : null,
  )
}

function LeadRow(props) {
  const lead = props.lead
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
      h('span', { className: 'ds-lead-code' }, String(lead.lead_code || '')),
      h('span', { className: 'badge' }, packLabelForLead(lead, props.packs)),
      leadTypeBadge(lead),
      h('span', { className: 'badge acc' }, leadStateLabel(lead.state)),
      lead.decision_actor ? h('span', { className: 'badge' }, '已人工审核') : null,
      lead.state === 'rejected_auto' ? h('span', { className: 'badge err' }, '自动拒绝') : null,
    ),
    leadInfo(lead, props.packs),
    lead.state === 'rejected_human'
      ? h(
          'div',
          { className: 'ds-row' },
          h(
            'button',
            {
              type: 'button',
              className: 'btn ghost mini',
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
          { className: 'ds-feedback-row' },
          h('span', { className: 'ds-muted' }, '本地模拟交付回执：'),
          h('button', { type: 'button', className: 'btn mini', 'data-testid': 'lead-feedback-A-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'A', latestDeliveryRef) }, 'A 已联系'),
          h('button', { type: 'button', className: 'btn mini', 'data-testid': 'lead-feedback-B-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'B', latestDeliveryRef) }, 'B 未联系'),
          h('button', { type: 'button', className: 'btn mini', 'data-testid': 'lead-feedback-C-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'C', latestDeliveryRef) }, 'C 不感兴趣'),
          h('button', { type: 'button', className: 'btn mini', 'data-testid': 'lead-feedback-D-' + lead.lead_code, disabled: props.busy, onClick: () => props.onFeedback(lead, 'D', latestDeliveryRef) }, 'D 已成单'),
        )
      : null,
  )
}

function LeadDrawer(props) {
  const lead = props.lead || null
  const packs = props.packs || []
  const code = lead && lead.lead_code ? String(lead.lead_code) : ''
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
  React.useEffect(() => {
    if (!lead || typeof document === 'undefined' || !document.addEventListener) return undefined
    const onKey = (event) => {
      if (event && event.key === 'Escape' && typeof props.onClose === 'function') props.onClose()
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [code])
  if (!lead) return null
  const showActions = lead.state === 'pending_review' && typeof props.onReview === 'function'
  return h(
    'div',
    { className: 'ds-drawer-layer', 'data-testid': 'lead-drawer-layer' },
    h('div', {
      className: 'ds-drawer-mask',
      'data-testid': 'lead-drawer-mask',
      onClick: () => {
        if (typeof props.onClose === 'function') props.onClose()
      },
    }),
    h(
      'aside',
      {
        className: 'ds-drawer',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': '线索详情',
        'data-testid': 'lead-drawer',
      },
      h(
        'div',
        { className: 'ds-dhead' },
        h(
          'div',
          { className: 'ds-dh1' },
          h('b', null, code),
          h(
            'div',
            { className: 'ds-dh2' },
            h('span', { className: 'badge' }, packLabelForLead(lead, packs)),
            leadTypeBadge(lead),
            h('span', { className: 'badge acc' }, leadStateLabel(lead.state)),
            lead.city ? h('span', null, String(lead.city)) : null,
            h('span', null, formatAge(lead.published_at)),
          ),
        ),
        h(
          'button',
          {
            type: 'button',
            className: 'ds-close',
            'data-testid': 'lead-drawer-close',
            'aria-label': '关闭线索详情',
            onClick: () => {
              if (typeof props.onClose === 'function') props.onClose()
            },
          },
          '×',
        ),
      ),
      h(
        'div',
        { className: 'ds-dbody' },
        leadInfo(lead, packs),
        showActions ? h(ReviewActions, { lead, busy, onReview: props.onReview }) : null,
        lead.state === 'rejected_human'
          ? h(
              'div',
              { className: 'ds-row', style: { marginTop: '10px' } },
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn ghost',
                  'data-testid': 'drawer-goto-tuning-' + code,
                  disabled: busy,
                  onClick: () => {
                    if (busy) return
                    if (typeof props.onGotoTuning === 'function') props.onGotoTuning(lead)
                  },
                },
                '查看调词与偏好',
              ),
            )
          : null,
      ),
    ),
  )
}

function noticeClass(notice) {
  return notice && notice.kind === 'error' ? 'ds-error' : 'ds-notice'
}

function noticeText(notice) {
  if (!notice) return ''
  return typeof notice === 'string' ? notice : String(notice.text || '')
}

function ViewHead(props) {
  return h(
    'div',
    { className: 'ds-vhead' },
    h(
      'div',
      null,
      h('h1', null, props.title || ''),
      props.meta ? h('div', { className: 'ds-meta' }, props.meta) : null,
    ),
    props.right ? h('div', { className: 'ds-vhead-right' }, props.right) : null,
  )
}

function runIsActive(run) {
  return Boolean(run && (run.status === 'queued' || run.status === 'running'))
}

function packDisplay(pack, packs) {
  if (!pack) return '—'
  let name = ''
  let version = ''
  let display = ''
  if (typeof pack === 'string') {
    const parts = pack.split('@')
    name = parts[0] || ''
    version = parts[1] || ''
  } else if (typeof pack === 'object') {
    name = String(pack.name || '')
    version = String(pack.version || '')
    display = String(pack.display_name || '')
  }
  if (display) return display
  if (name && Array.isArray(packs)) {
    const exact = packs.find(
      (item) => String(item.name) === name && (!version || String(item.version) === version),
    )
    const found = exact || packs.find((item) => String(item.name) === name)
    if (found) return String(found.display_name || found.name)
  }
  return name || '行业包'
}

function runGoal(run) {
  const conditions = (run && run.conditions) || {}
  if (conditions.goal) return String(conditions.goal)
  if (run && run.goal) return String(run.goal)
  return '未填写目标描述'
}

function runSourceText(run) {
  if (!run) return '—'
  if (run.synthetic === false || (run.source && run.source !== 'sample')) {
    return SOURCE_LABELS[run.source] || '真实只读源'
  }
  return '离线样例'
}

function runStatusText(run) {
  if (!run) return '—'
  return STAGE_LABELS[run.stage] || STAGE_LABELS[run.status] || '待处理'
}

function runTone(run) {
  if (!run) return ''
  if (runIsActive(run)) return 'warn'
  if (run.status === 'failed' || run.status === 'interrupted') return 'err'
  if (run.status === 'stopped') return ''
  return 'ok'
}

function RunDiagnostics(props) {
  const group = props.group
  const runs = group.runs || []
  return h(
    'details',
    {
      className: 'ds-run-debug',
      onClick: (event) => event.stopPropagation(),
      onKeyDown: (event) => event.stopPropagation(),
    },
    h('summary', null, '运行详情与诊断'),
    h(
      'div',
      { className: 'ds-run-debug-body' },
      runs.map((run) => {
        const plan = run.plan
        const queries =
          plan && Array.isArray(plan.queries) && plan.queries.length
            ? (plan.planner_mode === 'llm_digested' ? 'AI 消化检索词：' : '规则检索词：') +
              plan.queries.join(' · ') +
              (plan.intent_summary ? '（诉求：' + plan.intent_summary + '）' : '')
            : ''
        return h(
          'div',
          { key: run.run_id, className: 'ds-debug-run' },
          h('div', null, '任务编号 ' + String(run.task_id || '—') + ' · 运行编号 ' + String(run.run_id || '—')),
          run.batch_id ? h('div', null, '批次 ' + String(run.batch_id)) : null,
          run.marker ? h('div', null, '本轮标记 ' + String(run.marker)) : null,
          queries ? h('div', { 'data-testid': 'run-queries-' + run.run_id }, queries) : null,
          run.error
            ? h(
                'div',
                { 'data-testid': 'run-error-' + run.run_id },
                '异常：' + (runErrorLabel(run.error) || '运行未正常完成，请展开下方技术代码查看原因'),
              )
            : null,
          run.error
            ? h(
                'details',
                { className: 'ds-more ds-tech-code' },
                h('summary', null, '技术代码'),
                h('div', { className: 'ds-muted' }, String(run.error)),
              )
            : null,
        )
      }),
    ),
  )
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
  const [source, setSource] = React.useState(() => defaultRunSource(data.readiness))
  const [smallTrial, setSmallTrial] = React.useState(true)
  const [smallTrialSingle, setSmallTrialSingle] = React.useState(false)
  const [creating, setCreating] = React.useState(false)
  const [editingTask, setEditingTask] = React.useState(false)
  const [selectedTaskId, setSelectedTaskId] = React.useState('')
  const [showAllTasks, setShowAllTasks] = React.useState(false)
  React.useEffect(() => {
    setGoal('')
    setCity('')
    setTaskId('')
    setMarker('')
    setSmallTrialSingle(false)
    setCreating(false)
    setEditingTask(false)
    setSelectedTaskId('')
    setShowAllTasks(false)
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
  const activeRun = runs.find((run) => runIsActive(run)) || null

  // 以 task_id 将异步 /runs 聚合成任务；默认只展示最近 5 个任务。
  const taskGroups = []
  const groupByTask = {}
  runs.forEach((run) => {
    const key = String(run.task_id || run.run_id || '')
    let group = groupByTask[key]
    if (!group) {
      group = { taskId: key, latest: run, runs: [] }
      groupByTask[key] = group
      taskGroups.push(group)
    }
    group.runs.push(run)
    const runAt = Date.parse(run.created_at || '') || 0
    const latestAt = Date.parse(group.latest.created_at || '') || 0
    if (runAt >= latestAt) group.latest = run
  })
  taskGroups.sort(
    (a, b) => (Date.parse(b.latest.created_at || '') || 0) - (Date.parse(a.latest.created_at || '') || 0),
  )
  const activeGroup = taskGroups.find((group) => group.runs.some((run) => runIsActive(run))) || null
  const selectedGroup =
    taskGroups.find((group) => group.taskId === selectedTaskId) || activeGroup || taskGroups[0] || null
  const livePendingSource = Array.isArray(data.leads)
    ? data.leads
    : Array.isArray(data.leadsPending)
      ? data.leadsPending
      : null
  const livePendingComplete = Array.isArray(livePendingSource) && livePendingSource.length < 300
  const livePendingByTask = {}
  if (livePendingComplete) {
    livePendingSource.forEach((lead) => {
      if (!lead) return
      const state = lead.state === undefined || lead.state === null ? 'pending_review' : String(lead.state)
      if (state !== 'pending_review') return
      const key = String(lead.task_id || '')
      if (!key) return
      livePendingByTask[key] = (livePendingByTask[key] || 0) + 1
    })
  }
  const livePendingFor = (taskId) => {
    const key = String(taskId || '')
    if (!livePendingComplete || !key) return null
    return livePendingByTask[key] || 0
  }
  const openReviewFor = (taskId) => {
    if (typeof props.onOpenReview === 'function') props.onOpenReview(taskId || '')
  }
  const TASK_PREVIEW = 5
  let shownGroups = showAllTasks || taskGroups.length <= TASK_PREVIEW ? taskGroups : taskGroups.slice(0, TASK_PREVIEW)
  if (selectedGroup && !shownGroups.some((group) => group.taskId === selectedGroup.taskId)) {
    shownGroups = shownGroups.concat([selectedGroup])
  }
  const showComposer = runs.length === 0 || creating
  const goalSplitHint =
    '提示：直接用自然语言描述目标客户与诉求；真实跑批前会自动结合当前行业包与目标城市消化生成小红书买家检索词（可用「词」锁定精确词）。'

  const beginNewTask = () => {
    setEditingTask(false)
    setCreating(true)
    setGoal('')
    setCity('')
    setTaskId('')
    setMarker('')
    setSource(defaultRunSource(readiness))
  }
  const beginEditTask = (group) => {
    if (!group || !group.latest) return
    const latest = group.latest
    const conditions = latest.conditions || {}
    setEditingTask(true)
    setCreating(true)
    setSelectedTaskId(group.taskId)
    setGoal(conditions.goal || latest.goal || '')
    setCity(conditions.city || latest.city || '')
    setTaskId(latest.task_id || group.taskId || '')
    setMarker('')
    if (['sample', 'bsk', 'tikhub'].includes(String(latest.source || ''))) {
      setSource(String(latest.source))
    }
    if (latest.pack && packs.some((item) => packKeyOf(item) === packKeyOf(latest.pack))) {
      choosePack(packKeyOf(latest.pack))
    }
  }
  const cancelComposer = () => {
    setCreating(false)
    setEditingTask(false)
    setGoal('')
    setCity('')
    setTaskId('')
    setMarker('')
  }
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
              ? '请到「设置」→「就绪体检与熔断状态」由人工解除熔断。'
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
          ? '已启动真实只读跑批（' +
            (SOURCE_LABELS[source] || '真实只读源') +
            '；仅只读，严格限额）'
          : '已启动样例跑批（离线样例源，未访问任何真实平台）',
        runId: doc.run_id,
        runStatus: (doc.run && doc.run.status) || 'queued',
        noticeKind: 'started',
      }),
    ).then((applied) => {
      if (!applied) return
      setMarker('')
      setCreating(false)
      setEditingTask(false)
      setSelectedTaskId('')
    })
  }
  const stop = (run) => {
    if (props.busy || props.switchingClient) return
    props.act(
      () => requestJson(API + '/runs/' + encodeURIComponent(run.run_id) + '/stop', { method: 'POST', body: {} }),
      (doc) => ({
        text: '已请求停止跑批（当前状态：' + runStatusLabel((doc.run && doc.run.status) || '') + '）',
        runId: run.run_id,
        runStatus: (doc.run && doc.run.status) || '',
      }),
    )
  }

  const packSelect = packs.length
    ? h(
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
            String(item.display_name || item.name) + (item.source === 'workspace' ? ' · 工作区' : ' · 内置'),
          ),
        ),
      )
    : null

  const composer = h(
    'div',
    { className: 'card ds-composer' },
    h(
      'div',
      { className: 'card-h' },
      h('h2', null, editingTask ? '调整需求后再跑' : '新建任务'),
      runs.length > 0 ? h('button', { type: 'button', className: 'btn ghost mini', disabled: props.busy, onClick: cancelComposer }, '取消') : null,
    ),
    packs.length
      ? h(
          'div',
          { className: 'ds-col' },
          h('label', { className: 'ds-label' }, '想找什么样的客户或需求？'),
          h('textarea', {
            className: 'ds-input ds-goal',
            value: goal,
            'data-testid': 'goal-input',
            placeholder: '例：找最近准备装修、想对比本地团队报价的业主；或直接写下你的目标客户与诉求',
            onChange: (event) => setGoal(event.target.value),
          }),
          h('div', { className: 'ds-note', 'data-testid': 'goal-split-hint' }, goalSplitHint),
          h(
            'div',
            { className: 'ds-row ds-composer-row' },
            h(
              'label',
              { className: 'ds-field' },
              h('span', { className: 'ds-label' }, '目标城市'),
              h('input', {
                value: city,
                'data-testid': 'city-input',
                placeholder: '例如：上海（选填）',
                onChange: (event) => setCity(event.target.value),
              }),
            ),
            h(
              'label',
              { className: 'ds-field' },
              h('span', { className: 'ds-label' }, '行业包'),
              packSelect,
            ),
          ),
          h(
            'details',
            { className: 'ds-advanced' },
            h('summary', null, '数据源与高级选项（当前：' + (SOURCE_LABELS[source] || source) + '）'),
            h(
              'div',
              { className: 'ds-col' },
              h(
                'div',
                { className: 'ds-row' },
                h('span', { className: 'ds-label' }, '抓取源'),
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
                    { className: 'ds-col ds-small-trial', 'data-testid': 'small-trial-box' },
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
              h('input', {
                value: taskId,
                'data-testid': 'task-id-input',
                placeholder: '沿用任务编号（选填，跨源对照延续同任务去重）',
                onChange: (event) => setTaskId(event.target.value),
              }),
              h('input', {
                value: marker,
                'data-testid': 'marker-input',
                placeholder: '本轮独有标记（选填，仅离线样例写入首条样例）',
                onChange: (event) => setMarker(event.target.value),
              }),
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
                            ? '（所有抓取源暂时被后端 409 阻断，请到「设置」→「就绪体检与熔断状态」由人工解除熔断）'
                            : '（风险状态异常，按不放行处理，不会自动清理；请人工检查本机风险状态）'
                          : sourceInfo && sourceInfo.reason
                            ? '（' + sourceReasonLabel(sourceInfo.reason) + '）'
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
                          ? '抓取源：风控熔断（需人工恢复）生效中，离线样例与真实只读线均被后端 409 统一阻断；请到「设置」→「就绪体检与熔断状态」由人工解除熔断。'
                          : '抓取源：风险状态异常（不放行）生效中，离线样例与真实只读线均被后端 409 统一阻断；不会自动清理，请人工检查本机风险状态。',
                      )
                    : h(
                        'div',
                        { className: 'ds-muted' },
                        '抓取源：离线样例（合成素材，未访问任何真实平台）。真实 BSK 免费线与 TikHub 付费线需在「设置」按就绪状态与限额选用，未就绪时不会回退样例或伪装成功。',
                      ),
              ),
            ),
          ),
        )
      : h(
          'div',
          { className: 'ds-error' },
          '未发现可用行业包（无默认回退）。请在当前工作区 packs/ 下新增行业包文件夹，模板目录 _template 不展示。',
        ),
    h(
      'div',
      { className: 'ds-rowbtns ds-composer-actions' },
      h(
        'button',
        {
          type: 'button',
          className: 'btn primary',
          'data-primary': 'true',
          'data-testid': 'start-run',
          disabled:
            !selected ||
            props.busy ||
            props.switchingClient ||
            Boolean(activeRun) ||
            !sourceReady ||
            (smallTrialActive && !smallTrialConsistent),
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
  )

  const activeBanner = activeRun
    ? h(
        'div',
        { className: 'ds-banner ds-active-banner' },
        h('span', { className: 'badge warn' }, runStatusText(activeRun)),
        h('strong', null, runGoal(activeRun)),
        h('span', { className: 'ds-muted' }, packDisplay(activeRun.pack, packs) + ' · ' + runSourceText(activeRun)),
        h(
          'button',
          {
            type: 'button',
            className: 'btn',
            'data-testid': 'stop-run',
            disabled: props.busy || props.switchingClient,
            onClick: () => stop(activeRun),
          },
          '立即停止',
        ),
      )
    : null

  const detail = selectedGroup
    ? (() => {
        const latest = selectedGroup.latest
        const counts = latest.counts || {}
        const snapshotPending = Number(counts.pending_review || 0)
        const livePending = livePendingFor(selectedGroup.taskId)
        const pendingCount = livePending !== null ? livePending : snapshotPending
        const valueOrDash = (value) => (value === undefined || value === null ? '—' : String(value))
        const status = runStatusText(latest)
        return h(
          'div',
          { className: 'card ds-task-detail', 'data-testid': 'run-' + latest.run_id },
          h(
            'div',
            { className: 'jd-h' },
            h(
              'div',
              null,
              h('h3', null, runGoal(latest)),
              h(
                'div',
                { className: 'meta' },
                h('span', null, packDisplay(latest.pack, packs)),
                h('span', null, runSourceText(latest)),
                h('span', null, formatAge(latest.created_at)),
                h('span', null, selectedGroup.runs.length + ' 批'),
              ),
            ),
            h(
              'div',
              { className: 'jd-acts' },
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'rerun-task',
                  disabled: props.busy || props.switchingClient,
                  onClick: () => beginEditTask(selectedGroup),
                },
                '沿用需求再跑',
              ),
              pendingCount > 0 && typeof props.onOpenReview === 'function'
                ? h(
                    'button',
                    {
                      type: 'button',
                      className: 'btn primary',
                      disabled: props.busy,
                      'data-testid': 'open-review-task',
                      onClick: () => openReviewFor(selectedGroup.taskId),
                    },
                    '去审核 ' + pendingCount + ' 条',
                  )
                : null,
            ),
          ),
          h(
            'div',
            { className: 'ds-task-status' },
            h('span', { className: 'badge ' + runTone(latest) }, status),
            latest.stop_requested ? h('span', null, '已收到停止请求') : null,
            latest.status === 'interrupted' ? h('span', null, '服务重启或手动停止导致中断，可重新发起。') : null,
            latest.status === 'stopped' ? h('span', null, '任务已按停止请求中途停止。') : null,
          ),
          h(
            'dl',
            { className: 'ds-batch-metrics' },
            h('div', null, h('dt', null, '页面加载'), h('dd', null, valueOrDash(counts.loads_used))),
            h(
              'div',
              null,
              h('dt', null, '搜到帖子'),
              h('dd', null, valueOrDash(counts.observations_total !== undefined ? counts.observations_total : counts.discovered_total)),
            ),
            h(
              'div',
              null,
              h('dt', null, '已读详情'),
              h('dd', null, valueOrDash(counts.posts_fetched !== undefined ? counts.posts_fetched : counts.fetched_total)),
            ),
            h(
              'div',
              null,
              h('dt', null, '入库线索'),
              h('dd', null, valueOrDash(counts.leads_total !== undefined ? counts.leads_total : counts.observations_ingested)),
            ),
            h(
              'div',
              null,
              h('dt', null, '待审核' + (livePending !== null ? '（当前）' : '（跑批时）')),
              h('dd', null, valueOrDash(livePending !== null ? livePending : counts.pending_review)),
            ),
            h(
              'div',
              null,
              h('dt', null, '已筛除'),
              h('dd', null, valueOrDash(counts.rejected !== undefined ? counts.rejected : counts.filtered_total)),
            ),
          ),
          livePending !== null && livePending !== snapshotPending
            ? h(
                'div',
                { className: 'ds-note', 'data-testid': 'pending-reconcile-note' },
                '跑批时快照待审核 ' +
                  snapshotPending +
                  ' 条，当前实际待审核 ' +
                  livePending +
                  ' 条（差额来自跑批后已人工处理的线索）。',
              )
            : null,
          latest.notice ? h('div', { className: 'ds-note' }, latest.notice) : null,
          counts.circuit_open
            ? h('div', { className: 'ds-banner' }, '已触发熔断：需人工解除后才能再次从该来源抓取。')
            : null,
          counts.budget_exhausted
            ? h('div', { className: 'ds-banner' }, '预算耗尽已停止；未超支，未发起新请求。')
            : null,
          counts.load_limit_reached
            ? h('div', { className: 'ds-banner' }, '已达到加载次数上限；未继续发起新请求。')
            : null,
          counts.early_stopped
            ? h('div', { className: 'ds-note' }, '已按零产出/重复规则提前结束，未继续加载或重试。')
            : null,
          latest.status === 'failed' || latest.status === 'interrupted'
            ? h('div', { className: 'ds-note' }, '本批未正常完成；技术诊断已收在左侧任务卡的「运行详情与诊断」中。')
            : null,
        )
      })()
    : null

  const list = runs.length
    ? h(
        'div',
        { className: 'ds-task-list jlist' },
        h(
          'div',
          { className: 'task-list-label' },
          h('span', null, '采集任务 · ' + taskGroups.length),
          taskGroups.length > TASK_PREVIEW
            ? h(
                'button',
                {
                  type: 'button',
                  className: 'mini',
                  'aria-expanded': showAllTasks,
                  onClick: () => setShowAllTasks((value) => !value),
                },
                showAllTasks ? '收起' : '展开全部 ' + taskGroups.length + ' 个',
              )
            : null,
        ),
        shownGroups.map((group) => {
          const latest = group.latest
          const counts = latest.counts || {}
          const running = group.runs.some((run) => runIsActive(run))
          const livePending = livePendingFor(group.taskId)
          const pending = livePending !== null ? livePending : Number(counts.pending_review || 0)
          const leads = Number(counts.leads_total || 0)
          const isSelected = selectedGroup && selectedGroup.taskId === group.taskId
          const choose = () => {
            setSelectedTaskId(group.taskId)
            setCreating(false)
            setEditingTask(false)
          }
          return h(
            'div',
            {
              key: group.taskId,
              className: 'jcard' + (isSelected ? ' on' : ''),
              role: 'button',
              tabIndex: 0,
              'aria-pressed': isSelected,
              'data-testid': 'task-card-' + group.taskId,
              onClick: choose,
              onKeyDown: (event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault()
                  choose()
                }
              },
            },
            h(
              'div',
              { className: 'jc-h' },
              h('span', { className: 'jc-dot' + (running ? ' on' : '') }),
              h('span', { className: 'jc-time' }, formatAge(latest.created_at)),
              h('span', { className: 'jc-state' }, runStatusText(latest)),
            ),
            h('div', { className: 'jg' }, runGoal(latest)),
            h(
              'div',
              { className: 'jm' },
              h('span', { className: 'badge' }, packDisplay(latest.pack, packs)),
              h('span', { className: 'badge' }, runSourceText(latest)),
              h(
                'span',
                { style: { marginLeft: 'auto' } },
                group.runs.length +
                  ' 批' +
                  (running
                    ? leads
                      ? ' · 已入库 ' + leads
                      : ' · 进行中'
                    : pending
                      ? ' · 待审 ' + pending
                      : leads
                        ? ' · 线索 ' + leads
                        : ''),
              ),
            ),
            RunDiagnostics({ group }),
          )
        }),
      )
    : h(
        'div',
        { className: 'ds-task-list jlist' },
        h(
          'div',
          { className: 'empty' },
          h('b', null, '还没有采集批次'),
          h('span', null, '在右侧填写目标客户与需求，选择行业包后开始跑批。'),
        ),
      )

  if (runs.length === 0) {
    return h(
      'div',
      { className: 'ds-col' },
      h(ViewHead, {
        title: '任务',
        meta: '用自然语言描述目标客户，按行业包发起只读跑批；结果进入待审核。',
        right: props.onOpenReview
          ? h(
              'button',
              { type: 'button', className: 'btn', disabled: props.busy, onClick: () => openReviewFor('') },
              '去线索处理',
            )
          : null,
      }),
      composer,
    )
  }

  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '任务',
      meta: '查看最近采集任务的进度与结果；每个任务只展示人话摘要，诊断信息默认折叠。',
      right: h(
        'button',
        {
          type: 'button',
          className: 'btn primary',
          'data-testid': 'new-task',
          disabled: props.busy || Boolean(activeRun),
          onClick: beginNewTask,
        },
        '新建任务',
      ),
    }),
    activeBanner,
    h(
      'div',
      { className: 'split ds-task-split' },
      list,
      h(
        'div',
        { className: 'ds-task-right ds-col' },
        showComposer ? composer : detail,
      ),
    ),
  )
}

function ReviewView(props) {
  const data = props.data || {}
  const packs = data.packs || []
  const queue = data.queue || { queue: [], count: 0 }
  const pending = data.leadsPending || []
  const taskFilter = String(props.taskFilter || '')
  const visiblePending = taskFilter
    ? pending.filter((lead) => String((lead && lead.task_id) || '') === taskFilter)
    : pending
  const deliveries = data.deliveries || { items: [], targets: [] }
  const deliveryItems = Array.isArray(deliveries.items) ? deliveries.items : []
  const statusDoc = data.status && data.status.status ? data.status.status : {}
  const funnel = statusDoc.funnel || {}
  const [tab, setTab] = React.useState('review')
  const scopeKey = String(props.scopeKey || '')
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
  React.useEffect(() => {
    setTab('review')
  }, [scopeKey])
  const queueCount = Number(queue.count || 0)
  const pendingCount =
    funnel.pending_review !== undefined && funnel.pending_review !== null
      ? Number(funnel.pending_review || 0)
      : pending.length
  const pushCount =
    funnel.pending_push !== undefined && funnel.pending_push !== null
      ? Number(funnel.pending_push || 0)
      : deliveryItems.filter(
          (item) =>
            item.status === 'awaiting_authorize' ||
            item.status === 'pending_execute' ||
            item.status === 'sending' ||
            item.status === 'failed' ||
            item.status === 'needs_reconcile',
        ).length
  const rejectedCount = Number(funnel.rejected_human || 0) + Number(funnel.rejected_auto || 0)
  const retry = () => {
    if (busy) return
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
  const openLead = (lead) => {
    if (typeof props.onOpenLead === 'function') props.onOpenLead(lead)
  }
  const pipelineStep = (label, value, tone) =>
    h(
      'div',
      { className: 'ds-pstep' },
      h('span', { className: 'pn' }, value === null || value === undefined ? '—' : String(value)),
      h('span', { className: 'pl' }, label),
      tone ? h('span', { className: 'badge ' + tone }, tone === 'warn' ? '需处理' : tone === 'acc' ? '2C 接入' : '') : null,
    )
  const tabButton = (id, label, count) =>
    h(
      'button',
      {
        type: 'button',
        role: 'tab',
        'aria-selected': tab === id ? 'true' : 'false',
        className: tab === id ? 'on' : '',
        'data-testid': 'review-tab-' + id,
        onClick: () => setTab(id),
      },
      h('span', null, label),
      h('span', { className: 'n' }, count === null || count === undefined ? '' : String(count)),
    )
  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '线索处理',
      meta: '逐条核对线索，再决定通过或拒绝；通过后进入待推送，可在此确认本地模拟交付与回执。',
    }),
    h(
      'div',
      { className: 'ds-pipeline', 'aria-label': '线索流转概览' },
      pipelineStep('待审核', pendingCount),
      h('span', { className: 'parrow', 'aria-hidden': 'true' }, '›'),
      pipelineStep('待重判', queueCount, queueCount > 0 ? 'warn' : ''),
      h('span', { className: 'parrow', 'aria-hidden': 'true' }, '›'),
      pipelineStep('待推送', pushCount),
      h('span', { className: 'parrow', 'aria-hidden': 'true' }, '›'),
      pipelineStep('已推送', null, 'acc'),
      h('span', { className: 'parrow', 'aria-hidden': 'true' }, '›'),
      pipelineStep('已拒绝', rejectedCount),
    ),
    taskFilter
      ? h(
          'div',
          { className: 'ds-notice ds-review-filter', role: 'status', 'data-testid': 'review-task-filter' },
          h('span', null, '仅显示任务 ' + taskFilter + ' 的待审核线索（当前 ' + visiblePending.length + ' 条）'),
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              'data-testid': 'review-task-filter-clear',
              onClick: () => {
                if (typeof props.onClearTaskFilter === 'function') props.onClearTaskFilter()
              },
            },
            '查看全部待审核',
          ),
        )
      : null,
    queueCount > 0
      ? h(
          'div',
          { className: 'ds-banner', role: 'status', 'data-testid': 'rejudge-banner' },
          h('b', null, '待重判 ' + queueCount + ' 条'),
          h(
            'span',
            null,
            '仅人工点击后重判超时/解析失败等技术失败项；已人审或已交付的线索受保护，不会覆盖，也不会自动重判。',
          ),
          h(
            'button',
            {
              type: 'button',
              className: 'btn',
              'data-testid': 'rejudge-run',
              disabled: busy,
              onClick: retry,
            },
            '一键重试判定',
          ),
          (queue.queue || []).length
            ? h(
                'details',
                { className: 'ds-more', style: { flexBasis: '100%' } },
                h('summary', null, '查看待重判明细'),
                h(
                  'div',
                  { className: 'ds-debug-block' },
                  (queue.queue || []).slice(0, 10).map((item) =>
                    h(
                      'div',
                      { key: String(item.judgment_id), 'data-testid': 'rejudge-item-' + String(item.judgment_id) },
                      '错误 ' +
                        String(item.error_code || '—') +
                        ' · ' +
                        String(item.failure_reason || '') +
                        ' · 累计失败 ' +
                        String(item.failure_count || 0) +
                        ' 次' +
                        (item.next_retry_at ? ' · 最早重试 ' + formatAge(item.next_retry_at) : ''),
                    ),
                  ),
                ),
              )
            : null,
        )
      : null,
    h(
      'div',
      { className: 'ftabs', role: 'tablist', 'aria-label': '线索处理分区' },
      tabButton('review', '待审核', taskFilter ? visiblePending.length : pendingCount),
      tabButton('push', '待推送', pushCount),
      tabButton('sent', '已推送', null),
    ),
    tab === 'review'
      ? visiblePending.length
        ? h(
            'ul',
            { className: 'list ds-flow-list' },
            visiblePending.map((lead) =>
              h(
                'li',
                { key: lead.lead_id || lead.lead_code },
                h(
                  'button',
                  {
                    type: 'button',
                    className: 'ds-flow-row',
                    'data-testid': 'flow-lead-' + lead.lead_code,
                    onClick: () => openLead(lead),
                  },
                  h('span', { className: 'ds-flow-code' }, String(lead.lead_code || '')),
                  h(
                    'span',
                    { className: 'ds-flow-cell' },
                    h('span', { className: 'ds-packdot' }),
                    h('span', { className: 'ds-flow-pack' }, packLabelForLead(lead, packs)),
                  ),
                  h(
                    'span',
                    { className: 'ds-flow-copy' },
                    h('b', null, String(lead.text || '（无正文）')),
                    h(
                      'span',
                      null,
                      [
                        isCommentLead(lead) ? '评论' : '',
                        isCommentLead(lead) && lead.parent_stable_source_id
                          ? '父帖 ' + String(lead.parent_stable_source_id)
                          : '',
                        isCommentLead(lead) && lead.author_display ? '作者 ' + String(lead.author_display) : '',
                        lead.city ? String(lead.city) : '',
                        platformLabel(lead.platform),
                        formatAge(lead.published_at),
                      ]
                        .filter(Boolean)
                        .join(' · '),
                    ),
                  ),
                  h('span', { className: 'badge acc' }, leadStateLabel(lead.state)),
                  h('span', { className: 'ds-chev', 'aria-hidden': 'true' }, '›'),
                ),
              ),
            ),
          )
        : h(
            'div',
            { className: 'empty', 'data-testid': 'review-empty' },
            h('b', null, taskFilter ? '该任务暂无待审核线索' : '暂无待审核线索'),
            h(
              'span',
              null,
              props.loading
                ? '载入中…'
                : taskFilter
                  ? '可能已全部人工处理；可点击上方「查看全部待审核」恢复全部线索。'
                  : '先到「任务」发起一轮跑批，产出的线索会出现在这里。',
            ),
          )
      : tab === 'push'
        ? h(PushView, {
            data,
            busy,
            switchingClient: Boolean(props.switchingClient),
            scopeKey,
            act: props.act,
            loading: props.loading,
          })
        : h(
            'div',
            { className: 'empty', 'data-testid': 'push-sent-placeholder' },
            h('b', null, '已推送 · 2C 阶段接入'),
            h('span', null, '真实飞书 / 企业微信推送与外部回执将在 2C 阶段接入；当前不展示、不伪造任何推送记录。'),
          ),
  )
}

function PushCard(props) {
  const item = props.item
  const targets = props.targets || []
  const [target, setTarget] = React.useState(targets.length ? targets[0].id : 'simulated_local')
  const [confirm, setConfirm] = React.useState(null)
  const [feedbackBusy, setFeedbackBusy] = React.useState(false)
  const scopeKey = String(props.scopeKey || '')
  const busy = Boolean(props.busy) || Boolean(props.switchingClient) || feedbackBusy
  const statusLabel = DELIVERY_STATUS_LABELS[item.status] || '状态未明'
  const chooseTarget = () => {
    if (!targets.some((entry) => entry.id === target)) return targets.length ? targets[0].id : 'simulated_local'
    return target
  }
  const targetLabel = (id) => {
    const found = targets.find((entry) => entry.id === id)
    if (found) return found.label
    if (id === item.target && item.target_label) return item.target_label
    if (!id || id === 'simulated_local') return '本地模拟出口'
    return String(id)
  }
  React.useEffect(() => {
    setConfirm(null)
  }, [scopeKey, item.lead_code, item.content_revision, item.target, item.task_ref, item.status, item.text, item.quote])
  const authorizeConfirmValid = Boolean(
    confirm &&
      confirm.scope === scopeKey &&
      confirm.mode === 'authorize' &&
      confirm.lead_code === item.lead_code &&
      confirm.target === chooseTarget() &&
      confirm.content_revision === item.content_revision &&
      confirm.quote === (item.quote || item.text || ''),
  )
  const executeConfirmValid = Boolean(
    confirm &&
      confirm.scope === scopeKey &&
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
      (doc) =>
        doc.status === 'delivered'
          ? '模拟交付完成（本地模拟出口，无真实外发）'
          : '已记录本地模拟结果（无真实外发）',
    ).then(() => setConfirm(null))
  }
  const executePending = () => {
    if (busy || !item.task_ref || !executeConfirmValid || !confirm) return
    const snap = confirm
    props.act(
      () =>
        requestJson(API + '/deliveries/' + encodeURIComponent(item.task_ref) + '/execute', {
          method: 'POST',
          body: {
            actor: 'human',
            confirm: true,
            target: snap.target,
            content_revision: snap.content_revision,
          },
        }),
      (doc) =>
        doc.status === 'delivered'
          ? '模拟交付完成（本地模拟出口，无真实外发）'
          : doc.status === 'suppressed'
            ? '本地模拟未重复执行：该任务已交付或状态已变化（无真实外发）'
            : doc.status === 'refused'
              ? '本地模拟执行被拒绝：授权、内容或目标状态不满足（无真实外发）'
              : '本地模拟执行未完成，请刷新查看最新状态（无真实外发）',
    ).then(() => setConfirm(null))
  }
  const cancel = () => {
    if (busy || !item.task_ref) return
    props.act(
      () =>
        requestJson(API + '/deliveries/' + encodeURIComponent(item.task_ref) + '/cancel', {
          method: 'POST',
          body: { actor: 'human', reason: 'sidebar_cancel' },
        }),
      () => '已撤销待推送授权（仅本地记录，不会发生任何外发）',
    )
  }
  const withdraw = () => {
    if (busy || item.status !== 'awaiting_authorize') return
    props.act(
      () =>
        requestJson(API + '/deliveries/' + encodeURIComponent(item.lead_code) + '/cancel', {
          method: 'POST',
          body: { actor: 'human', reason: 'sidebar_withdraw' },
        }),
      () => '已从待推送撤出（仅本地记录，未创建授权/任务/交付，不会发生任何外发）',
    )
  }
  const feedback = (letter) => {
    if (busy || !item.delivery_ref) return
    setFeedbackBusy(true)
    props.act(
      () =>
        requestJson(API + '/deliveries/' + encodeURIComponent(item.delivery_ref) + '/feedback', {
          method: 'POST',
          body: { actor: 'human', reply: letter },
        }),
      (doc) => {
        const label =
          feedbackLabel({ reply: letter, state: doc.feedback && doc.feedback.state }) ||
          FEEDBACK_LABELS[letter] ||
          letter
        return '已登记回执 ' + label + '；A 不计入成交，仅 D 计为成交。'
      },
    ).then(() => setFeedbackBusy(false))
  }
  const statusTone =
    item.status === 'delivered'
      ? 'ok'
      : item.status === 'needs_reconcile' || item.status === 'failed' || item.status === 'blocked'
        ? 'err'
        : item.status === 'revoked'
          ? ''
          : 'warn'
  return h(
    'li',
    { className: 'ds-lead ds-push-card', 'data-testid': 'push-' + item.lead_code },
    h(
      'div',
      { className: 'ds-lead-head' },
      h('span', { className: 'ds-lead-code' }, String(item.lead_code || '')),
      h('span', { className: 'badge ' + statusTone }, statusLabel),
      h('span', { className: 'badge acc' }, '本地模拟出口 · 无真实外发'),
      item.feedback
        ? h('span', { className: 'badge' }, '回执 ' + feedbackLabel(item.feedback))
        : null,
    ),
    h(
      'div',
      { className: 'ds-lead-meta' },
      h('span', null, '目标：' + targetLabel(item.status === 'awaiting_authorize' ? chooseTarget() : item.target || chooseTarget())),
      item.source_url || item.parent_source_url ? h('span', null, platformLabel(item.platform)) : null,
      leadTypeBadge(item),
    ),
    h('div', { className: 'ds-text ds-lead-text' }, item.text || ''),
    h(
      'div',
      { className: 'ds-row' },
      leadLinkArea(item),
      item.status === 'awaiting_authorize'
        ? h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              'data-testid': 'push-withdraw-' + item.lead_code,
              disabled: busy,
              onClick: withdraw,
            },
            '取消/撤出待推送',
          )
        : null,
    ),
    h(
      'details',
      { className: 'ds-more' },
      h('summary', null, '查看待推送内容预览'),
      h('div', { className: 'ds-evidence' }, String(item.quote || item.text || '')),
    ),
    item.status === 'awaiting_authorize'
      ? h(
          'div',
          { className: 'ds-col' },
          h(
            'div',
            { className: 'ds-row' },
            h('span', { className: 'ds-label' }, '模拟出口目标'),
            h(
              'select',
              {
                'data-testid': 'target-select-' + item.lead_code,
                value: chooseTarget(),
                disabled: busy || Boolean(confirm),
                onChange: (event) => {
                  if (busy) return
                  setTarget(event.target.value)
                  setConfirm(null)
                },
              },
              targets.length
                ? targets.map((entry) => h('option', { key: entry.id, value: entry.id }, entry.label))
                : h('option', { value: 'simulated_local' }, '本地模拟出口'),
            ),
          ),
          h(
            'div',
            { className: 'ds-rowbtns' },
            h(
              'button',
              {
                type: 'button',
                className: 'btn primary',
                'data-primary': 'true',
                'data-testid': 'push-confirm-open-' + item.lead_code,
                disabled: busy || !targets.length,
                onClick: () => {
                  if (busy) return
                  setConfirm({
                    scope: scopeKey,
                    mode: 'authorize',
                    lead_code: item.lead_code,
                    target: chooseTarget(),
                    target_label: targetLabel(chooseTarget()),
                    content_revision: item.content_revision,
                    quote: item.quote || item.text || '',
                    source_url: item.source_url || '',
                    parent_source_url: item.parent_source_url || '',
                    comment_locator: item.comment_locator || null,
                    object_type: item.object_type || 'post',
                  })
                },
              },
              '确认授权并本地模拟',
            ),
          ),
          h(
            'div',
            { className: 'ds-note' },
            '普通通过仅进入待推送；未授权前不会创建交付记录。取消/撤出待推送仅本地记录，不会发生任何外发。',
          ),
        )
      : null,
    item.can_execute && item.status !== 'awaiting_authorize'
      ? h(
          'div',
          { className: 'ds-rowbtns' },
          h(
            'button',
            {
              type: 'button',
              className: 'btn primary',
              'data-primary': 'true',
              'data-testid': 'push-execute-confirm-open-' + item.lead_code,
              disabled: busy || !item.task_ref,
              onClick: () => {
                if (busy) return
                setConfirm({
                  scope: scopeKey,
                  mode: 'execute',
                  lead_code: item.lead_code,
                  task_ref: item.task_ref,
                  target: item.target,
                  target_label: targetLabel(item.target),
                  content_revision: item.content_revision,
                  quote: item.quote || item.text || '',
                  source_url: item.source_url || '',
                  parent_source_url: item.parent_source_url || '',
                  comment_locator: item.comment_locator || null,
                  object_type: item.object_type || 'post',
                })
              },
            },
            item.status === 'failed' ? '确认重试本地模拟' : '确认执行本地模拟',
          ),
          item.can_cancel
            ? h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'push-cancel-' + item.lead_code,
                  disabled: busy,
                  onClick: cancel,
                },
                '取消/撤销授权',
              )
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
            executeConfirmValid
              ? '二次确认：执行/重试待推送任务（仅本地模拟出口，无真实外发）'
              : '二次确认：仅本地模拟出口，无真实外发',
          ),
          h(
            'div',
            { className: 'ds-evidence', 'data-testid': 'push-confirm-summary-' + item.lead_code },
            '实际目标：' +
              confirm.target_label +
              '\n内容版本：' +
              String(confirm.content_revision || '当前版本') +
              '\n推送内容预览（原样引用）：\n' +
              confirm.quote,
          ),
          leadLinkArea(confirm, {
            directLabel: isCommentLead(confirm) ? '打开评论链接核对' : '打开原帖核对',
            parentLabel: '打开父帖核对',
          }),
          h(
            'div',
            { className: 'ds-muted' },
            '将按以上实际目标、内容与版本写入本工作区模拟交付记录；不会调用企微/飞书或任何外部服务，也不代表真实推送成功。切换目标或内容版本会使本确认失效，必须重新核对。',
          ),
          h(
            'div',
            { className: 'ds-rowbtns' },
            h(
              'button',
              {
                type: 'button',
                className: 'btn primary',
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
                className: 'btn ghost',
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
          h('span', { className: 'badge err' }, '待核对（暂停执行）'),
          h('span', null, '上次模拟结果不确定，不自动重发；可先核对后撤销授权。'),
          item.can_cancel
            ? h(
                'button',
                {
                  type: 'button',
                  className: 'btn mini',
                  'data-testid': 'push-cancel-' + item.lead_code,
                  disabled: busy,
                  onClick: cancel,
                },
                '取消/撤销授权',
              )
            : null,
        )
      : null,
    item.status === 'delivered'
      ? h(
          'div',
          { className: 'ds-col' },
          h(
            'div',
            { className: 'ds-lead-meta' },
            h('span', null, '本地模拟交付（无真实外发）'),
            h('span', null, item.delivery_ref ? '已有模拟交付记录' : ''),
          ),
          h(
            'div',
            { className: 'ds-feedback-row' },
            h('span', { className: 'ds-muted' }, '登记回执：'),
            h('button', { type: 'button', className: 'btn mini', 'data-testid': 'feedback-A-' + item.lead_code, disabled: busy, onClick: () => feedback('A') }, 'A 已联系'),
            h('button', { type: 'button', className: 'btn mini', 'data-testid': 'feedback-B-' + item.lead_code, disabled: busy, onClick: () => feedback('B') }, 'B 未联系'),
            h('button', { type: 'button', className: 'btn mini', 'data-testid': 'feedback-C-' + item.lead_code, disabled: busy, onClick: () => feedback('C') }, 'C 不感兴趣'),
            h('button', { type: 'button', className: 'btn mini', 'data-testid': 'feedback-D-' + item.lead_code, disabled: busy, onClick: () => feedback('D') }, 'D 已成单'),
          ),
          h('div', { className: 'ds-note' }, '回执口径：A 已联系不计成交；B 未联系；C 不感兴趣；仅 D 已成单计为成交。'),
        )
      : null,
    item.status === 'revoked' || item.status === 'blocked'
      ? h('div', { className: 'ds-note' }, '该待推送授权已撤销或被阻断，不会再执行本地模拟出口。')
      : null,
    h(
      'details',
      { className: 'ds-more' },
      h('summary', null, '技术详情'),
      h(
        'div',
        { className: 'ds-debug-block' },
        h('div', null, '任务编号：' + String(item.task_id || '—')),
        h('div', null, '批次编号：' + String(item.batch_id || '—')),
        h('div', null, '内容版本：' + String(item.content_revision || '—')),
        h('div', null, '模拟目标：' + String(item.target || '—')),
        item.delivery_ref ? h('div', null, '交付记录：' + String(item.delivery_ref)) : null,
        item.authorization_id ? h('div', null, '授权记录：' + String(item.authorization_id)) : null,
        item.last_error ? h('div', null, '最近错误：' + String(item.last_error)) : null,
      ),
    ),
  )
}

function PushView(props) {
  const data = props.data || {}
  const deliveries = data.deliveries || { items: [], targets: [] }
  const items = deliveries.items || []
  const scopeKey = String(props.scopeKey || '')
  return h(
    'div',
    { className: 'ds-col', 'data-testid': 'push-panel' },
    h(
      'div',
      { className: 'ds-sim-notice' },
      h('span', { className: 'badge acc' }, '本地模拟'),
      h('span', null, '待推送与本地模拟交付：只写入本工作区记录，不会调用企微/飞书或任何外部服务，没有真实外发。'),
    ),
    deliveries.notice ? h('div', { className: 'ds-note' }, deliveries.notice) : null,
    items.length
      ? h(
          'ul',
          { className: 'ds-push-list' },
          items.map((item) =>
            h(PushCard, {
              key: scopeKey + ':' + item.lead_code + ':' + item.content_revision,
              scopeKey,
              item,
              targets: deliveries.targets || [],
              busy: props.busy,
              switchingClient: props.switchingClient,
              act: props.act,
            }),
          ),
        )
      : h(
          'div',
          { className: 'empty' },
          h('b', null, '暂无待推送线索'),
          h(
            'span',
            null,
            props.loading
              ? '载入中…'
              : '先在「待审核」通过一条线索，它会进入待推送。普通通过不会自动授权，也不会发生任何外发。',
          ),
        ),
  )
}

function LeadsView(props) {
  const data = props.data || {}
  const packs = data.packs || []
  const runs = data.runs || []
  const [stateFilter, setStateFilter] = React.useState('')
  const [taskFilter, setTaskFilter] = React.useState('')
  const [packFilter, setPackFilter] = React.useState('')
  const [search, setSearch] = React.useState('')
  const [leads, setLeads] = React.useState(null)
  const [loading, setLoading] = React.useState(false)
  const [filterError, setFilterError] = React.useState(null)
  const [exported, setExported] = React.useState([])
  const [reloadTick, setReloadTick] = React.useState(0)
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
  const scopeKey = String(props.scopeKey || '')
  const lastScopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  React.useEffect(() => {
    if (lastScopeRef.current === scopeKey) return
    lastScopeRef.current = scopeKey
    setSearch('')
    setStateFilter('')
    setTaskFilter('')
    setPackFilter('')
    setExported([])
  }, [scopeKey])
  React.useEffect(() => {
    let cancelled = false
    const requestScope = String(props.scopeKey || '')
    setLeads(null)
    setLoading(true)
    setFilterError(null)
    requestJson(
      API +
        '/leads' +
        withQuery('', { limit: 500, state: stateFilter, task_id: taskFilter, pack: packFilter }),
    )
      .then((doc) => {
        if (cancelled) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        setLeads(doc.leads || [])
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
  }, [stateFilter, taskFilter, packFilter, props.nonce, reloadTick, props.scopeKey])
  const loadLeads = () => setReloadTick((value) => value + 1)

  const exportReport = (format) => {
    if (busy) return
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

  const tasks = []
  const seenTasks = {}
  const addTask = (value) => {
    if (!value) return
    const key = String(value)
    if (seenTasks[key]) return
    seenTasks[key] = true
    tasks.push(key)
  }
  ;(data.leads || []).forEach((lead) => addTask(lead.task_id))
  ;(leads || []).forEach((lead) => addTask(lead.task_id))
  runs.forEach((run) => addTask(run.task_id))
  const taskLabels = {}
  runs.forEach((run) => {
    const id = String(run.task_id || '')
    if (!id) return
    const goal = runGoal(run)
    if (!taskLabels[id] || taskLabels[id] === '未填写目标描述') {
      taskLabels[id] = goal
    }
  })
  const taskLabel = (value) => taskLabels[String(value || '')] || '历史任务'

  const sourceRows = leads === null ? data.leads || [] : leads
  const keyword = search.trim().toLowerCase()
  const reasonOf = (lead) => rejectReasonLabel(lead)
  const searchTextOf = (lead) =>
    [
      lead.lead_code,
      lead.text,
      lead.city,
      packLabelForLead(lead, packs),
      platformLabel(lead.platform),
      leadStateLabel(lead.state),
      reasonOf(lead),
      taskLabel(lead.task_id),
    ]
      .filter((value) => value !== undefined && value !== null && String(value).trim() !== '')
      .join(' ')
      .toLowerCase()
  const rows = keyword
    ? sourceRows.filter((lead) => searchTextOf(lead).includes(keyword))
    : sourceRows

  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '线索库',
      meta: '本工作区线索记录 · 导出仅包含已通过项',
      right: h(
        'div',
        { className: 'ds-lib-controls' },
        h(
          'button',
          {
            type: 'button',
            className: 'btn',
            disabled: busy || loading,
            onClick: loadLeads,
          },
          '刷新线索',
        ),
        h(
          'button',
          {
            type: 'button',
            className: 'btn',
            'data-testid': 'export-csv',
            disabled: busy,
            onClick: () => exportReport('csv'),
          },
          '导出 CSV',
        ),
        h(
          'button',
          {
            type: 'button',
            className: 'btn',
            'data-testid': 'export-html',
            disabled: busy,
            onClick: () => exportReport('html'),
          },
          '导出 HTML',
        ),
      ),
    }),
    h(
      'div',
      { className: 'ds-card ds-lib-toolbar' },
      h(
        'div',
        { className: 'ds-lib-search' },
        h('input', {
          type: 'search',
          value: search,
          'data-testid': 'leads-search-input',
          'aria-label': '搜索已载入线索',
          placeholder: '搜索编号、摘要、城市、行业包、平台或拒绝原因',
          onChange: (event) => setSearch(event.target.value),
        }),
        h(
          'select',
          {
            'data-testid': 'leads-state-filter',
            'aria-label': '按状态筛选',
            value: stateFilter,
            onChange: (event) => setStateFilter(event.target.value),
          },
          STATES.map((entry) => h('option', { key: entry.value, value: entry.value }, entry.label)),
        ),
        h(
          'select',
          {
            'data-testid': 'leads-task-filter',
            'aria-label': '按任务筛选',
            value: taskFilter,
            onChange: (event) => setTaskFilter(event.target.value),
          },
          h('option', { value: '' }, '全部任务'),
          tasks.map((task) =>
            h('option', { key: task, value: task }, taskLabels[task] || '历史任务'),
          ),
        ),
        h(
          'select',
          {
            'data-testid': 'leads-pack-filter',
            'aria-label': '按行业包筛选',
            value: packFilter,
            onChange: (event) => setPackFilter(event.target.value),
          },
          h('option', { value: '' }, '全部行业包'),
          packs.map((item) => {
            const value = item.name + '@' + item.version
            return h(
              'option',
              { key: value, value },
              String(item.display_name || item.name) + '（' + String(item.version || '') + '）',
            )
          }),
        ),
      ),
      h(
        'div',
        { className: 'ds-muted', 'data-testid': 'leads-search-scope' },
        '搜索范围：仅当前已载入的 ' +
          sourceRows.length +
          ' 条线索（单次最多载入 500 条；更早或超出部分未载入，可先按状态/任务/包筛选缩小范围后再搜索）。',
      ),
    ),
    h(
      'div',
      { className: 'ds-muted', 'data-testid': 'export-scope-label' },
      '导出范围：当前工作区全部已通过线索（固定导出全工作区已通过项，不受上方状态/任务/包筛选影响，也不受搜索关键词影响）。',
    ),
    filterError ? h('div', { className: 'ds-error' }, '筛选失败：' + filterError) : null,
    exported.length
      ? h(
          'div',
          { className: 'ds-card ds-exports' },
          h('div', { className: 'ds-title' }, '刚生成的导出'),
          exported.map((entry) =>
            h(
              'div',
              { key: entry.relative_path, className: 'ds-export-row' },
              h(
                'div',
                { className: 'ds-row' },
                h('span', { className: 'ds-muted' }, '相对路径'),
                h('span', { className: 'ds-mono' }, String(entry.relative_path || '')),
                h('span', { className: 'ds-muted' }, String(entry.rows === undefined ? '' : entry.rows) + ' 条'),
                h(CopyButton, {
                  value: entry.relative_path,
                  label: '复制相对路径',
                  busy,
                  onCopied: () => props.setNotice('已复制导出相对路径：' + entry.relative_path),
                  onCopyError: (reason) => props.setNotice({ kind: 'error', text: '复制失败：' + reason }),
                }),
              ),
            ),
          ),
        )
      : null,
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '线索列表（' + rows.length + ' 条）'),
      loading
        ? h('div', { className: 'ds-muted' }, '载入线索中…')
        : rows.length
          ? h(
              'div',
              { className: 'ds-table-wrap' },
              h(
                'table',
                { className: 'ds-table ds-leads-table' },
                h(
                  'thead',
                  null,
                  h(
                    'tr',
                    null,
                    h('th', null, '编号'),
                    h('th', null, '行业包'),
                    h('th', null, '线索摘要'),
                    h('th', null, '状态'),
                    h('th', null, '来源与时间'),
                    h('th', null, '原帖 / 评论定位'),
                  ),
                ),
                h(
                  'tbody',
                  null,
                  rows.map((lead) => {
                    const reason = reasonOf(lead)
                    return h(
                      'tr',
                      {
                        key: lead.lead_id || lead.lead_code,
                        'data-testid': 'lead-row-' + lead.lead_code,
                      },
                      h(
                        'td',
                        null,
                        h('div', { className: 'ds-mono' }, String(lead.lead_code || '')),
                        typeof props.onOpenLead === 'function'
                          ? h(
                              'button',
                              {
                                type: 'button',
                                className: 'btn ghost mini',
                                'data-testid': 'lead-open-' + lead.lead_code,
                                disabled: busy,
                                onClick: () => {
                                  if (busy) return
                                  props.onOpenLead(lead)
                                },
                              },
                              '查看详情',
                            )
                          : null,
                      ),
                      h('td', null, packLabelForLead(lead, packs)),
                      h(
                        'td',
                        { className: 'ds-table-summary' },
                        isCommentLead(lead) ? leadTypeBadge(lead) : null,
                        isCommentLead(lead) ? ' ' : null,
                        String(lead.text || ''),
                      ),
                      h(
                        'td',
                        null,
                        h('span', { className: 'badge acc' }, leadStateLabel(lead.state)),
                        reason ? h('div', { className: 'ds-muted' }, reason) : null,
                      ),
                      h(
                        'td',
                        null,
                        h('div', null, platformLabel(lead.platform)),
                        h(
                          'div',
                          { className: 'ds-muted' },
                          (isCommentLead(lead) && lead.author_display
                            ? '作者 ' + String(lead.author_display) + ' · '
                            : '') +
                            (lead.city ? String(lead.city) + ' · ' : '') +
                            (lead.published_at ? formatAge(lead.published_at) : '时间未知'),
                        ),
                      ),
                      h(
                        'td',
                        null,
                        leadLinkArea(lead) ||
                          h(
                            'span',
                            { className: 'ds-muted' },
                            isCommentLead(lead) ? '无可用链接' : '无原帖链接',
                          ),
                      ),
                    )
                  }),
                ),
              ),
            )
          : h(
              'div',
              { className: 'ds-muted' },
              props.loading ? '载入中…' : keyword ? '没有匹配搜索词的线索。' : '当前筛选条件下暂无线索。',
            ),
    ),
  )
}

function dashValue(value) {
  return value === undefined || value === null ? '—' : String(value)
}

function DashboardView(props) {
  const data = props.data || {}
  const status = data.status || {}
  const funnel = (status.status && status.status.funnel) || status.funnel || {}
  const feedback = funnel.feedback || {}
  const runs = data.runs || []
  const total = Number(funnel.total_leads || 0) || 0
  const kpis = [
    ['总线索', funnel.total_leads],
    ['待审核', funnel.pending_review],
    ['待重判', funnel.needs_rejudge],
    ['已通过', funnel.approved],
    ['待推送', funnel.pending_push],
    ['本地模拟交付', funnel.delivered_cards],
  ]
  const funnelRows = [
    ['待审核', funnel.pending_review || 0],
    ['待重判', funnel.needs_rejudge || 0],
    ['未判定/中止', funnel.unresolved || 0],
    ['自动拒绝', funnel.rejected_auto || 0],
    ['已通过', funnel.approved || 0],
    ['人工拒绝', funnel.rejected_human || 0],
  ]
  const barClasses = {
    待审核: '',
    待重判: 'c-a',
    '未判定/中止': 'c-n',
    自动拒绝: 'c-e',
    已通过: 'c-g',
    人工拒绝: 'c-e',
  }
  const feedbackEntries = [
    ['A 已联系', feedback.A],
    ['B 未联系', feedback.B],
    ['C 不感兴趣', feedback.C],
    ['D 已成单', feedback.D],
    ['待反馈', feedback.pending_feedback],
  ]
  let feedbackTotal = 0
  feedbackEntries.forEach((entry) => {
    if (typeof entry[1] === 'number' && Number.isFinite(entry[1])) feedbackTotal += entry[1]
  })
  const percent = (value, base) => {
    const count = Number(value || 0) || 0
    if (!base || base <= 0) return 0
    return Math.max(0, Math.min(100, Math.round((count / base) * 100)))
  }
  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '数据看板',
      meta: '只读汇总：本机漏斗计数与运行记录；当前仅本地模拟交付，未接入真实外发',
    }),
    h(
      'div',
      { className: 'ds-kpis' },
      kpis.map((entry) =>
        h(
          'div',
          { key: entry[0], className: 'ds-kpi' },
          h('div', { className: 'v' }, dashValue(entry[1])),
          h('div', { className: 'l' }, entry[0]),
        ),
      ),
    ),
    h(
      'div',
      { className: 'an-grid' },
      h(
        'div',
        { className: 'boardcard' },
        h('h3', null, '线索流转分布'),
        funnelRows.map((entry) =>
          h(
            'div',
            { key: entry[0], className: 'brow' },
            h('span', { className: 'bname' }, entry[0]),
            h(
              'span',
              { className: 'bw' },
              h('i', {
                className: barClasses[entry[0]] || '',
                style: { width: percent(entry[1], total) + '%' },
              }),
            ),
            h('span', { className: 'bnum' }, dashValue(entry[1])),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '口径：总线索 = 待审核 + 待重判 + 未判定/中止 + 自动拒绝 + 已通过 + 人工拒绝；待推送为「已通过」中尚未交付的子集。',
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '进度条按总线索占比计算；总线索为 0 时显示 0%。本地模拟交付不在六类分布内。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard' },
        h('h3', null, '本地模拟交付回执'),
        feedbackEntries.map((entry) =>
          h(
            'div',
            { key: entry[0], className: 'brow' },
            h('span', { className: 'bname' }, entry[0]),
            h(
              'span',
              { className: 'bw' },
              h('i', {
                className: entry[0].indexOf('D ') === 0 ? 'c-g' : '',
                style: { width: percent(entry[1], feedbackTotal) + '%' },
              }),
            ),
            h('span', { className: 'bnum' }, dashValue(entry[1])),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '回执口径：A 已联系不计入成交；仅 D 计为成交。回执仅记录本工作区本地模拟交付，不代表真实外发或外部平台数据。',
        ),
      ),
    ),
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '近期运行记录（最多显示 8 条）'),
      runs.length
        ? h(
            'div',
            { className: 'ds-table-wrap' },
            h(
              'table',
              { className: 'ds-table' },
              h(
                'thead',
                null,
                h(
                  'tr',
                  null,
                  h('th', null, '任务目标'),
                  h('th', null, '行业包'),
                  h('th', null, '来源'),
                  h('th', null, '状态'),
                  h('th', null, '页面加载'),
                  h('th', null, '搜到帖子'),
                  h('th', null, '入库线索'),
                  h('th', null, '待审核'),
                ),
              ),
              h(
                'tbody',
                null,
                runs.slice(0, 8).map((run, index) => {
                  const counts = (run && run.counts) || {}
                  const found =
                    counts.observations_total !== undefined
                      ? counts.observations_total
                      : counts.discovered_total
                  return h(
                    'tr',
                    { key: (run && run.run_id) || 'run-' + index },
                    h('td', { className: 'ds-table-summary' }, runGoal(run)),
                    h('td', null, packDisplay(run && run.pack, data.packs || [])),
                    h('td', null, runSourceText(run)),
                    h('td', null, runStatusText(run)),
                    h('td', null, dashValue(counts.loads_used)),
                    h('td', null, dashValue(found)),
                    h('td', null, dashValue(counts.leads_total)),
                    h('td', null, dashValue(counts.pending_review)),
                  )
                }),
              ),
            ),
          )
        : h('div', { className: 'ds-muted' }, '暂无运行记录。'),
    ),
  )
}

function PreferencesPanel(props) {
  const packs = props.packs || []
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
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
    if (!selectedPack || !bound || busy) return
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
    if (!selectedPack || !bound || busy) return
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
    if (!selectedPack || !bound || busy) return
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
    const hasInlinePlaceholder = Boolean(control && control.props && control.props.placeholder)
    return h(
      'div',
      { className: 'ds-field' },
      h('span', { className: 'ds-subtitle' }, field ? field.label : key),
      control,
      field && field.placeholder && !hasInlinePlaceholder
        ? h('span', { className: 'ds-muted' }, field.placeholder)
        : null,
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
              disabled: busy,
            },
            packs.map((item) => {
              const value = item.name + '@' + item.version
              return h('option', { key: value, value }, item.display_name + '（' + value + '）')
            }),
          ),
          h('button', { type: 'button', className: 'btn', disabled: busy || loading, onClick: () => setReloadTick((value) => value + 1) }, '刷新偏好与建议'),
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
              { type: 'button', className: 'btn primary', 'data-primary': 'true', 'data-testid': 'preferences-save', disabled: busy || !bound, onClick: save },
              '保存偏好（显式确认写入）',
            ),
            h(
              'button',
              { type: 'button', className: 'btn', 'data-testid': 'preferences-clear', disabled: busy || !bound, onClick: clear },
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
                      h('span', { className: 'ds-chip' }, applyModeLabel(suggestion.apply_mode)),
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
                className: 'btn',
                'data-testid': 'suggestions-confirm',
                disabled: busy || !bound || !suggestions.length || !Object.keys(selected).some((key) => selected[key]),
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
        props.onDone && props.onDone('已生成本任务/行业包的拒因调词预览（仅预览：不发起抓取、不自动重判或应用偏好；如填写目标且已配置模型，生成检索词会调用模型）')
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
    h(
      'div',
      { className: 'ds-muted', 'data-testid': 'query-plan-model-note' },
      '说明：目标留空时仅生成规则检索词；填写目标且已配置模型时，预览生成检索词会调用模型，但仍不会发起抓取或自动应用建议。',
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
            const histogramCounts = {}
            const histogramOrder = []
            histogramKeys.forEach((key) => {
              const label = rejectCodeLabel(key) || '其他原因'
              if (!(label in histogramCounts)) {
                histogramCounts[label] = 0
                histogramOrder.push(label)
              }
              histogramCounts[label] += Number(rejectHistogram[key] || 0)
            })
            const histogramText = histogramOrder.length
              ? histogramOrder.map((label) => label + '×' + histogramCounts[label]).join('，')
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
                    h('span', null, '拒因 ' + rejectCodeLabel(entry.code) + ' ×' + entry.count),
                    h('span', { className: 'ds-chip' }, tuningActionLabel(entry.action)),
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
  const data = props.data || {}
  const workspace = data.workspace || {}
  const workspaceStorage = workspace.storage || {}
  const storageScopeKey = String(workspaceStorage.mode || '') + '/' + String(workspaceStorage.workspace || '') + '/' + String(workspaceStorage.client || '')
  const scopeKey = props.scopeKey !== undefined ? String(props.scopeKey || '') : storageScopeKey
  const readiness = data.readiness || {}
  const status = data.status || {}
  const risk = readiness.risk || {}
  const riskWalled = riskWallActive(risk)
  const riskResumeAllowed = riskResumable(risk)
  const readinessSources = readiness.sources || []
  const bskSource = readinessSources.find((entry) => entry.id === 'bsk') || {}
  const tikhubSource = readinessSources.find((entry) => entry.id === 'tikhub') || {}
  const tikhubBudget = tikhubSource.budget || {}
  const [testingLlm, setTestingLlm] = React.useState(false)
  const [llmResult, setLlmResult] = React.useState(null)
  const [budgetUsd, setBudgetUsd] = React.useState(budgetDraftFromSource(tikhubSource))
  const resumeInFlightRef = React.useRef ? React.useRef(false) : { current: false }
  const scopeKeyRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  scopeKeyRef.current = scopeKey
  React.useEffect(() => {
    resumeInFlightRef.current = false
    setBudgetUsd(budgetDraftFromSource(tikhubSource))
    setLlmResult(null)
    setTestingLlm(false)
  }, [scopeKey])
  const budgetUsdReady = !(!budgetUsd.trim() || !(Number(budgetUsd.trim()) > 0))
  const copied = (value) => props.setNotice('已复制相对路径：' + value)
  const copyError = (reason) => props.setNotice({ kind: 'error', text: '复制失败：' + reason })
  const testLlm = () => {
    if (testingLlm || props.busy || props.switchingClient) return
    const requestScope = scopeKey
    setTestingLlm(true)
    setLlmResult(null)
    requestJson(API + '/settings/test-llm', { method: 'POST', body: { actor: 'human' } })
      .then((doc) => {
        if (scopeKeyRef.current !== requestScope) return
        setLlmResult(doc)
        props.setNotice({
          kind: doc.ok ? 'info' : 'error',
          text: doc.ok
            ? '真实模型连通检测通过（耗时 ' + String(doc.latency_ms || 0) + ' ms）；未返回密钥或地址'
            : '真实模型连通检测失败：' + llmErrorLabel(doc.error_code || doc.error) + '；未回退样例判官',
        })
      })
      .catch((failure) => {
        if (scopeKeyRef.current !== requestScope) return
        props.setNotice({
          kind: 'error',
          text: '真实模型连通检测失败：' + llmFailureLabel(failure) + '；未回退样例判官',
        })
      })
      .then(() => {
        if (scopeKeyRef.current !== requestScope) return
        setTestingLlm(false)
      })
  }
  const configureTikhub = (enabled) => {
    if (props.busy || props.switchingClient) return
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

  const workspaceName = String(workspaceStorage.workspace || '')
  const clientName = String(workspaceStorage.client || '')
  const identityText =
    workspaceName && clientName && !workspaceName.endsWith('/' + clientName)
      ? workspaceName + ' / ' + clientName
      : workspaceName || clientName || '—'
  const modeRaw = String(workspaceStorage.mode || '')
  const modeText =
    modeRaw === 'self-hosted'
      ? '本机自托管'
      : modeRaw === 'agency'
        ? '代运营多客户'
        : '—'
  const workspaceExports = workspace.exports || []
  const judge = readiness.judge || {}

  const sourceItems = readinessSources.map((source) => {
    const statusText = riskWalled
      ? risk.abnormal
        ? SOURCE_STATUS_LABELS.state_abnormal
        : SOURCE_STATUS_LABELS.risk_wall
      : sourceStatusLabel(source)
    return h(
      'div',
      { key: source.id, className: 'ds-source-item ds-col', 'data-testid': 'source-status-' + source.id },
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
          statusText,
        ),
        h('span', null, source.label),
        h('span', { className: 'ds-muted' }, source.configured ? '已检测到配置项' : '未配置'),
      ),
      source.reason || source.detail
        ? h(
            'details',
            { className: 'ds-more' },
            h('summary', null, '诊断详情'),
            h(
              'div',
              { className: 'ds-debug-block' },
              source.reason ? h('div', null, '诊断原因：' + sourceReasonLabel(source.reason)) : null,
              source.detail ? h('div', null, '诊断详情：' + source.detail) : null,
            ),
          )
        : null,
      source.id === 'bsk' && source.login_guide
        ? h('div', { className: 'ds-muted', 'data-testid': 'bsk-login-guide' }, '登录/隔离指引：' + source.login_guide)
        : null,
      source.id === 'bsk' && source.missing_keys && source.missing_keys.length
        ? h('div', { className: 'ds-warn' }, '缺少配置项：' + source.missing_keys.join('、') + '（仅读取本工作区 secrets.env）')
        : null,
      source.id === 'bsk' && source.limits
        ? h('div', { className: 'ds-muted' }, bskLimitsSummary(source.limits))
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
    )
  })

  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '设置',
      meta: '仅作用于本机当前工作区；密钥、令牌与本机绝对路径不会显示在界面上。',
    }),
    h(
      'div',
      { className: 'ds-settings' },
      h(
        'div',
        { className: 'sgroup' },
        h('h3', null, '连接与工作区'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '连接状态'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h(
              'div',
              { className: 'ds-row' },
              h('span', { className: 'ds-chip ds-chip-ok' }, '已连接'),
              h('span', null, '本机 DeepSale 引擎'),
              h('span', { className: 'ds-muted' }, '仅通过同源本机接口访问当前工作区'),
            ),
          ),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '运行模式'),
          h('div', { className: 'ds-setting-value' }, modeText),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '工作区 / 客户端'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h('div', { 'data-testid': 'settings-identity' }, identityText),
            h('span', { className: 'ds-muted' }, '线索、偏好、导出与来源配额均只作用于当前工作区；切换后页面会重新载入并清空未提交表单。'),
          ),
        ),
      ),
      h(
        'div',
        { className: 'sgroup' },
        h('h3', null, '抓取来源与安全状态'),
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
                      ? '已阻断：' + riskReasonLabel(risk.blocked_reason)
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
            ? h('div', { className: 'ds-error' }, '当前处于熔断状态且暂不可人工解除；按不放行处理。')
            : risk.blocked_reason
              ? h(
                  'div',
                  { className: 'ds-warn' },
                  '当前暂不可启动新一轮抓取，按不放行处理。' +
                    (riskResumeAllowed
                      ? '人工恢复清除熔断墙并重置环境失败计数/冷却，不重置额度或当日计数。'
                      : '请稍后重试，或展开下方诊断详情查看原因。'),
                )
              : h('div', { className: 'ds-muted' }, '当前无熔断；真实判官、BSK 免费只读线与 TikHub 付费线按本工作区配置与限额就绪，未就绪时不会回退样例。'),
        risk.wall_reason || risk.blocked_reason
          ? h(
              'details',
              { className: 'ds-settings-fold' },
              h('summary', null, '风险诊断详情'),
              h(
                'div',
                { className: 'ds-debug-block' },
                risk.wall_reason ? h('div', null, '熔断原因：' + riskReasonLabel(risk.wall_reason)) : null,
                risk.blocked_reason ? h('div', null, '阻断原因：' + riskReasonLabel(risk.blocked_reason)) : null,
              ),
            )
          : null,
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
          { className: 'ds-readiness-list', style: { marginTop: '10px' } },
          sourceItems.length
            ? sourceItems
            : h('div', { className: 'ds-muted' }, '未返回抓取来源就绪信息。'),
          (readiness.sinks || []).map((sink) => {
            const sinkStatus =
              SINK_STATUS_LABELS[sink.status] || (sink.available ? '可用' : '未接入')
            return h(
              'div',
              { key: sink.id, className: 'ds-source-item ds-row' },
              h('span', { className: 'ds-chip ' + (sink.available ? 'ds-chip-ok' : 'ds-chip-warn') }, sink.available ? '可用' : '未接入'),
              h('span', null, sink.label),
              h(
                'span',
                { className: 'ds-muted' },
                sinkStatus +
                  (sink.simulated ? ' · 仅本地模拟，无真实外发' : '') +
                  (sink.configured ? ' · 已检测到配置项' : ' · 未配置'),
              ),
            )
          }),
        ),
      ),
      h(
        'div',
        { className: 'sgroup' },
        h('h3', null, '模型与付费源'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '真实判官（模型连通）'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h(
              'div',
              { className: 'ds-row' },
              h('span', { className: 'ds-chip ' + (judge.available && judge.real_model_ready ? 'ds-chip-ok' : 'ds-chip-warn') }, '真实判官'),
              h('span', null, judge.real_model_ready ? '已配置（OpenAI 兼容）' : '未配置（真实来源不回退样例）'),
            ),
            judge.error_code || judge.detail
              ? h(
                  'details',
                  { className: 'ds-more' },
                  h('summary', null, '模型诊断详情'),
                  h(
                    'div',
                    { className: 'ds-debug-block' },
                    judge.error_code ? h('div', null, '模型配置原因：' + judge.error_code) : null,
                    judge.detail ? h('div', null, String(judge.detail)) : null,
                  ),
                )
              : null,
            h(
              'div',
              { className: 'ds-row' },
              h(
                'button',
                {
                  type: 'button',
                  'data-testid': 'test-llm',
                  disabled: props.busy || props.switchingClient || testingLlm,
                  onClick: testLlm,
                },
                testingLlm ? '检测中…' : '检测模型连通',
              ),
              llmResult
                ? h(
                    'span',
                    { className: 'ds-muted', 'data-testid': 'test-llm-result' },
                    (llmResult.ok ? '连通正常' : '连通失败：' + llmErrorLabel(llmResult.error_code || llmResult.error)) +
                      '（' +
                      String(llmResult.latency_ms || 0) +
                      'ms；不回传密钥/地址/原文）',
                  )
                : null,
            ),
          ),
        ),
        h(
          'div',
          { className: 'ds-source-item', 'data-testid': 'tikhub-controls', style: { marginTop: '10px' } },
          h('div', { className: 'ds-subtitle' }, 'TikHub 付费源开关与预算（人类显式操作）'),
          h(
            'div',
            { className: 'ds-row', style: { marginTop: '8px' } },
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
                disabled: props.busy || props.switchingClient || !budgetUsdReady,
                onClick: () => configureTikhub(true),
              },
              '开闸并设置预算',
            ),
            h(
              'button',
              {
                type: 'button',
                'data-testid': 'tikhub-close',
                disabled: props.busy || props.switchingClient || !tikhubSource.enabled,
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
            '默认锁闭零请求。仅在本工作区经人工显式确认、凭据与正数预算共同满足后才会请求；开闸/关闸本身不发起任何网络请求，样例源不受影响。当前状态：' +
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
      ),
      h(
        'div',
        { className: 'sgroup' },
        h('h3', null, '本机数据与导出历史'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '本机数据'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h(
              'div',
              { className: 'ds-row', 'data-testid': 'local-data-summary' },
              h('span', null, '数据库大小 ' + formatBytes(workspace.storage && workspace.storage.db_size_bytes)),
              h('span', { className: 'ds-muted' }, '导出历史 ' + workspaceExports.length + ' 条'),
            ),
            h('span', { className: 'ds-muted' }, '此处仅显示导出相对路径，不显示本机绝对路径。导出文件位于当前工作区的 exports 目录。'),
          ),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '导出历史'),
          h(
            'div',
            { className: 'ds-setting-value' },
            workspaceExports.length
              ? h(
                  'div',
                  { className: 'ds-exports' },
                  workspaceExports.map((entry) => {
                    const relativePath = String(entry.relative_path || '')
                    const kindLabel =
                      entry.kind === 'csv'
                        ? 'CSV 表格'
                        : entry.kind === 'html'
                          ? 'HTML 报告'
                          : '导出文件'
                    return h(
                      'div',
                      { key: entry.export_id || relativePath, className: 'ds-export-row' },
                      h(
                        'div',
                        { className: 'ds-row' },
                        h('span', { className: 'ds-chip' }, kindLabel),
                        h('span', { className: 'ds-mono' }, relativePath),
                        h(
                          'span',
                          { className: 'ds-muted' },
                          String(entry.item_count === undefined || entry.item_count === null ? 0 : entry.item_count) +
                            ' 条 · ' +
                            formatBytes(entry.size_bytes),
                        ),
                      ),
                      h(
                        'div',
                        { className: 'ds-row' },
                        h('span', { className: 'ds-muted' }, '导出时间 ' + formatAge(entry.exported_at)),
                        h(CopyButton, {
                          value: relativePath,
                          label: '复制相对路径',
                          busy: props.busy,
                          onCopied: copied,
                          onCopyError: copyError,
                        }),
                      ),
                    )
                  }),
                )
              : h('div', { className: 'ds-muted' }, '暂无导出记录。可在「线索库」导出 CSV / HTML。'),
          ),
        ),
      ),
      h(
        'div',
        { className: 'sgroup' },
        h('h3', null, '行业包与客户偏好'),
        h(PreferencesPanel, {
          packs: data.packs || [],
          selectedPackKey: props.selectedPackKey,
          onSelectPackKey: props.onSelectPackKey,
          scopeKey: props.scopeKey !== undefined ? String(props.scopeKey || '') : scopeKey,
          expectedWorkspace: workspaceStorage.workspace || '',
          expectedClient: workspaceStorage.client || '',
          busy: props.busy,
          switchingClient: Boolean(props.switchingClient),
          nonce: props.nonce,
          act: props.act,
          setNotice: props.setNotice,
        }),
      ),
      h(
        'details',
        { className: 'ds-settings-fold' },
        h('summary', null, '关键词调词与拒因对账（高级；仅人工确认生效）'),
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
      ),
    ),
  )
}

function AnchorIcon(props) {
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
    h('circle', { cx: 12, cy: 5, r: 2.4 }),
    h('path', { d: 'M12 7.4V21' }),
    h('path', { d: 'M7.2 10.5H16.8' }),
    h('path', { d: 'M4.5 14.2c0 4.2 3.4 6.8 7.5 6.8s7.5-2.6 7.5-6.8' }),
  )
}

const NAV_ICON_PATHS = {
  tasks: 'M4 6h8M4 12h8M4 18h8M15.4 6.6l1.8 1.8 3.4-3.6M15.4 17.2l1.8 1.8 3.4-3.6',
  review: 'M6 4a2.1 2.1 0 100 4.2A2.1 2.1 0 006 4zM18 16a2.1 2.1 0 100 4.2A2.1 2.1 0 0018 16zM8.1 6h3.4a3 3 0 013 3v6a3 3 0 003 3',
  leads: 'M12 3c3.9 0 7 1.2 7 2.6S15.9 8.2 12 8.2 5 7 5 5.6 8.1 3 12 3zM5 5.6v6.2c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6V5.6M5 11.8V18c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6v-6.2',
  dashboard: 'M4 20h16M6.5 11h3.2v6H6.5zM12 6.5h3.2V17H12zM17.5 14h3.2v3h-3.2z',
  insights: 'M4 8h9M17.5 8H20M4 16h3M11.5 16H20M15 5.9a2.1 2.1 0 100 4.2 2.1 2.1 0 000-4.2zM9 13.9a2.1 2.1 0 100 4.2 2.1 2.1 0 000-4.2z',
}

function NavIcon(props) {
  return h(
    'svg',
    {
      width: 16,
      height: 16,
      viewBox: '0 0 24 24',
      fill: 'none',
      stroke: 'currentColor',
      strokeWidth: 1.6,
      strokeLinecap: 'round',
      strokeLinejoin: 'round',
      'aria-hidden': 'true',
    },
    h('path', { d: NAV_ICON_PATHS[props.name] || NAV_ICON_PATHS.tasks }),
  )
}

function NavRail(props) {
  return h(
    'nav',
    { className: 'ds-nav', 'aria-label': '深潜销售导航' },
    h(
      'div',
      { className: 'ds-brand' },
      h(AnchorIcon, { size: 18 }),
      h('span', { className: 'ds-brand-name' }, '深潜销售'),
      h(
        'button',
        {
          type: 'button',
          className: 'ds-nav-refresh',
          'data-testid': 'refresh-all',
          disabled: props.busy || props.loading,
          title: '刷新全部数据',
          'aria-label': '刷新全部数据',
          onClick: props.onClick,
        },
        '⟳',
      ),
    ),
    VIEWS.map((entry) => {
      const active = props.view === entry.id
      return h(
        'button',
        {
          key: entry.id,
          type: 'button',
          className: 'ds-nav-item' + (active ? ' on' : ''),
          'data-testid': 'tab-' + entry.id,
          'aria-current': active ? 'page' : undefined,
          onClick: () => props.onChange(entry.id),
        },
        h('span', null, h(NavIcon, { name: entry.id }), h('span', { className: 'ds-nav-label' }, entry.label)),
        entry.id === 'review' && props.pendingBadge
          ? h('span', { className: 'badge' }, String(props.pendingBadge))
          : null,
      )
    }),
    h(
      'div',
      { className: 'ds-nav-foot' },
      h(
        'div',
        { className: 'ds-eng' },
        h('span', { className: 'ds-dot' + (props.connected ? ' on' : '') }),
        h('span', null, props.connected ? '已连接本机引擎' : props.loading ? '连接中…' : '引擎未连接'),
      ),
      props.identityText
        ? h('div', { className: 'ds-nav-scope', title: '当前工作区' }, props.identityText)
        : null,
    ),
  )
}

function DeepSalePanel() {
  const [data, setData] = React.useState(null)
  const [loading, setLoading] = React.useState(true)
  const [busy, setBusy] = React.useState(false)
  const [error, setError] = React.useState(null)
  const [notice, setNotice] = React.useState(null)
  const [view, setView] = React.useState('tasks')
  const [reviewTaskFilter, setReviewTaskFilter] = React.useState('')
  const [nonce, setNonce] = React.useState(0)
  const [packSelection, setPackSelection] = React.useState({ key: '', source: '' })
  const [switchingClient, setSwitchingClient] = React.useState(false)
  const [openLead, setOpenLead] = React.useState(null)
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
          setData(null)
          setOpenLead(null)
          setNotice(null)
          setError('工作区/客户端响应不一致，已拒绝显示旧缓存；请重试刷新。')
          return
        }
        const previousScope = activeScopeRef.current
        const scopeChanged = Boolean(previousScope) && Boolean(nextScope) && nextScope !== previousScope
        if (scopeChanged) {
          setOpenLead(null)
          setReviewTaskFilter('')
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
        setData(null)
        setOpenLead(null)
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
      if (actInFlightRef.current || switchingClient) return Promise.resolve(null)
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
          return refresh().then(() => true)
        })
        .catch((failure) => {
          if (actSeqRef.current !== seq) return null
          if (requestScope !== activeScopeRef.current) return null
          setNotice({ kind: 'error', text: '操作失败：' + errorText(failure) })
          return refresh()
            .catch(() => {})
            .then(() => null)
        })
        .then((applied) => {
          if (actSeqRef.current !== seq) return null
          actInFlightRef.current = false
          setBusy(false)
          return applied === true ? true : null
        })
    },
    [refresh, switchingClient],
  )

  const reviewLead = (lead, decision, reasonCode, reasonText) => {
    if (busy || switchingClient || !lead) return Promise.resolve(null)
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
    return act(
      () =>
        requestJson(API + '/leads/' + encodeURIComponent(lead.lead_code) + '/review', {
          method: 'POST',
          body,
        }),
      () => {
        setOpenLead(null)
        return decision === 'pass'
          ? '已通过：仅记录审核结论，进入待推送（未创建外发授权）'
          : '已拒绝并记录人工拒因（仅本工作区审核记录，不会发生任何外发）'
      },
    )
  }

  const switchView = (next) => {
    setReviewTaskFilter('')
    setView(next)
    refresh()
  }

  const openReviewForTask = (taskId) => {
    setReviewTaskFilter(String(taskId || ''))
    setView('review')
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
  const effectiveBusy = busy || switchingClient
  const connected = Boolean(data) && !error
  const workspaceText =
    identity && identity.workspace
      ? String(identity.workspace)
      : data && data.workspace && data.workspace.storage && data.workspace.storage.workspace
        ? String(data.workspace.storage.workspace)
        : ''
  const clientText = identity && identity.client ? String(identity.client) : ''
  const identityText = workspaceText
    ? clientText && !workspaceText.endsWith('/' + clientText)
      ? workspaceText + ' / ' + clientText
      : workspaceText
    : clientText
  const selectedPackEntry =
    data && data.packs
      ? data.packs.find((item) => packKeyOf(item) === selectedPackKey) || null
      : null
  const selectedPackDisplay = selectedPackEntry
    ? String(selectedPackEntry.display_name || selectedPackEntry.name)
    : selectedPackKey
  const packSelectionHint =
    data && selectedPackKey
      ? packSelection.source === 'fallback'
        ? '本工作区无有效历史任务包，已明确回退到首个可用行业包：' + selectedPackDisplay
        : packSelection.source === 'recent'
          ? '已按本工作区最近有效任务包选中：' + selectedPackDisplay
          : '当前手动选择行业包：' + selectedPackDisplay
      : ''
  const funnel = (identity && identity.status && identity.status.funnel) || {}
  return h(
    'div',
    { id: STYLE_ID, 'data-testid': 'deepsale-root' },
    h('style', null, STYLE),
    h(
      'div',
      { className: 'ds-app' },
      h(NavRail, {
        view,
        onChange: switchView,
        connected,
        loading,
        busy,
        identityText,
        pendingBadge: Number(funnel.pending_review || 0) || 0,
        onClick: refreshAll,
      }),
      h(
        'main',
        { className: 'ds-main', 'data-testid': 'ds-main' },
        error
          ? h('div', { className: 'ds-error' }, 'DeepSale 引擎查询失败：' + error + '\n不会显示旧缓存，也不会假装成功。')
          : null,
        notice ? h('div', { className: noticeClass(notice), 'data-testid': 'notice' }, noticeText(notice)) : null,
        !data && loading ? h('div', { className: 'ds-card ds-muted' }, '载入本机工作区数据…') : null,
        !data && !loading && !error ? h('div', { className: 'ds-muted' }, '尚未取得本实例身份。') : null,
        packSelectionHint
          ? h('div', { className: 'ds-muted', 'data-testid': 'selected-pack-hint' }, packSelectionHint)
          : null,
        data
          ? h(
              'div',
              { className: 'ds-col', 'data-testid': 'view-' + view },
              view === 'tasks'
                ? h(TasksView, {
                    key: activeScopeKey,
                    data,
                    busy: effectiveBusy,
                    act,
                    loading,
                    nonce,
                    setNotice,
                    selectedPackKey,
                    onSelectPackKey: setSelectedPackKey,
                    scopeKey: activeScopeKey,
                    switchingClient,
                    onOpenReview: openReviewForTask,
                  })
                : view === 'review'
                  ? h(ReviewView, {
                      key: activeScopeKey,
                      data,
                      busy: effectiveBusy,
                      switchingClient,
                      scopeKey: activeScopeKey,
                      act,
                      loading,
                      taskFilter: reviewTaskFilter,
                      onClearTaskFilter: () => setReviewTaskFilter(''),
                      onOpenLead: (lead) => setOpenLead(lead),
                    })
                  : view === 'leads'
                    ? h(LeadsView, {
                        key: activeScopeKey,
                        data,
                        busy: effectiveBusy,
                        switchingClient,
                        act,
                        loading,
                        nonce,
                        setNotice,
                        scopeKey: activeScopeKey,
                        onOpenLead: (lead) => setOpenLead(lead),
                      })
                    : view === 'dashboard'
                      ? h(DashboardView, {
                          key: activeScopeKey,
                          data,
                        })
                      : h(InsightsView, {
                          key: activeScopeKey,
                          data,
                          busy: effectiveBusy,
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
      ),
      data && openLead
        ? h(LeadDrawer, {
            key: activeScopeKey + ':' + String(openLead.lead_code || ''),
            lead: openLead,
            packs: data.packs || [],
            busy: effectiveBusy,
            switchingClient,
            onClose: () => setOpenLead(null),
            onReview: reviewLead,
            onGotoTuning: (lead) => {
              setOpenLead(null)
              gotoInsights(lead)
            },
          })
        : null,
    ),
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
  ReviewView,
  LeadDrawer,
  PushCard,
  PushView,
  LeadsView,
  DashboardView,
  QueryPlanPanel,
  PreferencesPanel,
  InsightsView,
  formatBytes,
  PANEL_ID,
  VIEWS,
  DELIVERY_STATUS_LABELS,
  STAGE_LABELS,
  SOURCE_LABELS,
  SOURCE_STATUS_LABELS,
  sourceStatusLabel,
  sourceReasonLabel,
  riskReasonLabel,
  llmErrorLabel,
  llmFailureLabel,
  errorText,
  runErrorLabel,
  defaultRunSource,
  budgetDraftFromSource,
  rejectCodeLabel,
  rejectReasonLabel,
  tuningActionLabel,
  applyModeLabel,
  riskWallActive,
}
return module.exports}})
