/**
 * The read-only chat command: /deepsale-status.
 *
 * It asks this workspace's own engine through ``ops.status()`` — the same call
 * and the same identity proof the sidebar uses — and renders the answer as
 * text. It never reads a spreadsheet, never asks a model, and never answers from
 * a cache: when the engine is down or the peer that answers is a different
 * instance, the command reports an error instead of a stale success.
 */

import * as ops from './ops.js'

export const COMMAND_NAME = 'deepsale-status'
export const COMMAND_DESCRIPTION =
  '查询当前工作区 DeepSale 本地状态与漏斗（只读，不依赖外部表）'

/** Track whether this apply pass actually registered the command. */
const registrations = new WeakMap()

function snippet(text, limit = 46) {
  const flat = String(text || '')
    .replace(/\s+/g, ' ')
    .trim()
  if (flat.length <= limit) return flat
  return flat.slice(0, limit - 1) + '…'
}

function counters(funnel) {
  const feedback = funnel.feedback || {}
  return [
    '待审核 ' + funnel.pending_review,
    '已通过待推送 ' + funnel.pending_push,
    '外发任务 ' + funnel.pending_delivery_tasks,
    '已发卡 ' + funnel.delivered_cards,
    '待重判 ' + funnel.needs_rejudge,
    '已通过 ' + funnel.approved,
    '反馈 A 已联系 ' + feedback.contacted + ' / D 已成单 ' + feedback.deal,
  ].join(' · ')
}

function decisionLabel(lead) {
  if (lead.decision && lead.decision.decision) {
    return lead.decision.decision === 'pass'
      ? '已通过（' + (lead.decision.scope || 'review_only') + '）'
      : '已拒绝'
  }
  if (lead.state === 'pending_review') return '待审核'
  if (lead.state === 'needs_rejudge') return '待重判' + (lead.error_code ? '（' + lead.error_code + '）' : '')
  if (lead.state === 'rejected_auto') return '已自动拒绝'
  return lead.state
}

/**
 * Render one status answer as the text a chat command returns.
 * @param {object} body the engine's /api/v1/status body
 * @returns {string}
 */
export function renderStatus(body) {
  const identity = body.status ? body.status : body
  const funnel = identity.funnel || {}
  const batches = identity.batches || []
  const leads = identity.recent_leads || []
  const latest = batches.length ? batches[batches.length - 1] : null
  const lines = []
  lines.push(
    'DeepSale 本地状态 · ' + String(identity.mode) + '/' + String(identity.client) + ' · 工作区 ' + String(identity.workspace),
  )
  lines.push('实例 ' + String(body.instance_id) + '（已通过挑战校验，只查本地 SQLite）')
  lines.push(
    '最新批次 ' + (latest ? latest.batch_id + '（观察 ' + latest.observations + '，线索 ' + latest.leads_touched + '）' : '无'),
  )
  lines.push('漏斗 ' + counters(funnel))
  if (leads.length) {
    for (const lead of leads.slice(0, 6)) {
      lines.push(
        '· ' + lead.lead_code + ' [' + lead.platform + '/' + lead.object_type + '] ' + decisionLabel(lead) +
          ' — ' + snippet(lead.text),
      )
    }
    if (leads.length > 6) lines.push('· 其余 ' + (leads.length - 6) + ' 条请在侧栏查看')
  } else {
    lines.push('· 暂无线索，可在侧栏点击「起批（样例任务）」开始')
  }
  return lines.join('\n')
}

/**
 * The handler the registry calls. It returns a direct UI result, never a model
 * turn, and an explicit error when the engine cannot be verified.
 * @returns {Promise<{kind: 'success'|'error', text: string}>}
 */
export async function statusHandler() {
  let answer
  try {
    answer = await ops.status()
  } catch (error) {
    return { kind: 'error', text: 'DeepSale 本地引擎调用失败：' + String((error && error.message) || error) }
  }
  if (!answer.ok) {
    return {
      kind: 'error',
      text:
        'DeepSale 本地引擎不可用（' + answer.code + '，HTTP ' + answer.status + '）：' +
        (answer.detail || '请确认隔离工作区的 service.json 与 instance.token，且引擎已在运行。'),
    }
  }
  const funnel = (answer.body.status || {}).funnel || {}
  if (funnel.total_leads === undefined) {
    return { kind: 'error', text: 'DeepSale 引擎返回的体不是状态文档，未作任何推断。' }
  }
  return { kind: 'success', text: renderStatus(answer.body) }
}

/**
 * Register the read-only command on the host command registry.
 * @param {object} ctx a Cordis context that may provide ``commands``
 * @returns {(() => void) | null} disposer; null when this context has no registry
 */
export function registerCommand(ctx) {
  if (!ctx || !ctx.commands || typeof ctx.commands.register !== 'function') {
    return null
  }
  if (registrations.has(ctx)) return registrations.get(ctx)
  const dispose = ctx.commands.register({
    name: COMMAND_NAME,
    description: COMMAND_DESCRIPTION,
    handler: statusHandler,
  })
  const disposer = typeof dispose === 'function' ? dispose : () => {}
  registrations.set(ctx, disposer)
  return disposer
}

export { ops }
