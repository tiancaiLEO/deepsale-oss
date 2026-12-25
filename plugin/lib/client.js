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
  not_implemented: '当前版本未接入',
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

const FOLLOW_BADGE_LABELS = {
  pending: '待反馈',
  A: 'A 已联系',
  B: 'B 未联系',
  C: 'C 不感兴趣',
  D: 'D 已成单',
}

function feedbackFollowBadge(feedback) {
  const entry = feedback && typeof feedback === 'object' ? feedback : null
  if (!entry) return { code: 'pending', label: FOLLOW_BADGE_LABELS.pending, tone: 'warn' }
  const reply = String(entry.reply || '').trim().toUpperCase()
  const state = String(entry.state || '').trim()
  const code = FOLLOW_BADGE_LABELS[reply]
    ? reply
    : FEEDBACK_STATE_TO_CODE[state] || ''
  if (!code) return { code: 'pending', label: FOLLOW_BADGE_LABELS.pending, tone: 'warn' }
  const tone = code === 'D' ? 'ok' : code === 'C' ? 'err' : code === 'A' ? 'acc' : ''
  return { code, label: FOLLOW_BADGE_LABELS[code], tone }
}

function feedbackNoticeText(letter, doc) {
  const state = doc && doc.feedback && typeof doc.feedback === 'object' ? doc.feedback.state : ''
  const label = feedbackLabel({ reply: letter, state }) || FEEDBACK_LABELS[letter] || String(letter || '')
  let text = '已登记回执 ' + label + '；A 不计入成交，仅 D 计为成交。'
  const sync = doc && doc.card_sync && typeof doc.card_sync === 'object' ? doc.card_sync : null
  if (sync && sync.degraded) {
    text += ' 本地状态已更新；飞书卡片超过主动更新时效已自动降级留痕'
  } else if (sync && sync.synced) {
    text += ' 飞书卡片已同步更新。'
  }
  return text
}

function deliveryChannelLabel(target, record) {
  const raw = target === undefined || target === null ? '' : String(target).trim()
  const entry = record && typeof record === 'object' ? record : {}
  if (raw === 'feishu_im') {
    const chatType = String(entry.chat_type || entry.chatType || '').trim().toLowerCase()
    if (chatType === 'p2p') return '飞书单聊'
    if (chatType === 'group') return '飞书群聊'
    return '飞书通道'
  }
  if (raw === 'wecom_webhook') return '企业微信群机器人'
  if (raw === 'wecom_app') return '企业微信自建应用'
  if (raw === 'simulated_local' || raw === 'simulated_im_card') return '本地模拟通道'
  const fallback = String(entry.target_label || '').trim()
  return fallback || '未记录通道'
}

function pushSentSuccessMessage(channelLabel, suffix) {
  const label = String(channelLabel || '').trim() || '执行反馈卡'
  const sentence = /执行反馈卡/.test(label)
    ? '已通过' + label + '发送'
    : '已通过' + label + '发送执行反馈卡'
  return sentence + (suffix || '，请以平台回执为准；可在「已推送」查看多阶段跟进状态')
}

const SCHEDULE_STATUS_LABELS = {
  completed: '已完成',
  ok: '已完成',
  failed: '运行失败',
  stopped: '已停止',
  running: '运行中',
  skipped_busy: '已有运行中批次，本次跳过',
  skipped_risk_wall: '风控熔断已暂停',
  risk_wall: '风控熔断已暂停',
  skipped_cooldown: '冷却中，本次跳过',
  cooldown: '冷却中，本次跳过',
  skipped_paid_source_closed: '付费源未开闸，本次跳过',
  paid_source_not_enabled: '付费源未开闸，本次跳过',
  missed_while_offline: '离线期间错过，已按规则不补跑',
}

function scheduleStatusLabel(status) {
  const key = status === undefined || status === null ? '' : String(status).trim()
  if (!key) return '尚未运行'
  return SCHEDULE_STATUS_LABELS[key] || '状态已更新'
}

const SCHEDULE_CADENCE_LABELS = {
  every_1h: '每 1 小时',
  every_2h: '每 2 小时',
  daily: '每日',
  once: '仅一次',
}

function scheduleCadenceLabel(rule) {
  const item = rule && typeof rule === 'object' ? rule : {}
  const kind = String(item.schedule_type || item.type || '').trim()
  const label = SCHEDULE_CADENCE_LABELS[kind] || '周期未明'
  if (kind === 'daily') return label + ' ' + (item.time ? String(item.time) : '—')
  if (kind === 'once') return label + (item.run_at ? ' · ' + formatAge(item.run_at) : '')
  return label
}

const SAFE_SINK_CODE_RE = /^(?:feishu|wecom)_[a-z0-9_]+$/i

function isSafeSinkCode(value) {
  const raw = typeof value === 'string' ? value.trim() : ''
  if (!raw) return false
  if (Object.prototype.hasOwnProperty.call(ERROR_LABELS, raw)) return true
  return SAFE_SINK_CODE_RE.test(raw)
}

function sinkFailureLabel(failure) {
  if (!failure || typeof failure !== 'object') return '操作未完成，请稍后重试'
  const code = String(failure.code || failure.error || '').trim()
  const detail = String(failure.detail || failure.last_error || failure.reason || '').trim()
  const candidates = [detail, code].filter(Boolean)
  for (const raw of candidates) {
    if (Object.prototype.hasOwnProperty.call(ERROR_LABELS, raw)) return ERROR_LABELS[raw]
    if (raw === 'wecom_ip_not_trusted') {
      return '企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试'
    }
    const wecomErrcode = raw.match(/^wecom_errcode_(\d+)$/i)
    if (wecomErrcode) {
      const errcode = wecomErrcode[1]
      if (errcode === '60020') {
        return '企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试'
      }
      return '企业微信接口拒绝请求（业务码 ' + errcode + '）；请检查应用配置、可信 IP、接收人范围与接口权限'
    }
    if (/^wecom_api_rejected/i.test(raw)) {
      return ERROR_LABELS.wecom_api_rejected
    }
    if (/^wecom_token_(redirect_forbidden|invalid_response|invalid_json)$/i.test(raw)) {
      return '企业微信应用令牌接口返回异常，请稍后重试'
    }
    if (/^wecom_token_http_(\d+)$/i.test(raw)) {
      return '企业微信应用令牌接口请求失败（HTTP ' + raw.replace(/^wecom_token_http_/i, '') + '）；请检查本机网络后重试'
    }
    if (/^wecom_send_timeout$/i.test(raw)) return ERROR_LABELS.wecom_timeout
    if (/^wecom_send_transport_failed$/i.test(raw)) return ERROR_LABELS.wecom_transport_failed
    if (/^wecom_send_/i.test(raw)) {
      return ERROR_LABELS.wecom_send_failed
    }
    if (/^wecom_token_/i.test(raw)) {
      return ERROR_LABELS.wecom_token_failed
    }
    if (/^wecom_webhook_/i.test(raw)) {
      if (/timeout/i.test(raw)) return '企业微信群机器人 Webhook 请求超时，请稍后重试'
      if (/transport_failed/i.test(raw)) return ERROR_LABELS.wecom_transport_failed
      return '企业微信群机器人 Webhook 请求失败，请检查 Webhook 地址是否有效及机器人是否仍在群内'
    }
    if (/^wecom_http_(\d+)$/i.test(raw)) {
      return '企业微信接口网络请求失败（HTTP ' + raw.replace(/^wecom_http_/i, '') + '）；请检查本机网络后重试'
    }
    if (/^wecom_timeout$/i.test(raw)) return ERROR_LABELS.wecom_timeout
    if (/^wecom_transport_failed$/i.test(raw)) return ERROR_LABELS.wecom_transport_failed
    if (raw === 'wecom_test_failed') {
      return '企业微信测试消息发送失败，请检查应用配置、企业可信 IP 与接收人范围'
    }
    if (/^feishu_token_rejected/i.test(raw)) return ERROR_LABELS.feishu_token_rejected
    if (/^feishu_api_rejected/i.test(raw)) return ERROR_LABELS.feishu_api_rejected
    if (/^feishu_token_(redirect_forbidden|invalid_response|invalid_json)$/i.test(raw)) {
      return '飞书应用令牌接口返回异常，请稍后重试'
    }
    if (/^feishu_token_http_(\d+)$/i.test(raw)) {
      return '飞书应用令牌接口请求失败（HTTP ' + raw.replace(/^feishu_token_http_/i, '') + '）；请检查本机网络后重试'
    }
    if (/^feishu_send_timeout$/i.test(raw)) return ERROR_LABELS.feishu_timeout
    if (/^feishu_send_transport_failed$/i.test(raw)) return ERROR_LABELS.feishu_transport_failed
    if (/^feishu_send_/i.test(raw)) {
      return '飞书推送请求失败，请检查本机网络与飞书应用配置后重试'
    }
    if (/^feishu_timeout$/i.test(raw)) return ERROR_LABELS.feishu_timeout
    if (/^feishu_transport_failed$/i.test(raw)) return ERROR_LABELS.feishu_transport_failed
    if (/^feishu_ws_/i.test(raw)) {
      return ERROR_LABELS.feishu_ws_failed
    }
    if (/^feishu_code_(\d+)$/i.test(raw)) {
      return '飞书接口拒绝发送（业务码 ' + raw.replace(/^feishu_code_/i, '') + '）；请检查应用权限与会话绑定'
    }
    if (/^feishu_token_code_(\d+)$/i.test(raw)) {
      return '飞书应用鉴权被拒绝（业务码 ' + raw.replace(/^feishu_token_code_/i, '') + '）；请检查 App ID 与 App Secret'
    }
    if (/^feishu_http_(\d+)$/i.test(raw)) {
      return '飞书接口网络请求失败（HTTP ' + raw.replace(/^feishu_http_/i, '') + '）'
    }
    if (/timeout/i.test(raw)) return '通道请求超时，请稍后重试'
    if (/transport_failed/i.test(raw)) return '通道网络连接失败，请检查本机网络后重试'
    if (/^http_(\d+)$/i.test(raw)) return '通道接口请求失败（HTTP ' + raw.replace(/^http_/i, '') + '）'
  }
  if (detail && /^(?:feishu|wecom)_/i.test(detail)) {
    return /^wecom_/i.test(detail)
      ? '企业微信通道请求失败，请检查通道配置与网络后重试'
      : '飞书通道请求失败，请检查通道配置与网络后重试'
  }
  if (code) return errorLabelForCode(code)
  if (detail) return '操作未完成：请检查通道配置与网络后重试'
  return '操作未完成，请稍后重试'
}

const FEEDBACK_STATE_TO_CODE = {
  contacted: 'A',
  not_contacted: 'B',
  not_interested: 'C',
  deal: 'D',
}

// One delivery item carries the latest feedback record, not a feedback_code.
// Normalise it to A/B/C/D once so every view counts the same real field.
function deliveryFeedbackCode(item) {
  if (!item || typeof item !== 'object') return ''
  const feedback = item.feedback
  if (feedback && typeof feedback === 'object') {
    const reply = String(feedback.reply || '').trim().toUpperCase()
    if (reply) return reply
    const state = String(feedback.state || '').trim()
    if (state && FEEDBACK_STATE_TO_CODE[state]) return FEEDBACK_STATE_TO_CODE[state]
  }
  const direct = String(item.feedback_code || '').trim().toUpperCase()
  return direct
}

function deliveryPackOf(item, runs) {
  const list = Array.isArray(runs) ? runs : []
  const taskId = String((item && item.task_id) || '')
  for (const run of list) {
    if (!run || typeof run !== 'object') continue
    if (taskId && String(run.task_id || '') !== taskId) continue
    const pack = run.pack
    if (pack && typeof pack === 'object' && pack.name) {
      return { name: String(pack.name), version: pack.version ? String(pack.version) : '' }
    }
    if (typeof pack === 'string' && pack) {
      const parts = pack.split('@')
      return { name: parts[0] || '', version: parts[1] || '' }
    }
  }
  return null
}

// Turn a /deliveries item into the same lead shape the drawer and archive rows
// already understand, so an archived feedback lead (B/C/D) opens the real drawer
// without inventing fields the backend did not return.
function deliveryItemToLead(item, runs) {
  if (!item || typeof item !== 'object') return null
  const feedbackCode = deliveryFeedbackCode(item)
  const itemPack =
    item.pack && typeof item.pack === 'object' && item.pack.name
      ? { name: String(item.pack.name), version: item.pack.version ? String(item.pack.version) : '' }
      : item.pack_name
        ? { name: String(item.pack_name), version: item.pack_version ? String(item.pack_version) : '' }
        : null
  const pack = itemPack || deliveryPackOf(item, runs)
  return {
    lead_id: item.lead_id,
    lead_code: item.lead_code,
    task_id: item.task_id,
    object_key: item.object_key,
    platform: item.platform,
    object_type: item.object_type,
    stable_source_id: item.stable_source_id,
    parent_stable_source_id: item.parent_stable_source_id,
    author_display: item.author_display,
    title: item.title || '',
    summary: item.summary || '',
    analysis: item.analysis && typeof item.analysis === 'object' ? item.analysis : {},
    extended: item.extended && typeof item.extended === 'object' ? item.extended : {},
    claims: item.claims && typeof item.claims === 'object' ? item.claims : {},
    text: item.text || item.quote || '',
    quote: item.quote || '',
    source_url: item.source_url,
    parent_source_url: item.parent_source_url,
    comment_locator: item.comment_locator,
    content_revision: item.content_revision,
    created_at: item.created_at || item.delivered_at || '',
    state: 'approved',
    decision_actor: 'human',
    delivery_count: item.status === 'delivered' ? 1 : 0,
    delivery_refs: item.delivery_ref ? [item.delivery_ref] : [],
    feedback_code: feedbackCode || null,
    feedback_state: (item.feedback && item.feedback.state) || null,
    goal_state: 'archived',
    pack,
    pack_name: pack ? pack.name : '',
    pack_version: pack ? pack.version : '',
    delivery_item: item,
  }
}

// 当前 live 预览引擎（主工作树）的 GET /deliveries 可能不带 title/summary/analysis/pack 等展示字段。
// 前端只读合并同作用域 GET /leads?state=approved 的同一 lead_code 真值，补齐展示字段；
// 严格禁止用原文全文 text 冒充标题或摘要（标题缺省「（无标题）」，摘要只用 analysis/evidence/summary）。
function indexLeadsByCode(leads) {
  const byCode = {}
  ;(leads || []).forEach((lead) => {
    if (!lead || typeof lead !== 'object') return
    const code = String(lead.lead_code || '')
    if (code) byCode[code] = lead
  })
  return byCode
}

function deliveryTruthText(value) {
  return typeof value === 'string' ? value : ''
}

function enrichDeliveryItem(item, byCode) {
  if (!item || typeof item !== 'object') return item
  const lead = (byCode && byCode[String(item.lead_code || '')]) || null
  if (!lead || typeof lead !== 'object') return item
  const pick = (first, second) => (first !== undefined && first !== null && first !== '' ? first : second)
  const leadAnalysis = lead.analysis && typeof lead.analysis === 'object' ? lead.analysis : {}
  const itemAnalysis = item.analysis && typeof item.analysis === 'object' ? item.analysis : {}
  const leadExtended = lead.extended && typeof lead.extended === 'object' ? lead.extended : {}
  const itemExtended = item.extended && typeof item.extended === 'object' ? item.extended : {}
  const leadClaims = lead.claims && typeof lead.claims === 'object' ? lead.claims : {}
  const itemClaims = item.claims && typeof item.claims === 'object' ? item.claims : {}
  const mergedAnalysis = Object.assign({}, leadAnalysis, itemAnalysis)
  const mergedExtended = Object.keys(itemExtended).length
    ? Object.assign({}, leadExtended, itemExtended)
    : leadExtended
  const mergedClaims = Object.keys(itemClaims).length ? Object.assign({}, leadClaims, itemClaims) : leadClaims
  const pack =
    item.pack && typeof item.pack === 'object' && item.pack.name
      ? item.pack
      : lead.pack && typeof lead.pack === 'object' && lead.pack.name
        ? lead.pack
        : null
  const title = pick(deliveryTruthText(item.title), pick(deliveryTruthText(lead.title), deliveryTruthText(leadExtended.title)))
  return Object.assign({}, item, {
    title: title,
    summary: pick(deliveryTruthText(item.summary), ''),
    analysis: mergedAnalysis,
    extended: mergedExtended,
    claims: mergedClaims,
    text: pick(deliveryTruthText(item.text), deliveryTruthText(lead.text)),
    quote: pick(deliveryTruthText(item.quote), deliveryTruthText(lead.quote)),
    author_display: pick(item.author_display, lead.author_display || ''),
    source_url: pick(item.source_url, lead.source_url || ''),
    parent_source_url: pick(item.parent_source_url, lead.parent_source_url || ''),
    comment_locator: pick(item.comment_locator, lead.comment_locator || null),
    created_at: pick(item.created_at, lead.created_at || ''),
    pack: pack,
    pack_name: pick(item.pack_name, pack ? pack.name : lead.pack_name || ''),
    pack_version: pick(item.pack_version, pack ? pack.version : lead.pack_version || ''),
  })
}

function enrichDeliveryDoc(document, leads) {
  if (!document || typeof document !== 'object') return document
  const items = Array.isArray(document.items) ? document.items : []
  if (!items.length) return document
  const byCode = indexLeadsByCode(leads)
  if (!Object.keys(byCode).length) return document
  return Object.assign({}, document, { items: items.map((item) => enrichDeliveryItem(item, byCode)) })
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
#deepsale-oss-root .btn.danger { color: var(--ds-err-text); border-color: var(--ds-err-line); }
#deepsale-oss-root .btn.danger:hover:not(:disabled) { background: var(--ds-err-soft); border-color: var(--ds-err); color: var(--ds-err-text); }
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
#deepsale-oss-root .ds-row > select.ds-long-select { flex: 1 1 280px; min-width: 220px; max-width: 100%; }
#deepsale-oss-root .ds-card[data-testid="query-plan-panel"] .ds-row > select.ds-long-select {
  flex: 1 1 100%;
  min-width: min(320px, 100%);
  max-width: 100%;
}
#deepsale-oss-root .ds-field > select.ds-long-select { width: 100%; }
#deepsale-oss-root .ds-field { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1 1 180px; }
#deepsale-oss-root .ds-pref-grid .ds-field { flex: 0 0 auto; }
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
#deepsale-oss-root .filters button,
#deepsale-oss-root .ds-filters button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 11px;
  border: 1px solid var(--ds-line);
  border-radius: 999px;
  background: var(--ds-surface);
  color: var(--ds-text-2);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  box-shadow: none;
  transition: background .14s ease, border-color .14s ease, color .14s ease;
}
#deepsale-oss-root .filters button:hover:not(:disabled),
#deepsale-oss-root .ds-filters button:hover:not(:disabled) { border-color: var(--ds-accent-line); color: var(--ds-text); }
#deepsale-oss-root .filters button:focus-visible,
#deepsale-oss-root .ds-filters button:focus-visible { outline: 2px solid var(--ds-accent-line); outline-offset: 1px; }
#deepsale-oss-root .filters button:disabled,
#deepsale-oss-root .ds-filters button:disabled { opacity: .5; cursor: not-allowed; }
#deepsale-oss-root .filters button.on,
#deepsale-oss-root .filters button[aria-pressed="true"],
#deepsale-oss-root .ds-filters button.on,
#deepsale-oss-root .ds-filters button[aria-pressed="true"] {
  background: var(--ds-accent-soft);
  border-color: var(--ds-accent);
  color: var(--ds-accent-strong);
  font-weight: 600;
}
#deepsale-oss-root .filters button .n,
#deepsale-oss-root .ds-filters button .n { font-size: 11px; color: var(--ds-text-3); font-variant-numeric: tabular-nums; }
#deepsale-oss-root .filters button.on .n,
#deepsale-oss-root .filters button[aria-pressed="true"] .n,
#deepsale-oss-root .ds-filters button.on .n,
#deepsale-oss-root .ds-filters button[aria-pressed="true"] .n { color: var(--ds-accent-strong); }

/* ── 线索处理顶部 focusbar / 条件提示（当前 DSH 实时界面） ─────── */
#deepsale-oss-root .ds-focusbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 9px 14px;
  margin-bottom: 12px;
  border: 1px solid var(--ds-accent-line);
  border-radius: 10px;
  background: var(--ds-accent-soft);
  color: var(--ds-text);
  font-size: 12.5px;
}
#deepsale-oss-root .ds-focusbar button { background: var(--ds-surface); }
#deepsale-oss-root .ds-overflow-bar {
  padding: 7px 12px;
  margin-bottom: 10px;
  border: 1px solid #f1d48a;
  border-radius: 8px;
  background: #fff8e1;
  color: #7a5a00;
  font-size: 12px;
}
#deepsale-oss-root .ds-machine-note {
  margin: 0 0 8px;
  padding: 0 2px;
  color: var(--ds-text-3);
  font-size: 12px;
}
#deepsale-oss-root .ds-hintbox {
  margin-bottom: 8px;
  padding: 9px 11px;
  border: 1px solid var(--ds-line-soft);
  border-radius: 8px;
  background: var(--ds-surface-2);
  color: var(--ds-text-2);
  font-size: 12px;
  line-height: 1.55;
}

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
#deepsale-oss-root .ds-pstep.on { border-color: var(--ds-accent); background: var(--ds-accent-soft); box-shadow: inset 0 0 0 1px var(--ds-accent); }
#deepsale-oss-root .pstep.on .pn,
#deepsale-oss-root .ds-pstep.on .pn { color: var(--ds-accent-strong); }
#deepsale-oss-root .pstep.on .pl,
#deepsale-oss-root .ds-pstep.on .pl { color: var(--ds-accent-strong); }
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
#deepsale-oss-root .row .cell { display: flex; align-items: center; gap: 7px; min-width: 0; }
#deepsale-oss-root .packdot { width: 7px; height: 7px; border-radius: 50%; background: #8b8d98; flex: 0 0 auto; }
#deepsale-oss-root .packdot[data-pack="design"] { background: #0090ff; }
#deepsale-oss-root .packdot[data-pack="travel"] { background: #30a46c; }
#deepsale-oss-root .packdot[data-pack="aivideo"] { background: #e2a336; }
#deepsale-oss-root .packname { font-size: 12.5px; color: var(--ds-text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-packdot { width: 7px; height: 7px; border-radius: 50%; background: #8b8d98; flex: 0 0 auto; }
#deepsale-oss-root .ds-packdot[data-pack="design"] { background: #0090ff; }
#deepsale-oss-root .ds-packdot[data-pack="travel"] { background: #30a46c; }
#deepsale-oss-root .ds-packdot[data-pack="aivideo"] { background: #e2a336; }
#deepsale-oss-root .ds-flow-pack { font-size: 12.5px; color: var(--ds-text-2); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-copy { min-width: 0; display: flex; flex-direction: column; gap: 1px; }
#deepsale-oss-root .ds-flow-copy b { font-size: 13.5px; line-height: 1.35; font-weight: 600; color: var(--ds-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-copy span { font-size: 11.5px; line-height: 1.4; color: var(--ds-text-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-flow-copy .ds-flow-summary { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
#deepsale-oss-root .ds-flow-next { font-size: 12px; color: var(--ds-text-3); white-space: nowrap; }
#deepsale-oss-root .ds-chev { color: var(--ds-text-3); text-align: right; font-size: 15px; line-height: 1; }
#deepsale-oss-root .row.flow.ds-flow-row-row,
#deepsale-oss-root .row.flow.ds-archive-row,
#deepsale-oss-root .row.flow.ds-push-row {
  grid-template-columns: 96px 88px minmax(0, 1fr) auto 96px;
  grid-template-rows: auto auto;
  column-gap: 12px;
  row-gap: 1px;
  min-height: 56px;
  padding: 7px 4px 4px;
}
/* 当前 DSH 实时界面「线索处理」紧凑行：线索 ID / 彩色点+包名 / 加粗标题 + 单行摘要 /
   状态徽标 / 最右操作链接；行下方小 chevron；无原文正文、无大卡片、无复选框、无 meta 行。 */
#deepsale-oss-root .row.flow.ds-push-row > .chev,
#deepsale-oss-root .row.flow.ds-archive-row > .chev,
#deepsale-oss-root .row.flow.ds-flow-row-row > .chev {
  grid-column: 1 / -1;
  grid-row: 2;
  justify-self: start;
  padding-left: 96px;
  font-size: 12px;
  line-height: 1;
  color: var(--ds-text-3);
  text-align: left;
}
#deepsale-oss-root .row.flow.ds-push-row.ds-push-focus {
  background: var(--ds-accent-soft);
  box-shadow: inset 3px 0 0 var(--ds-accent);
}
#deepsale-oss-root .row.flow.ds-push-row:focus-visible {
  outline: 2px solid var(--ds-accent);
  outline-offset: -2px;
}
#deepsale-oss-root .ds-push-row .nextstep { text-align: right; }
#deepsale-oss-root .ds-push-embedded { min-width: 0; }
#deepsale-oss-root .ds-push-card.ds-push-focus {
  border-color: var(--ds-accent);
  box-shadow: 0 0 0 2px var(--ds-accent-soft), var(--ds-shadow-1);
}
#deepsale-oss-root .ds-push-card:focus { outline: none; }
#deepsale-oss-root .ds-flow-check { display: flex; align-items: center; justify-content: center; }
#deepsale-oss-root .ds-flow-statuses { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; justify-content: flex-end; }
#deepsale-oss-root .ds-flow-meta { font-size: 11px !important; color: var(--ds-text-3) !important; }
#deepsale-oss-root .nextstep {
  font: inherit;
  font-size: 12px;
  color: var(--ds-accent-strong);
  white-space: nowrap;
  border: 0;
  background: transparent;
  padding: 2px 0;
  cursor: pointer;
  text-align: right;
}
#deepsale-oss-root .nextstep:hover { text-decoration: underline; }
#deepsale-oss-root .nextstep:focus-visible { outline: 2px solid var(--ds-accent-line); outline-offset: 2px; border-radius: 4px; }
#deepsale-oss-root .ds-flow-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin: 0 0 8px;
  padding: 0 2px;
  font-size: 12px;
}
#deepsale-oss-root .ds-flow-selectall {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  color: var(--ds-text-2);
  cursor: pointer;
}
#deepsale-oss-root .ds-flow-selectall input { margin: 0; }
#deepsale-oss-root .ds-lib-cardhead {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
#deepsale-oss-root .ds-lib-batchbar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 12px;
}
#deepsale-oss-root .libsum {
  display: flex;
  gap: 18px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--ds-text-3);
}
#deepsale-oss-root .libsum b { color: var(--ds-text); font-variant-numeric: tabular-nums; }
#deepsale-oss-root .ds-select-col { width: 30px; padding-right: 4px !important; }
#deepsale-oss-root .ds-select-col input { margin: 0; }
#deepsale-oss-root table.ds-table tr.selected td { background: #f5faff; }
#deepsale-oss-root .ds-table-sub {
  max-width: 420px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 11.5px;
  margin-top: 2px;
}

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
#deepsale-oss-root .ds-push-preview { display: flex; flex-direction: column; gap: 4px; margin: 4px 0 6px; min-width: 0; }
#deepsale-oss-root .ds-push-title {
  font-size: 14px;
  font-weight: 650;
  line-height: 1.4;
  color: var(--ds-text);
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
#deepsale-oss-root .ds-push-summary {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--ds-text-2);
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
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
#deepsale-oss-root .dhead,
#deepsale-oss-root .ds-dhead {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 16px 18px;
  border-bottom: 1px solid var(--ds-line);
}
#deepsale-oss-root .dh1,
#deepsale-oss-root .ds-dh1 { min-width: 0; flex: 1 1 auto; }
#deepsale-oss-root .dh1 b,
#deepsale-oss-root .ds-dh1 b {
  display: block;
  font-size: 15px;
  font-weight: 650;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
#deepsale-oss-root .dh2,
#deepsale-oss-root .ds-dh2 {
  margin-top: 6px;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ds-text-3);
}
#deepsale-oss-root .ds-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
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
#deepsale-oss-root .dbody { flex: 1 1 auto; overflow-y: auto; padding: 4px 18px 20px; min-height: 0; }
#deepsale-oss-root .ds-dbody { flex: 1 1 auto; overflow-y: auto; padding: 14px 18px 22px; min-height: 0; }
#deepsale-oss-root .ds-drawer .sec { padding: 14px 0; border-bottom: 1px solid var(--ds-line-soft); }
#deepsale-oss-root .ds-drawer .sec:last-of-type { border-bottom: 0; }
#deepsale-oss-root .ds-drawer .sec > h4 {
  margin: 0 0 8px;
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: .03em;
  color: var(--ds-text-3);
  text-transform: uppercase;
}
#deepsale-oss-root .ds-drawer .quote {
  max-height: 220px;
  overflow: auto;
  padding: 12px 14px;
  background: var(--ds-surface-2);
  border: 1px solid var(--ds-line-soft);
  border-left: 2px solid var(--ds-accent);
  border-radius: 0 10px 10px 0;
  font-size: 12.5px;
  line-height: 1.65;
  white-space: pre-wrap;
  color: var(--ds-text-2);
  overflow-wrap: anywhere;
}
#deepsale-oss-root .ds-analysis-chips { display: flex; gap: 5px; flex-wrap: wrap; margin-top: 9px; }
#deepsale-oss-root .ds-keywords { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; margin-top: 8px; }
#deepsale-oss-root .ds-keywords-label { font-size: 11.5px; color: var(--ds-text-3); margin-right: 2px; }
#deepsale-oss-root .ds-keyword {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border: 1px solid var(--ds-line);
  border-radius: 999px;
  background: var(--ds-surface-2);
  color: var(--ds-text-2);
  font-size: 11px;
  line-height: 1.5;
}
#deepsale-oss-root .ds-drawer .kv {
  display: grid;
  grid-template-columns: 84px minmax(0, 1fr);
  gap: 8px 14px;
  margin: 0;
}
#deepsale-oss-root .ds-drawer .kv dt { color: var(--ds-text-3); font-size: 12.5px; }
#deepsale-oss-root .ds-drawer .kv dd { margin: 0; font-size: 12.5px; word-break: break-word; min-width: 0; }
#deepsale-oss-root .ds-drawer .kv dd .ds-lead-links { margin-top: 2px; }
#deepsale-oss-root .ds-drawer .timeline {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
#deepsale-oss-root .ds-drawer .timeline li {
  display: grid;
  grid-template-columns: 22px 44px minmax(0, 1fr) auto;
  align-items: center;
  gap: 8px;
  padding: 5px 0;
  border-bottom: 1px dashed var(--ds-line-soft);
  color: var(--ds-text-2);
}
#deepsale-oss-root .ds-drawer .timeline li:last-child { border-bottom: 0; }
#deepsale-oss-root .ds-drawer .timeline li.done { color: var(--ds-text); }
#deepsale-oss-root .ds-drawer .timeline li.current { color: var(--ds-accent-strong); font-weight: 600; }
#deepsale-oss-root .ds-drawer .timeline .tdot {
  width: 20px;
  height: 20px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 50%;
  border: 1px solid var(--ds-line);
  background: var(--ds-surface-2);
  font-size: 11px;
  color: var(--ds-text-2);
}
#deepsale-oss-root .ds-drawer .timeline li.done .tdot { background: var(--ds-ok-soft); border-color: var(--ds-ok-line); color: var(--ds-ok-text); }
#deepsale-oss-root .ds-drawer .timeline li.current .tdot { border-color: var(--ds-accent-strong); color: var(--ds-accent-strong); }
#deepsale-oss-root .ds-drawer .timeline .tlabel { font-size: 12px; }
#deepsale-oss-root .ds-drawer .timeline .ttext { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
#deepsale-oss-root .ds-drawer .timeline .ttime { font-size: 11px; color: var(--ds-text-3); white-space: nowrap; }
#deepsale-oss-root .next-hint {
  display: inline-block;
  margin-bottom: 8px;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--ds-accent-soft);
  color: var(--ds-accent-strong);
  font-size: 12px;
  font-weight: 600;
}
#deepsale-oss-root .rowbtns { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-top: 4px; }
#deepsale-oss-root .ds-drawer .note { margin-top: 10px; font-size: 12px; color: var(--ds-text-3); }
#deepsale-oss-root .ds-drawer .ds-review-actions { margin-top: 0; padding-top: 0; border-top: 0; }
#deepsale-oss-root .ds-drawer .ds-review-actions textarea { min-height: 52px; margin-bottom: 8px; }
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
#deepsale-oss-root .ds-lib-filters { display: flex; align-items: center; gap: 10px 18px; flex-wrap: wrap; margin-bottom: 10px; }
#deepsale-oss-root .ds-lib-checks { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; font-size: 12.5px; color: var(--ds-text-2); }
#deepsale-oss-root .ds-lib-checks label { display: inline-flex; align-items: center; gap: 5px; cursor: pointer; }
#deepsale-oss-root .ds-lib-checks input { margin: 0; }
#deepsale-oss-root .ds-lib-card { padding-top: 12px; }
#deepsale-oss-root .ds-lib-summary-row { margin-bottom: 8px; }
#deepsale-oss-root table.ds-leads-table { table-layout: fixed; width: 100%; }
#deepsale-oss-root .ds-leads-table th,
#deepsale-oss-root .ds-leads-table td { padding: 8px 8px; vertical-align: middle; }
#deepsale-oss-root .ds-leads-table th { font-size: 11.5px; font-weight: 500; color: var(--ds-text-3); }
#deepsale-oss-root .ds-leads-table th:nth-child(1),
#deepsale-oss-root .ds-leads-table td:nth-child(1) { width: 104px; }
#deepsale-oss-root .ds-leads-table th:nth-child(2),
#deepsale-oss-root .ds-leads-table td:nth-child(2) { width: 76px; }
#deepsale-oss-root .ds-leads-table th:nth-child(3),
#deepsale-oss-root .ds-leads-table td:nth-child(3) { width: 86px; }
#deepsale-oss-root .ds-leads-table th:nth-child(6),
#deepsale-oss-root .ds-leads-table td:nth-child(6) { width: 86px; }
#deepsale-oss-root .ds-leads-table th:nth-child(7),
#deepsale-oss-root .ds-leads-table td:nth-child(7) { width: 98px; }
#deepsale-oss-root .ds-leads-table tbody tr { height: 46px; }
#deepsale-oss-root .ds-leads-table .ds-lib-title-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 600;
  font-size: 12.5px;
  color: var(--ds-text);
}
#deepsale-oss-root .ds-leads-table .ds-lib-summary-text {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: var(--ds-text-3);
}
#deepsale-oss-root .ds-leads-table .badge { font-size: 10.5px; padding: 1px 6px; white-space: nowrap; }
#deepsale-oss-root .ds-leads-table .ds-mono { font-size: 11px; }
#deepsale-oss-root .ds-lib-pack-chip {
  display: inline-block;
  max-width: 100%;
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--ds-surface-2);
  color: var(--ds-text-2);
  font-size: 11px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  vertical-align: middle;
}
#deepsale-oss-root .ds-lib-date { font-size: 11.5px; color: var(--ds-text-2); font-variant-numeric: tabular-nums; white-space: nowrap; }
#deepsale-oss-root .ds-lib-more { margin-top: 10px; }
#deepsale-oss-root .ds-lib-more-btn {
  display: block;
  width: 100%;
  padding: 8px 12px;
  border: 1px solid #f1d48a;
  border-radius: 8px;
  background: #fff8e1;
  color: #7a5a00;
  font-size: 12.5px;
  cursor: pointer;
}
#deepsale-oss-root .ds-lib-more-btn:hover:not(:disabled) { background: #fff3c4; }
#deepsale-oss-root .ds-lib-more-btn:disabled { opacity: 0.6; cursor: default; }
#deepsale-oss-root .ds-lib-degrade { margin-top: 8px; font-size: 11.5px; color: var(--ds-text-3); line-height: 1.5; }
#deepsale-oss-root .ds-lib-empty { padding: 26px 12px; text-align: center; color: var(--ds-text-3); font-size: 12.5px; line-height: 1.6; }
#deepsale-oss-root .ds-lib-empty b { display: block; font-size: 13.5px; font-weight: 600; color: var(--ds-text-2); margin-bottom: 4px; }
#deepsale-oss-root .ds-lib-controls { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; justify-content: flex-end; }
#deepsale-oss-root .ds-lib-search-top { width: 230px; max-width: 100%; height: 32px; }
#deepsale-oss-root .ds-pack-label { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ds-text-2); }
#deepsale-oss-root .ds-table-reason {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 11px !important;
  line-height: 1.35;
  margin-top: 3px;
  overflow-wrap: anywhere;
}
#deepsale-oss-root .ds-table-time { font-size: 11.5px; color: var(--ds-text-2); overflow-wrap: anywhere; }
#deepsale-oss-root .ds-table-time .ds-muted { font-size: 11px; line-height: 1.35; margin-top: 2px; }
#deepsale-oss-root table tr.clickable { cursor: pointer; }
#deepsale-oss-root .ds-table-meta { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 11.5px; color: var(--ds-text-3); }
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
#deepsale-oss-root .jc-h { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; row-gap: 2px; font-size: 11.5px; color: var(--ds-text-3); min-width: 0; }
#deepsale-oss-root .jc-dot { width: 6px; height: 6px; border-radius: 50%; background: #c9c9cf; flex: 0 0 auto; }
#deepsale-oss-root .jc-dot.on { background: #18a058; }
#deepsale-oss-root .jc-time { white-space: nowrap; min-width: 0; }
#deepsale-oss-root .jc-state { margin-left: auto; white-space: normal; overflow-wrap: anywhere; text-align: right; min-width: 0; }
#deepsale-oss-root .jg { margin: 4px 0 8px; font-size: 13px; font-weight: 550; color: var(--ds-text); line-height: 1.5; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
#deepsale-oss-root .jm { display: flex; align-items: center; gap: 8px; font-size: 11.5px; color: var(--ds-text-3); flex-wrap: wrap; }
#deepsale-oss-root .ds-task-detail { gap: 12px; min-width: 0; }
#deepsale-oss-root .ds-task-right,
#deepsale-oss-root .ds-task-split > * { min-width: 0; }
#deepsale-oss-root .jd-h { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; min-width: 0; }
#deepsale-oss-root .jd-h > div:first-child { flex: 1 1 260px; min-width: 0; }
#deepsale-oss-root .jd-h h3 { margin: 0 0 4px; font-size: 15px; font-weight: 650; line-height: 1.45; overflow-wrap: anywhere; }
#deepsale-oss-root .jd-h .meta { font-size: 12px; color: var(--ds-text-3); display: flex; gap: 8px; flex-wrap: wrap; }
#deepsale-oss-root .jd-acts { flex: 0 1 auto; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; min-width: 0; max-width: 100%; margin-left: auto; }
#deepsale-oss-root .jd-acts > .btn { max-width: 100%; }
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
#deepsale-oss-root .ds-task-readiness {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 12px;
  border: 1px solid var(--ds-line);
  border-radius: 10px;
  background: var(--ds-surface);
  color: var(--ds-text-2);
  font-size: 12px;
  margin-bottom: 10px;
}
#deepsale-oss-root .ds-task-readiness strong { color: var(--ds-text); font-weight: 600; }
#deepsale-oss-root .ds-task-readiness .btn.mini { margin-left: auto; }
#deepsale-oss-root .ds-schedule-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 9px 12px;
  margin-bottom: 12px;
  border: 1px solid var(--ds-accent-line);
  border-radius: 10px;
  background: var(--ds-accent-soft);
  color: #245c87;
  font-size: 12.5px;
}
#deepsale-oss-root .ds-detail-sub { font-size: 12.5px; font-weight: 600; color: var(--ds-text); margin: 10px 0 6px; }
#deepsale-oss-root .ds-keyword-chips,
#deepsale-oss-root .ds-reject-chips { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin: 4px 0 10px; }
#deepsale-oss-root .ds-batch-history-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 6px; }
#deepsale-oss-root .ds-batch-history-head h4 { font-size: 13px; font-weight: 650; }
#deepsale-oss-root .ds-batch-history .ds-table th,
#deepsale-oss-root .ds-batch-history .ds-table td { white-space: nowrap; }
#deepsale-oss-root .ds-batch-history .btn.mini[aria-pressed="true"] {
  background: var(--ds-accent-soft);
  border-color: var(--ds-accent);
  color: var(--ds-accent-strong);
  font-weight: 600;
}
#deepsale-oss-root .ds-batch-back { align-self: flex-start; }
#deepsale-oss-root .ds-batch-stage-note { margin: 0 0 8px; padding: 0 2px; color: var(--ds-text-3); font-size: 12px; }
#deepsale-oss-root .ds-board-stack { display: flex; flex-direction: column; gap: 16px; margin-bottom: 16px; min-width: 0; }
#deepsale-oss-root .ds-board-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(132px, 1fr)); gap: 8px; }
#deepsale-oss-root .ds-board-stat { padding: 10px 12px; background: var(--ds-surface-2); border-radius: 8px; min-width: 0; }
#deepsale-oss-root .ds-board-stat .v { font-size: 20px; font-weight: 650; font-variant-numeric: tabular-nums; line-height: 1.2; }
#deepsale-oss-root .ds-board-stat .l { font-size: 11.5px; color: var(--ds-text-2); margin-top: 2px; }
#deepsale-oss-root .ds-board-kv { display: flex; flex-wrap: wrap; gap: 6px 16px; font-size: 12.5px; color: var(--ds-text-2); }
#deepsale-oss-root .ds-board-kv b { color: var(--ds-text); font-variant-numeric: tabular-nums; }
#deepsale-oss-root .ds-delta-pos { color: #18794e; font-weight: 600; }
#deepsale-oss-root .ds-delta-neg { color: var(--ds-err-text); font-weight: 600; }
#deepsale-oss-root .ds-delta-zero { color: var(--ds-text-3); }
#deepsale-oss-root .ds-batch-compare-task { margin-top: 10px; }
#deepsale-oss-root .ds-boardcard .ds-table-wrap { margin-top: 6px; }
#deepsale-oss-root .ds-pref-actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; margin-top: 2px; }
#deepsale-oss-root .ds-pref-clear-warning { font-size: 11.5px; color: var(--ds-warn-text); }
#deepsale-oss-root .ds-pref-selected-count { font-size: 12px; color: var(--ds-text-2); }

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
#deepsale-oss-root .ds-conv-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
#deepsale-oss-root .ds-conv-card {
  padding: 12px 14px;
  background: var(--ds-surface-2);
  border-radius: 10px;
  min-width: 0;
}
#deepsale-oss-root .ds-conv-pct { font-size: 26px; font-weight: 650; line-height: 1.15; color: var(--ds-text); font-variant-numeric: tabular-nums; }
#deepsale-oss-root .ds-conv-label { margin-top: 4px; font-size: 12px; color: var(--ds-text-2); }
#deepsale-oss-root .ds-conv-formula { margin-top: 2px; font-size: 11px; color: var(--ds-text-3); line-height: 1.45; }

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
#deepsale-oss-root .ds-pref-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; align-items: start; }
#deepsale-oss-root .ds-pref-grid > .ds-field { min-width: 0; }
#deepsale-oss-root .ds-pref-grid textarea { min-height: 76px; }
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
@container dsroot (max-width: 1000px) {
  #deepsale-oss-root .jd-acts { flex: 1 1 100%; }
  #deepsale-oss-root .jd-acts > .btn.primary { flex: 1 1 100%; }
}
@container dsroot (max-width: 900px) {
  #deepsale-oss-root .ds-pref-grid { grid-template-columns: minmax(0, 1fr); }
  #deepsale-oss-root .ds-conv-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
#deepsale-oss-root .ds-leads-table th:nth-child(5),
#deepsale-oss-root .ds-leads-table td:nth-child(5) { display: none; }
  #deepsale-oss-root .ds-leads-table th,
  #deepsale-oss-root .ds-leads-table td { padding-left: 8px; padding-right: 8px; }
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
  #deepsale-oss-root .row.flow.ds-flow-row-row,
  #deepsale-oss-root .row.flow.ds-archive-row,
  #deepsale-oss-root .row.flow.ds-push-row { grid-template-columns: 68px 60px minmax(0, 1fr) auto 88px; gap: 8px; }
  #deepsale-oss-root .row.flow.ds-flow-row-row > .chev,
  #deepsale-oss-root .row.flow.ds-archive-row > .chev,
  #deepsale-oss-root .row.flow.ds-push-row > .chev { padding-left: 0; }
  #deepsale-oss-root .ds-drawer { width: 100%; }
  #deepsale-oss-root .ds-vhead { align-items: flex-start; flex-wrap: wrap; }
  #deepsale-oss-root .ds-vhead h1 { font-size: 19px; }
}
@container dsroot (max-width: 520px) {
  #deepsale-oss-root .ds-app { grid-template-columns: 52px minmax(0, 1fr); }
  #deepsale-oss-root .kpis,
  #deepsale-oss-root .ds-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  #deepsale-oss-root .ds-drawer { width: 100%; }
  #deepsale-oss-root .ds-flow-row,
  #deepsale-oss-root .row.flow.ds-flow-row-row {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 10px;
    padding: 9px 4px;
  }
  #deepsale-oss-root .ds-flow-row-row .ds-flow-statuses { margin-left: auto; }
  #deepsale-oss-root .ds-flow-row-row > .chev { padding-left: 0; }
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
@media (max-width: 1000px) {
  #deepsale-oss-root .jd-acts { flex: 1 1 100%; }
  #deepsale-oss-root .jd-acts > .btn.primary { flex: 1 1 100%; }
}
@media (max-width: 820px) {
  #deepsale-oss-root .ds-pref-grid { grid-template-columns: minmax(0, 1fr); }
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
  #deepsale-oss-root .ds-flow-row,
  #deepsale-oss-root .row.flow.ds-flow-row-row { display: flex; flex-wrap: wrap; gap: 4px 10px; padding: 9px 4px; }
  #deepsale-oss-root .ds-flow-row-row .ds-flow-statuses { margin-left: auto; }
  #deepsale-oss-root .ds-flow-row-row > .chev { padding-left: 0; }
  #deepsale-oss-root .ds-flow-copy { flex: 1 1 100%; order: 3; }
  #deepsale-oss-root .list,
  #deepsale-oss-root .ds-list { padding: 0 10px; }
  #deepsale-oss-root .ds-prefills { grid-template-columns: minmax(0, 1fr); }
}
@container dsroot (max-width: 760px) {
  #deepsale-oss-root .row.flow.ds-archive-row { grid-template-columns: 76px minmax(0, 1fr) auto; gap: 8px; }
  #deepsale-oss-root .ds-archive-row > .cell,
  #deepsale-oss-root .ds-archive-row > .nextstep { display: none; }
  #deepsale-oss-root .ds-archive-row > .chev { padding-left: 0; }
}
@media (max-width: 820px) {
  #deepsale-oss-root .row.flow.ds-archive-row { grid-template-columns: 76px minmax(0, 1fr) auto; gap: 8px; }
  #deepsale-oss-root .ds-archive-row > .cell,
  #deepsale-oss-root .ds-archive-row > .nextstep { display: none; }
  #deepsale-oss-root .ds-archive-row > .chev { padding-left: 0; }
}
@media (max-width: 560px) {
  #deepsale-oss-root .row.flow.ds-archive-row { display: flex; flex-wrap: wrap; gap: 4px 10px; padding: 9px 4px; }
  #deepsale-oss-root .ds-archive-row > .cell,
  #deepsale-oss-root .ds-archive-row > .nextstep { display: none; }
  #deepsale-oss-root .ds-archive-row .ds-flow-copy { flex: 1 1 100%; order: 3; }
  #deepsale-oss-root .ds-archive-row > .chev { padding-left: 0; }
}
@container dsroot (max-width: 760px) {
  #deepsale-oss-root .row.flow.ds-push-row { grid-template-columns: 88px minmax(0, 1fr) auto auto; gap: 8px; }
  #deepsale-oss-root .ds-push-row > .cell { display: none; }
  #deepsale-oss-root .ds-push-row > .chev { padding-left: 0; }
}
@media (max-width: 820px) {
  #deepsale-oss-root .row.flow.ds-push-row { grid-template-columns: 88px minmax(0, 1fr) auto auto; gap: 8px; }
  #deepsale-oss-root .ds-push-row > .cell { display: none; }
  #deepsale-oss-root .ds-push-row > .chev { padding-left: 0; }
}
  @media (max-width: 560px) {
    #deepsale-oss-root .row.flow.ds-push-row { display: flex; flex-wrap: wrap; gap: 4px 10px; padding: 9px 4px; }
    #deepsale-oss-root .ds-push-row > .cell { display: none; }
    #deepsale-oss-root .ds-push-row .ds-flow-copy { flex: 1 1 100%; order: 3; }
    #deepsale-oss-root .ds-push-row .ds-flow-statuses { margin-left: auto; }
    #deepsale-oss-root .ds-push-row > .chev { padding-left: 0; }
  }
  @media (max-width: 760px) {
    #deepsale-oss-root .row.flow.ds-push-row > .cell.ds-flow-platform {
      display: inline-flex;
      align-items: center;
      order: 2;
    }
  }
  #deepsale-oss-root .ds-copy-preview { padding: 10px; display: flex; flex-direction: column; gap: 8px; }
  #deepsale-oss-root .ds-copy-kv,
  #deepsale-oss-root .ds-drawer .kv.ds-copy-kv { display: flex; flex-direction: column; gap: 8px; margin: 0; }
  #deepsale-oss-root .ds-copy-kv .ds-copy-row,
  #deepsale-oss-root .ds-drawer .kv.ds-copy-kv .ds-copy-row { display: grid; grid-template-columns: 76px minmax(0, 1fr); gap: 8px; align-items: start; }
  #deepsale-oss-root .ds-copy-kv .ds-copy-row dt,
  #deepsale-oss-root .ds-drawer .kv.ds-copy-kv .ds-copy-row dt { margin: 0; min-width: 0; color: var(--ds-text-3); font-size: 12px; word-break: break-word; white-space: normal; }
  #deepsale-oss-root .ds-copy-kv .ds-copy-row dd,
  #deepsale-oss-root .ds-drawer .kv.ds-copy-kv .ds-copy-row dd { margin: 0; min-width: 0; font-size: 12.5px; word-break: break-word; overflow-wrap: anywhere; white-space: normal; }
  #deepsale-oss-root .ds-delivered-panel { padding: 12px; display: flex; flex-direction: column; gap: 8px; }
  #deepsale-oss-root .ds-delivered-record { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 12px; padding: 10px; border: 1px solid var(--ds-line-soft); border-radius: 8px; }
  #deepsale-oss-root .ds-delivered-record .ds-flow-copy { flex: 1 1 260px; display: flex; flex-direction: column; gap: 2px; }
  #deepsale-oss-root .ds-delivered-record .ds-flow-statuses { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 10px; }
  #deepsale-oss-root .ds-delivered-record .ds-feedback-row { flex: 1 1 100%; display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
  #deepsale-oss-root .ds-flow-platform .badge { font-size: 10.5px; padding: 1px 6px; white-space: nowrap; }
  #deepsale-oss-root .ds-lib-platform-text { font-size: 11.5px; color: var(--ds-text-2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; display: inline-block; max-width: 100%; }
  #deepsale-oss-root .ds-schedule-panel { display: flex; flex-direction: column; gap: 8px; padding: 12px; }
  #deepsale-oss-root .ds-schedule-rule { display: flex; flex-direction: column; gap: 6px; padding: 10px; }
  #deepsale-oss-root .ds-sink-tier { display: flex; flex-direction: column; gap: 8px; padding: 12px; }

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
      const explicitError = typeof document.error === 'string' ? document.error.trim() : ''
      const detailCandidates = [document.detail, document.last_error, document.reason]
      const rawDetail = detailCandidates.find(
        (value) => value !== undefined && value !== null && value !== '',
      )
      const safeDetailCode =
        detailCandidates
          .map((value) => (typeof value === 'string' ? value.trim() : ''))
          .find((value) => value && isSafeSinkCode(value)) || ''
      throw requestError(explicitError || safeDetailCode || 'http_' + response.status, rawDetail, response.status)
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
  feedback_requires_registered_target: '当前交付通道不支持登记回执',
  reply_missing: '请选择要登记的回执状态',
  unsupported_feedback_reply: '回执内容无法识别，请从 A/B/C/D 中选择',
  negated_deal_reply: '回执视为未成单，请确认后选择对应状态',
  operator_not_allowed: '当前账号不在允许操作人白名单内，无法修改状态',
  delivery_missing: '未找到对应交付记录，请刷新后重试',
  verification_required: '原帖暂时无法完成发前验活，需要人工显式确认后才能推送',
  source_unavailable: '原帖已失效或不可访问，已阻断发送（不会发卡）',
  card_material_hash_required: '推送前需要先加载并确认情报卡预览',
  card_material_changed: '确认的情报卡与当前待发情报卡不一致，请重新预览确认',
  card_copy_unavailable: '情报卡生成暂不可用，请稍后重试',
  card_copy_invalid: '情报卡内容未通过合规校验，请重新生成话术',
  invalid_regenerate: '重新生成参数无效，请刷新后重试',
  feishu_not_configured: '请先填写并保存飞书应用凭据',
  feishu_chat_not_bound: '尚未绑定接收会话，请启动长连接后给机器人发一句「你好」或选择群聊',
  feishu_credentials_missing: '飞书应用凭据未配置完整，请先填写并保存',
  feishu_sink_disabled: '飞书通道未启用，请保存配置并启用',
  feishu_chat_id_missing: '尚未绑定飞书接收会话',
  feishu_token_transport_failed: '飞书应用令牌获取失败：无法连接飞书服务，请检查本机网络后重试',
  feishu_token_timeout: '飞书应用令牌获取超时，请检查本机网络后重试',
  feishu_transport_failed: '飞书推送请求失败：无法连接飞书服务，请检查本机网络后重试',
  feishu_timeout: '飞书推送请求超时，请检查本机网络后重试',
  feishu_token_rejected: '飞书应用凭据被拒绝，请检查 App ID 与 App Secret 后重试',
  feishu_api_rejected: '飞书接口拒绝请求，请检查应用权限与机器人是否在目标会话中',
  feishu_ws_start_failed: '飞书长连接启动失败，请检查应用凭据、权限与长连接订阅配置',
  wecom_sink_disabled: '企业微信通道未启用，请保存配置并启用',
  wecom_webhook_missing: '企业微信 Webhook 未配置',
  wecom_app_credentials_missing: '企业微信自建应用凭据不完整（需 CorpID、AgentID 与 Secret）',
  sink_not_configured: '推送通道尚未配置完成，请到设置页完成配置',
  invalid_sink: '连通测试目标无效，请重新选择',
  invalid_sinks_config: '推送通道配置无效，请检查输入内容',
  invalid_feishu_config: '飞书通道配置格式无效',
  invalid_wecom_config: '企业微信通道配置格式无效',
  invalid_credentials: '凭据格式无效，请重新填写',
  invalid_credential_value: '凭据内容无效，请重新填写',
  invalid_ws_action: '长连接操作无效，请刷新后重试',
  sinks_config_abnormal: '推送通道配置状态异常，已拒绝读取或写入',
  sinks_config_write_failed: '推送通道配置保存失败，请检查工作区权限后重试',
  secrets_write_failed: '凭据保存失败，请检查工作区权限后重试',
  schedule_not_found: '未找到该定时规则，请刷新定时任务列表',
  invalid_schedule: '定时规则参数无效，请检查周期、时间和时区',
  schedule_limit_reached: '定时规则数量已达上限，请先删除不再需要的规则',
  invalid_schedule_type: '定时周期无效，请重新选择',
  invalid_daily_time: '每日运行时间格式无效（需 HH:MM）',
  invalid_timezone: '时区格式无效，请使用如 +08:00 的偏移格式',
  invalid_run_at: '仅一次运行时间格式无效，请重新填写',
  run_at_in_past: '仅一次的运行时间必须晚于当前时间',
  risk_walled: '当前处于风控熔断状态，请先在设置中人工解除熔断后再启用或试跑',
  risk_wall: '当前处于风控熔断状态，请先在设置中人工解除熔断后再启用或试跑',
  paid_source_not_enabled: '付费源尚未开闸，定时规则不能使用付费源；请先在设置中开闸并设置预算',
  paid_source_budget_required: '付费源预算不足或异常，定时规则不能使用付费源',
  schedules_state_abnormal: '定时任务状态异常，已拒绝写入，请检查工作区状态',
  schedule_blocked: '当前条件不允许该定时操作，请检查风控或付费源状态',
  client_missing: '当前工作区未正确绑定，请刷新页面或重新选择客户端后重试',
  wecom_ip_not_trusted: '企业可信 IP 未配置（60020），请先在企微后台添加本机出口 IP 后重试',
  feishu_ws_failed: '飞书长连接连接失败，请检查应用凭据、权限与长连接订阅配置后重试',
  feishu_ws_stopped: '飞书长连接已停止，如需接收卡片回执请重新启动长连接',
  wecom_send_failed: '企业微信群机器人发送失败，请检查 Webhook 是否有效及机器人是否仍在群内',
  wecom_token_failed: '企业微信应用鉴权失败，请检查 CorpID、Secret 与企业可信 IP 配置',
  wecom_transport_failed: '企业微信推送请求失败：无法连接企业微信服务，请检查本机网络后重试',
  wecom_timeout: '企业微信推送请求超时，请检查本机网络后重试',
  wecom_token_timeout: '企业微信应用令牌获取超时，请检查本机网络后重试',
  wecom_token_transport_failed: '企业微信应用令牌获取失败：无法连接企业微信服务，请检查本机网络后重试',
  wecom_api_rejected: '企业微信接口拒绝请求，请检查应用配置、可信 IP 与接收人范围',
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
  response_too_large: '返回数据过大，当前页面无法完整加载；请缩小筛选范围或稍后重试',
  invalid_engine_response: '本地引擎返回内容无法解析，请稍后重试',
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
  if (isSafeSinkCode(raw)) {
    const label = sinkFailureLabel({ detail: raw })
    if (label) return label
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
  [/browser_offline/i, '本机浏览器离线或未连接；请打开已登录目标平台的浏览器后重试'],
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
  if (Array.isArray(document)) {
    return document.every((item) => responseScopeMatches(scopeKey, item))
  }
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
      className: props.className || 'btn mini',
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
  boss: 'BOSS直聘',
  boss_zhipin: 'BOSS直聘',
  zhihu: '知乎',
}

const LEAD_STATE_LABELS = {
  pending_review: '待审核',
  needs_rejudge: '待重判',
  unresolved: '未判定/中止',
  rejected_auto: '自动拒绝',
  approved: '已通过',
  rejected_human: '人工拒绝',
}

function platformDisplayLabel(platform, explicitLabel) {
  const explicit = typeof explicitLabel === 'string' ? explicitLabel.trim() : ''
  if (explicit) return explicit
  const raw = platform === undefined || platform === null ? '' : String(platform).trim()
  if (!raw) return '未知平台'
  const key = raw.toLowerCase()
  return PLATFORM_LABELS[key] || raw
}

function platformLabel(value) {
  return platformDisplayLabel(value)
}

function archivedFeedbackCode(lead) {
  if (!lead || typeof lead !== 'object') return ''
  const code = String(lead.feedback_code || '').trim().toUpperCase()
  return code === 'B' || code === 'C' || code === 'D' ? code : ''
}

function leadStateLabel(value, lead) {
  const key = value === undefined || value === null ? '' : String(value)
  if (key === 'approved' && archivedFeedbackCode(lead)) return '已归档'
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
  publish_time_unknown: '发布时间未知，无法确认时效',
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

const TIMEVAL_LABELS = {
  urgent: '时效较急',
  valid: '时效有效',
  normal: '时效正常',
  stale: '已过期',
  expired: '已过期',
  unknown: '时间未知',
}

const LEAD_KEYWORD_CANDIDATES = [
  'AI生图',
  'AI 生图',
  'AI模特',
  'AI 模特',
  'AI换装',
  'AI 换装',
  '服装出图',
  '服装拍摄',
  '时尚摄影',
  'AI视觉',
  'AIGC',
  'AI商业摄影',
  'AI商品图',
  '商品图',
  '电商视觉',
  '电商设计',
  '主图',
  '详情页',
  '场景图',
  '白底图',
  '上身图',
  '产品图',
  '穿搭图',
  '视觉创意',
  '产品渲染',
  '品牌视觉',
  '外包',
  '远程',
  '兼职',
]

function cleanLeadText(value) {
  const text = String(value === undefined || value === null ? '' : value)
    .replace(/\s+/g, ' ')
    .trim()
  if (text === '[]' || text === '{}' || text === 'null') return ''
  return text
}

function shortStamp(stamp) {
  const text = cleanLeadText(stamp)
  if (!text) return '—'
  return text.replace('T', ' ').replace(/\.\d+/, '').slice(0, 16)
}

function displayAuthorName(value) {
  const text = cleanLeadText(value)
  if (!text) return ''
  // Platform account ids (e.g. 24-hex user ids) are not human-readable names.
  if (/^[0-9a-f]{24}$/i.test(text)) return '匿名用户'
  return text.length > 20 ? text.slice(0, 20) + '…' : text
}

function leadTitle(lead) {
  if (!lead || typeof lead !== 'object') return '（无标题）'
  const extended = lead.extended && typeof lead.extended === 'object' ? lead.extended : {}
  const direct = cleanLeadText(lead.title || extended.title)
  if (!direct) return '（无标题）'
  // 当前 DSH 实时界面：没有真实标题时显示「（无标题）」，不把正文首句冒充标题；
  // 正文只作为单行摘要显示。
  return direct.length > 64 ? direct.slice(0, 64) + '…' : direct
}

function leadAnalysisOf(lead) {
  if (!lead || typeof lead !== 'object') return {}
  return lead.analysis && typeof lead.analysis === 'object' ? lead.analysis : {}
}

function leadFlowSummary(lead) {
  if (!lead || typeof lead !== 'object') return ''
  // 当前 DSH 实时界面：列表/抽屉只放摘要或证据句，绝不拿整篇正文（及其首句）兜底；
  // 没有摘要时调用方省略摘要行，只显示标题一行。
  const clipSummary = (value) => {
    const clean = cleanLeadText(value)
    if (!clean) return ''
    return clean.length > 140 ? clean.slice(0, 140) + '…' : clean
  }
  const direct = clipSummary(lead.summary)
  if (direct) return direct
  const analysis = leadAnalysisOf(lead)
  const reason = clipSummary(analysis.reason)
  if (reason) return reason
  const quote = clipSummary(analysis.evidence_quote)
  if (quote) return quote
  const claims = (lead.claims && lead.claims.claims) || []
  for (const claim of claims) {
    const q = clipSummary(claim && claim.quote)
    if (q) return q
    const v = clipSummary(claim && claim.value)
    if (v) return v
  }
  const extended = lead.extended && typeof lead.extended === 'object' ? lead.extended : {}
  return clipSummary(extended.summary || extended.desc || extended.description)
}

// 线索库等既有板块仍保留「单行截断正文」摘要兜底（不铺开全文），避免旧板块回归。
function leadSummary(lead) {
  if (!lead || typeof lead !== 'object') return ''
  const evidence = leadFlowSummary(lead)
  if (evidence) return evidence
  const body = cleanLeadText(lead.text)
  if (!body) return '暂无意图摘要'
  const sentence = body.split(/[。！？!?\n]/).map(cleanLeadText).filter(Boolean)[0] || body
  return sentence.length > 90 ? sentence.slice(0, 90) + '…' : sentence
}

function leadKeywords(lead) {
  if (!lead || typeof lead !== 'object') return []
  const text = (leadTitle(lead) + ' ' + cleanLeadText(lead.text)).toLowerCase()
  const found = []
  for (const word of LEAD_KEYWORD_CANDIDATES) {
    const needle = word.toLowerCase()
    if (text.indexOf(needle) >= 0 && found.indexOf(word) < 0) found.push(word)
    if (found.length >= 6) break
  }
  return found
}

function leadAnalysisChips(lead) {
  const analysis = leadAnalysisOf(lead)
  const chips = []
  const classification = cleanLeadText(analysis.classification)
  if (classification) {
    const label = CLASSIFICATION_LABELS[classification] || '需求类型未明'
    const tone =
      classification === 'buyer_active' ? 'ok' : classification === 'noise' ? '' : 'err'
    chips.push({ key: 'classification', label, tone })
  }
  if (analysis.task_match === true) chips.push({ key: 'task_match', label: '需求匹配', tone: 'ok' })
  else if (analysis.task_match === false) chips.push({ key: 'task_match', label: '方向不匹配', tone: 'err' })
  if (analysis.worth_following === true) chips.push({ key: 'worth', label: '值得跟进', tone: 'ok' })
  else if (analysis.worth_following === false) chips.push({ key: 'worth', label: '不建议跟进', tone: 'err' })
  const confidence = Number(analysis.confidence)
  if (analysis.confidence !== null && analysis.confidence !== undefined && isFinite(confidence) && confidence >= 0 && confidence <= 1) {
    chips.push({ key: 'confidence', label: '置信度 ' + String(Math.round(confidence * 100)) + '%', tone: 'acc' })
  }
  if (lead && lead.timeval_status) {
    const label = TIMEVAL_LABELS[String(lead.timeval_status)] || ''
    if (label) chips.push({ key: 'timeval', label, tone: lead.timeval_status === 'urgent' ? 'acc' : '' })
  }
  const missing = Array.isArray(analysis.missing_fields) ? analysis.missing_fields.filter(Boolean) : []
  if (missing.length) chips.push({ key: 'missing', label: '待核实 ' + String(missing.length) + ' 项', tone: 'warn' })
  return chips
}

function leadScoreInfo(lead) {
  const analysis = leadAnalysisOf(lead)
  const confidence = Number(analysis.confidence)
  if (analysis.confidence !== null && analysis.confidence !== undefined && isFinite(confidence) && confidence >= 0 && confidence <= 1) {
    const score = Math.round(confidence * 100)
    return { score, verdict: score >= 70 ? '强需求' : score >= 45 ? '中需求' : '弱需求' }
  }
  return { score: 0, verdict: '未评分' }
}

function leadNextAction(lead) {
  const state = String((lead && lead.state) || '')
  if (state === 'rejected_human' || state === 'rejected_auto') return '已归档'
  if (state === 'approved') {
    const code = String((lead && lead.feedback_code) || '').trim().toUpperCase()
    if (code) return code === 'A' ? '已联系，跟进中' : '已归档'
    if (Number(lead.delivery_count || 0) > 0) return '等待回执'
    return '推送执行卡'
  }
  if (state === 'needs_rejudge') return '待重判'
  if (state === 'unresolved') return '待判定'
  return '审核'
}

function leadStateTone(lead) {
  const state = String((lead && lead.state) || '')
  if (state === 'approved') {
    const archived = archivedFeedbackCode(lead)
    if (archived === 'D') return 'ok'
    if (archived === 'C') return 'err'
    if (archived === 'B') return ''
    return 'ok'
  }
  if (state === 'rejected_human' || state === 'rejected_auto') return 'err'
  if (state === 'needs_rejudge' || state === 'unresolved') return 'warn'
  return ''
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
  const code = String((props.lead && props.lead.lead_code) || '')
  const [preview, setPreview] = React.useState(null)
  const busy = Boolean(props.busy)
  React.useEffect(() => {
    setPreview(null)
    if (inputRef.current) inputRef.current.value = ''
  }, [code])
  const reject = (reasonCode, text) => {
    if (!props.onReview || busy) return
    props.onReview(props.lead, 'reject', reasonCode, text)
  }
  return h(
    'div',
    { className: 'ds-review-actions' },
    h('textarea', {
      ref: inputRef,
      defaultValue: '',
      'data-testid': 'review-reason-input',
      placeholder: '拒绝原因（可留空）：比如「是同行广告」「岗位不匹配」「已经招满了」',
      disabled: busy,
    }),
    h(
      'div',
      { className: 'rowbtns' },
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
        '通过，进入跟进',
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
        '拒绝并归档',
      ),
      h(
        'button',
        {
          type: 'button',
          className: 'btn',
          'data-testid': 'review-dryrun',
          disabled: busy,
          title: '只预演不写库：查看通过后会变成什么，不会真的改状态',
          onClick: () => {
            if (busy) return
            setPreview({
              title: '预演结果（未写入任何数据）',
              text:
                '若通过：仅记录人工审核结论，线索进入待推送；不会自动创建外发授权或发送消息。' +
                '当前状态：' +
                leadStateLabel(props.lead && props.lead.state, props.lead) +
                ' → 已通过。',
            })
          },
        },
        '预演一下',
      ),
    ),
    preview
      ? h(
          'div',
          { className: 'ds-confirm', 'data-testid': 'dryrun-preview', role: 'status' },
          h('b', null, preview.title),
          h('span', null, preview.text),
        )
      : null,
    h('div', { className: 'ds-note' }, '通过后进入跟进中（待推送）；审核只记录人工结论，不会自动外发，也不会从腾讯表回填编号。'),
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
        h('span', null, '来源平台：' + platformDisplayLabel(lead.platform, lead.platform_label)),
      isCommentLead(lead) && lead.author_display
        ? h('span', null, '评论作者：' + displayAuthorName(lead.author_display))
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
      h('span', { className: 'badge acc' }, leadStateLabel(lead.state, lead)),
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

function LeadTimeline(props) {
  const lead = (props && props.lead) || {}
  const state = String(lead.state || '')
  const batchList = Array.isArray(lead.batches) ? lead.batches.filter(Boolean) : []
  const batchText = batchList.length ? '批次 ' + String(batchList[batchList.length - 1]) : ''
  const created = lead.created_at || lead.observed_at || lead.published_at || ''
  const rejected = state === 'rejected_human' || state === 'rejected_auto'
  const reviewed = Boolean(state) && state !== 'pending_review' && !rejected
  const decisionAt = lead.decision_at || lead.disposition_at || ''
  const reviewText = rejected
    ? '拒绝'
    : state === 'pending_review' || !state
      ? '待审核'
      : state === 'needs_rejudge'
        ? '待重判'
        : '通过'
  const delivered = Number(lead.delivery_count || 0) > 0
  const feedback = cleanLeadText(lead.feedback_code).toUpperCase()
  const archived = rejected || (state === 'approved' && Boolean(feedback) && feedback !== 'A')
  const feedbackText =
    feedback === 'A'
      ? '已联系'
      : feedback === 'B'
        ? '未联系'
        : feedback === 'C'
          ? '不感兴趣'
          : feedback === 'D'
            ? '已成单'
            : '等待回执'
  const steps = [
    { key: 'in', label: '入库', done: Boolean(created), at: created, text: batchText || (created ? '已入库' : '') },
    { key: 'review', label: '审核', done: reviewed, at: decisionAt, text: reviewText },
    { key: 'code', label: '编号', done: Boolean(lead.lead_code), at: '', text: lead.lead_code || '待补编号' },
    { key: 'push', label: '推送', done: delivered, at: '', text: delivered ? '执行卡已发' : '未推送' },
    { key: 'feedback', label: '回执', done: Boolean(feedback), at: '', text: feedbackText },
    { key: 'archive', label: '归档', done: archived, at: '', text: archived ? '已归档' : '未归档' },
  ]
  const current = steps.findIndex((step) => !step.done)
  return h(
    'ol',
    { className: 'timeline', 'data-testid': 'lead-timeline' },
    steps.map((step, index) =>
      h(
        'li',
        {
          key: step.key,
          'data-step': step.key,
          className: step.done ? 'done' : index === current ? 'current' : '',
        },
        h('span', { className: 'tdot', 'aria-hidden': 'true' }, step.done ? '✓' : String(index + 1)),
        h('span', { className: 'tlabel' }, step.label),
        h('span', { className: 'ttext' }, step.text),
        step.at ? h('span', { className: 'ttime' }, shortStamp(step.at)) : null,
      ),
    ),
  )
}

function LeadDrawer(props) {
  const lead = props.lead || null
  const packs = props.packs || []
  const code = lead && lead.lead_code ? String(lead.lead_code) : ''
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
  const drawerRef = React.useRef ? React.useRef(null) : { current: null }
  React.useEffect(() => {
    if (!lead || typeof document === 'undefined' || !document.addEventListener) return undefined
    const el = drawerRef.current
    const previous = document.activeElement
    const focusables = () => {
      if (!el || typeof el.querySelectorAll !== 'function') return []
      return Array.prototype.slice
        .call(el.querySelectorAll('button, a[href], input, textarea, select, summary, [tabindex]:not([tabindex="-1"])'))
        .filter((node) => !node.disabled)
    }
    const first = focusables()[0]
    if (first && typeof first.focus === 'function') first.focus()
    const onKey = (event) => {
      if (!event) return
      if (event.key === 'Escape') {
        if (typeof props.onClose === 'function') props.onClose()
        return
      }
      if (event.key !== 'Tab') return
      const list = focusables()
      if (!list.length) return
      const index = list.indexOf(document.activeElement)
      if (event.shiftKey && index <= 0) {
        event.preventDefault()
        if (list[list.length - 1].focus) list[list.length - 1].focus()
      } else if (!event.shiftKey && index === list.length - 1) {
        event.preventDefault()
        if (list[0].focus) list[0].focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      if (previous && typeof previous.focus === 'function') previous.focus()
    }
  }, [code])
  if (!lead) return null
  const extended = lead.extended && typeof lead.extended === 'object' ? lead.extended : null
  const claims = (lead.claims && lead.claims.claims) || []
  const unknowns = (lead.claims && lead.claims.unknowns) || []
  const evidence = claims.map(
    (claim) =>
      String(claim.kind || '') +
      '：' +
      String(claim.value || '') +
      '（原文「' +
      String(claim.quote || '') +
      '」）',
  )
  const rejectText = lead.reject_reason ? rejectReasonLabel(lead) : ''
  const decisionText =
    lead.decision && lead.decision.reason_text ? String(lead.decision.reason_text).trim() : ''
  const rawText = cleanLeadText(lead.text)
  const hasDiagnostics = Boolean(
    (extended && Object.keys(extended).length) ||
      evidence.length ||
      unknowns.length ||
      lead.failure_reason ||
      rejectText ||
      decisionText ||
      rawText,
  )
  const showActions = lead.state === 'pending_review' && typeof props.onReview === 'function'
  const title = leadTitle(lead)
  const summary = leadFlowSummary(lead) || rejectReasonLabel(lead) || '—'
  const score = leadScoreInfo(lead)
  const packText = packShortLabelForLead(lead, packs)
  const comment = isCommentLead(lead)
  const author = displayAuthorName(lead.author_display)
  const nextAction = leadNextAction(lead)
  const platformName = platformDisplayLabel(lead.platform, lead.platform_label)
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
        ref: drawerRef,
      },
      h(
        'div',
        { className: 'dhead' },
        h(
          'div',
          { className: 'dh1' },
          h('b', { title: title }, title),
          h(
            'div',
            { className: 'dh2' },
            h('span', { className: 'badge ' + leadStateTone(lead) }, leadStateLabel(lead.state, lead)),
            h('span', null, packText),
            code ? h('span', { className: 'ds-mono' }, code) : null,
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
        { className: 'dbody' },
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '原帖摘要'),
          h('div', { className: 'quote', 'data-testid': 'lead-summary' }, summary),
        ),
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '来源'),
          h(
            'div',
            { className: 'ds-muted', 'data-testid': 'lead-drawer-platform-' + code },
            '平台：' + platformName,
          ),
          h(
            'dl',
            { className: 'kv' },
            h('dt', null, '作者'),
            h('dd', null, comment ? '评论作者：' + (author || '—') : author || '—'),
            h('dt', null, '入库时间'),
            h(
              'dd',
              { 'data-testid': 'lead-drawer-created-' + code },
              shortStamp(lead.created_at || lead.observed_at || lead.published_at),
            ),
            h('dt', null, '评分'),
            h('dd', null, score.score > 0 ? String(score.score) + ' · ' + score.verdict : '未评分'),
            h('dt', null, '原帖'),
            h(
              'dd',
              null,
              leadLinkArea(lead, {
                directLabel: comment ? '打开评论链接' : '打开' + platformName + '原文',
                directTitle: comment ? '在新标签页打开该评论的来源链接' : '在新标签页打开' + platformName + '原文',
                disabledLabel: '原文链接不可用',
              }) ||
                h('span', { className: 'ds-muted ds-link-disabled' }, '原文链接不可用'),
            ),
          ),
        ),
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '流转进度'),
          h(LeadTimeline, { lead }),
        ),
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '下一步'),
          h('div', { className: 'next-hint' }, nextAction),
          showActions
            ? h(ReviewActions, { lead, busy, onReview: props.onReview })
            : lead.state === 'rejected_human'
              ? h(
                  'div',
                  { className: 'rowbtns' },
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
              : lead.state === 'approved' && !lead.feedback_code && Number(lead.delivery_count || 0) === 0
                ? h(
                    'div',
                    { className: 'rowbtns' },
                    h(
                      'button',
                      {
                        type: 'button',
                        className: 'btn primary',
                        'data-primary': 'true',
                        'data-testid': 'drawer-goto-push-' + code,
                        disabled: busy,
                        title: '跳到「线索处理 → 跟进中 → 待推送」并定位这条线索的情报卡与推送确认（真实通道需二次确认，本地模拟不会真实外发）',
                        onClick: () => {
                          if (busy) return
                          if (typeof props.onGotoPush === 'function') props.onGotoPush(lead)
                        },
                      },
                      '去推送执行卡',
                    ),
                  )
                : null,
          decisionText
            ? h('div', { className: 'ds-lead-reason' }, '人工拒绝原因：' + decisionText)
            : lead.state === 'rejected_human'
              ? h('div', { className: 'ds-lead-reason' }, '人工拒绝（未填写原因）')
              : null,
          rejectText
            ? h('div', { className: 'ds-lead-reason' }, '判定未通过：' + rejectText)
            : null,
          lead.state === 'approved'
            ? h(
                'div',
                { className: 'note' },
            lead.feedback_code
              ? '已记录回执：' +
                  (FEEDBACK_LABELS[String(lead.feedback_code).toUpperCase()] || String(lead.feedback_code)) +
                  '（本工作区执行反馈回执；飞书卡片支持手机直点 A/B/C/D 自动回传，侧栏同样可改，A 不计成交、仅 D 计成交）'
              : Number(lead.delivery_count || 0) > 0
                ? '已推送执行反馈卡，等待回执；本地模拟通道不会真实外发，飞书/企微真实通道请以平台回执为准。可在「线索处理 → 跟进中 → 已推送」查看多阶段跟进状态。'
                : '已通过，停在「待推送」；点上方「去推送执行卡」到「线索处理 → 跟进中 → 待推送」预览情报卡并显式二次确认后推送（飞书/企微为真实通道，本地模拟不会真实外发；绝不会自动推卡）。',
              )
            : null,
        ),
        hasDiagnostics
          ? h(
              'details',
              { className: 'ds-more' },
              h(
                'summary',
                { tabIndex: 0, 'data-testid': 'drawer-diagnostics-toggle' },
                '详情与诊断',
              ),
              h(
                'div',
                { className: 'ds-debug-block' },
                rejectText ? h('div', null, '拒因记录：' + rejectText) : null,
                decisionText ? h('div', null, '人工拒因：' + decisionText) : null,
                rawText ? h('div', null, '原文（完整）：\n' + String(lead.text || '')) : null,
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

// 任务页时间显示：MM-DD HH:MM（与本机实时界面一致）。
function shortClock(stamp) {
  const full = shortStamp(stamp)
  if (!full || full === '—') return '—'
  return full.length >= 16 ? full.slice(5, 16) : full
}

// 批次/运行停止原因的人话映射（不暴露内部枚举或技术错误原文）。
const RUN_STOP_REASON_LABELS = {
  completed: '—',
  interrupted: '运行中断',
  stop_requested: '已按停止请求停止',
  stopped: '已按停止请求停止',
  budget_exhausted: '预算耗尽已停止',
  load_limit_reached: '已达加载上限，已停止',
  circuit_open: '风控熔断，已停止',
  early_stopped: '零产出/重复规则提前结束',
  failed: '运行失败',
}

function runStopReason(run) {
  if (!run || typeof run !== 'object') return '—'
  if (runIsActive(run)) return '—'
  const counts = run.counts || {}
  if (counts.circuit_open) return RUN_STOP_REASON_LABELS.circuit_open
  if (counts.budget_exhausted) return RUN_STOP_REASON_LABELS.budget_exhausted
  if (counts.load_limit_reached) return RUN_STOP_REASON_LABELS.load_limit_reached
  const raw = run.stop_reason || run.reason || ''
  if (raw && RUN_STOP_REASON_LABELS[String(raw)]) return RUN_STOP_REASON_LABELS[String(raw)]
  if (run.error) return runErrorLabel(run.error) || '运行失败'
  if (run.stop_requested) return RUN_STOP_REASON_LABELS.stop_requested
  if (run.status === 'interrupted') return RUN_STOP_REASON_LABELS.interrupted
  if (run.status === 'stopped') return RUN_STOP_REASON_LABELS.stopped
  if (run.status === 'failed') return RUN_STOP_REASON_LABELS.failed
  if (counts.early_stopped) return RUN_STOP_REASON_LABELS.early_stopped
  return '—'
}

function runDurationText(run) {
  if (!run || typeof run !== 'object') return '—'
  const start = Date.parse(run.started_at || run.created_at || '')
  const end = Date.parse(run.finished_at || '')
  if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return '—'
  const minutes = Math.max(0, Math.round((end - start) / 60000))
  return minutes + ' 分'
}

// 统一同一 run 的指标口径：搜到=discovered_total（无则 observations_total）、建卡=observations_total、
// 合格=机器判定 pending_review、入库=leads_total（无则 observations_ingested）。
function runBatchMetrics(run) {
  const counts = (run && run.counts) || {}
  const numberOr = (value, fallback) => {
    if (value === undefined || value === null) return fallback
    const parsed = Number(value)
    return Number.isFinite(parsed) ? parsed : fallback
  }
  const observations = numberOr(counts.observations_total, 0)
  const discoveredRaw = numberOr(counts.discovered_total, 0)
  return {
    loads: numberOr(counts.loads_used, null),
    loadLimit: numberOr(counts.load_limit, null),
    discovered: discoveredRaw > 0 ? discoveredRaw : observations,
    cards: observations,
    qualified: numberOr(counts.qualified, numberOr(counts.pending_review, 0)),
    ingested: numberOr(counts.leads_total, numberOr(counts.observations_ingested, 0)),
  }
}

function deliveryMatchesRun(item, run) {
  if (!item || typeof item !== 'object' || !run) return false
  const batchId = String((run && run.batch_id) || '')
  const taskId = String((run && run.task_id) || '')
  const itemBatch = String((item && item.batch_id) || '')
  const itemTask = String((item && item.task_id) || '')
  if (batchId) return itemBatch ? itemBatch === batchId : itemTask === taskId
  return itemTask === taskId
}

// 仅当 API 明确返回告警/升级信息时才渲染 EscalationBar，绝不制造空占位或假告警。
function escalationAlertOf(statusDoc) {
  if (!statusDoc || typeof statusDoc !== 'object') return null
  const direct = statusDoc.alert || statusDoc.escalation || null
  if (typeof direct === 'string' && direct.trim()) return { text: direct.trim() }
  if (direct && typeof direct === 'object') {
    const text = String(direct.text || direct.message || direct.title || '').trim()
    if (text) return Object.assign({}, direct, { text })
  }
  const list = Array.isArray(statusDoc.alerts) ? statusDoc.alerts : []
  for (const item of list) {
    if (typeof item === 'string' && item.trim()) return { text: item.trim() }
    if (item && typeof item === 'object') {
      const text = String(item.text || item.message || item.title || '').trim()
      if (text) return Object.assign({}, item, { text })
    }
  }
  return null
}

function formatRatePercent(rate) {
  if (rate === null || rate === undefined || !Number.isFinite(Number(rate))) return '—'
  return Math.round(Number(rate) * 100) + '%'
}

const PREF_FIELD_LABELS = {
  work_mode: '工作方式',
  contract_entity: '签约主体',
  excluded_subtypes: '排除的细分类型',
  min_budget_note: '预算底线说明',
  extra_exclusions: '额外排除词',
}

const DASH_PACK_LABELS = {
  design: '设计',
  travel: '旅游',
  aivideo: 'AI 视频',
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

function SchedulePanel(props) {
  const packs = Array.isArray(props.packs) ? props.packs : []
  const readiness = props.readiness && typeof props.readiness === 'object' ? props.readiness : {}
  const scopeKey = String(props.scopeKey || '')
  const scopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  scopeRef.current = scopeKey
  const lastScopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  const inFlightRef = React.useRef ? React.useRef(false) : { current: false }
  const panelRef = React.useRef ? React.useRef(null) : { current: null }
  const lastPresetRef = React.useRef ? React.useRef(0) : { current: 0 }
  const [loaded, setLoaded] = React.useState(false)
  const [loading, setLoading] = React.useState(false)
  const [localBusy, setLocalBusy] = React.useState(false)
  const [error, setError] = React.useState('')
  const [rules, setRules] = React.useState([])
  const [schedulerRunning, setSchedulerRunning] = React.useState(false)
  const [message, setMessage] = React.useState('')
  const [messageTone, setMessageTone] = React.useState('info')
  const [localPackKey, setLocalPackKey] = React.useState('')
  const [goal, setGoal] = React.useState('')
  const [city, setCity] = React.useState('')
  const [cadence, setCadence] = React.useState('every_1h')
  const [time, setTime] = React.useState('09:00')
  const [runAt, setRunAt] = React.useState('')
  const [timezone, setTimezone] = React.useState('+08:00')
  const [pendingDeleteId, setPendingDeleteId] = React.useState('')
  const busy = Boolean(props.busy) || Boolean(props.switchingClient) || localBusy
  const packKey = panelPackKey(packs, props.selectedPackKey, localPackKey)
  const selectedPack = packs.find((entry) => packKeyOf(entry) === packKey) || null
  const riskWalled = riskWallActive(readiness.risk)
  const announce = (tone, text) => {
    setMessageTone(tone)
    setMessage(text)
    if (typeof props.setNotice === 'function') props.setNotice({ kind: tone === 'error' ? 'error' : 'info', text })
  }
  React.useEffect(() => {
    if (lastScopeRef.current === scopeKey) return
    lastScopeRef.current = scopeKey
    inFlightRef.current = false
    setLoaded(false)
    setLoading(false)
    setLocalBusy(false)
    setError('')
    setRules([])
    setSchedulerRunning(false)
    setMessage('')
    setMessageTone('info')
    setLocalPackKey('')
    setGoal('')
    setCity('')
    setCadence('every_1h')
    setTime('09:00')
    setRunAt('')
    setTimezone('+08:00')
    setPendingDeleteId('')
    lastPresetRef.current = 0
  }, [scopeKey])
  const loadSchedules = () => {
    if (props.busy || props.switchingClient || loading) return
    const requestScope = scopeKey
    setLoading(true)
    setError('')
    Promise.resolve()
      .then(() => requestJson(API + '/schedules'))
      .then((doc) => {
        if (scopeRef.current !== requestScope) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        const list = Array.isArray(doc.rules) ? doc.rules : Array.isArray(doc.schedules) ? doc.schedules : []
        setRules(list)
        setSchedulerRunning(Boolean(doc.scheduler_running))
        setLoaded(true)
        setError('')
        setPendingDeleteId('')
      })
      .catch((failure) => {
        if (scopeRef.current !== requestScope) return
        setError('定时任务读取失败：' + errorText(failure))
      })
      .then(() => {
        if (scopeRef.current !== requestScope) return
        setLoading(false)
      })
  }
  const presetNonce =
    props.preset && typeof props.preset === 'object' ? Number(props.preset.nonce) || 0 : 0
  React.useEffect(() => {
    if (!presetNonce || presetNonce === lastPresetRef.current) return
    lastPresetRef.current = presetNonce
    const preset = props.preset && typeof props.preset === 'object' ? props.preset : {}
    setLocalPackKey(String(preset.packKey || ''))
    setGoal(String(preset.goal || ''))
    setCity(String(preset.city || ''))
    setMessageTone('info')
    setMessage('已按当前任务预填行业包与需求，请确认周期、时间与时区后新建规则。')
    if (!loaded) loadSchedules()
    const node = panelRef.current
    if (node && typeof node.scrollIntoView === 'function') {
      try {
        node.scrollIntoView({ behavior: 'smooth', block: 'start' })
      } catch (error) {
        node.scrollIntoView()
      }
    }
  }, [presetNonce])
  const runScheduleAction = (operation, onDoc, describe, onError) => {
    if (props.busy || props.switchingClient || inFlightRef.current) return
    const requestScope = scopeKey
    inFlightRef.current = true
    setLocalBusy(true)
    setMessage('')
    Promise.resolve()
      .then(operation)
      .then((doc) => {
        if (scopeRef.current !== requestScope) return null
        if (requestScope && doc && !responseScopeMatches(requestScope, doc)) return null
        if (onDoc) onDoc(doc)
        announce('info', describe(doc))
        return doc
      })
      .catch((failure) => {
        if (scopeRef.current !== requestScope) return
        if (onError) onError(failure)
        announce('error', '操作失败：' + errorText(failure))
      })
      .then(() => {
        if (scopeRef.current !== requestScope) return
        inFlightRef.current = false
        setLocalBusy(false)
      })
  }
  const replaceRule = (doc, fallback) => {
    const rule = doc && (doc.schedule || doc.rule) ? doc.schedule || doc.rule : fallback
    if (!rule || !rule.id) return
    setRules((previous) => {
      const exists = previous.some((item) => item && item.id === rule.id)
      if (!exists) return previous.concat([rule])
      return previous.map((item) => (item && item.id === rule.id ? Object.assign({}, item, rule) : item))
    })
  }
  const createRule = () => {
    if (busy || props.switchingClient) return
    if (!selectedPack) {
      announce('error', '请先选择行业包后再新建定时规则。')
      return
    }
    if (cadence === 'daily' && !time.trim()) {
      announce('error', '请填写每日运行时间（HH:MM）。')
      return
    }
    if (cadence === 'once' && !runAt.trim()) {
      announce('error', '请填写仅一次运行的时间。')
      return
    }
    const body = {
      actor: 'human',
      schedule_type: cadence,
      timezone: timezone.trim() || '+08:00',
      pack: { name: selectedPack.name, version: selectedPack.version },
      source: defaultRunSource(readiness),
      enabled: true,
    }
    if (goal.trim()) body.goal = goal.trim()
    if (city.trim()) body.city = city.trim()
    if (cadence === 'daily') body.time = time.trim()
    if (cadence === 'once') body.run_at = runAt.trim()
    runScheduleAction(
      () => requestJson(API + '/schedules', { method: 'POST', body }),
      (doc) => {
        replaceRule(doc)
        setGoal('')
        setCity('')
      },
      (doc) => (doc && doc.notice ? String(doc.notice) : '定时规则已保存至本工作区；定时严禁自动推卡。'),
    )
  }
  const toggleRule = (rule) => {
    if (busy || props.switchingClient || !rule || !rule.id) return
    const nextEnabled = rule.enabled !== true
    runScheduleAction(
      () =>
        requestJson(API + '/schedules/' + encodeURIComponent(rule.id), {
          method: 'PATCH',
          body: { actor: 'human', enabled: nextEnabled },
        }),
      (doc) => replaceRule(doc, Object.assign({}, rule, { enabled: nextEnabled })),
      (doc) =>
        nextEnabled
          ? '已启用定时规则（仅工作区进程内调度，严禁自动推卡）。'
          : '已停用定时规则（不会自动调度，已产生的运行记录保持不变）。',
    )
  }
  const triggerRule = (rule) => {
    if (busy || props.switchingClient || !rule || !rule.id) return
    runScheduleAction(
      () =>
        requestJson(API + '/schedules/' + encodeURIComponent(rule.id) + '/trigger', {
          method: 'POST',
          body: { actor: 'human' },
        }),
      (doc) => replaceRule(doc, rule),
      (doc) => {
        if (doc && doc.triggered) return '已立即试跑一次：' + scheduleStatusLabel(doc.status) + '（仅只读采集/补判，0 自动推卡）。'
        return (
          '本次立即试跑未创建新任务：' +
          scheduleStatusLabel(doc && doc.status) +
          '（受工作区互斥锁、风控熔断、冷却或付费源门禁约束，0 自动推卡）。'
        )
      },
    )
  }
  const deleteRule = (rule) => {
    if (busy || props.switchingClient || !rule || !rule.id) return
    const ruleId = rule.id
    runScheduleAction(
      () =>
        requestJson(API + '/schedules/' + encodeURIComponent(ruleId), {
          method: 'DELETE',
        }),
      () => setRules((previous) => previous.filter((item) => !item || item.id !== ruleId)),
      (doc) => (doc && doc.notice ? String(doc.notice) : '规则已删除；已产生的运行记录保持不变。'),
    )
    setPendingDeleteId('')
  }
  const askDeleteRule = (rule) => {
    if (busy || props.switchingClient || !rule || !rule.id) return
    setPendingDeleteId(rule.id)
  }
  const cdOptions = [
    ['every_1h', '每 1 小时'],
    ['every_2h', '每 2 小时'],
    ['daily', '每日 HH:MM'],
    ['once', '仅一次'],
  ]
  return h(
    'div',
    { className: 'ds-card ds-schedule-panel', 'data-testid': 'schedule-panel', ref: panelRef },
    h('div', { className: 'ds-title' }, '定时任务（工作区级 · 进程内调度）'),
    h(
      'div',
      { className: 'ds-muted' },
      '仅工作区进程内调度，不写 Windows 计划任务；定时严禁自动推卡（只读采集与有界补判，不自动授权或外发）。',
    ),
    h(
      'div',
      { className: 'ds-row' },
      h(
        'button',
        {
          type: 'button',
          className: 'btn',
          'data-testid': 'schedule-load',
          disabled: busy || loading,
          onClick: loadSchedules,
        },
        loading ? '读取中…' : loaded ? '刷新定时规则' : '打开定时任务面板',
      ),
      loaded
        ? h(
            'span',
            { className: 'ds-muted', 'data-testid': 'schedule-runtime-state' },
            '调度器：' + (schedulerRunning ? '运行中' : '未运行') + ' · 时区默认 +08:00',
          )
        : null,
    ),
    error
      ? h(
          'div',
          { className: 'ds-error', role: 'alert', 'data-testid': 'schedule-error' },
          error,
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              style: { marginLeft: 8 },
              'data-testid': 'schedule-retry',
              disabled: busy || loading,
              onClick: loadSchedules,
            },
            '重试',
          ),
        )
      : null,
    loaded
      ? h(
          'div',
          { className: 'ds-col' },
          rules.length
            ? h(
                'div',
                { className: 'ds-col ds-schedule-list', 'data-testid': 'schedule-list' },
                rules.map((rule) => {
                  const ruleId = String((rule && rule.id) || '')
                  const packLabel = rule && rule.pack ? packDisplay(rule.pack, packs) : '未记录行业包'
                  const autoPaused =
                    rule &&
                    (rule.auto_paused_reason === 'risk_wall' ||
                      rule.auto_paused_reason === 'risk_walled' ||
                      rule.auto_paused_reason === 'wall' ||
                      (rule.paused_at && rule.enabled === false && rule.auto_paused_reason))
                  const enabled = rule && rule.enabled === true
                  return h(
                    'div',
                    {
                      key: ruleId,
                      className: 'ds-card ds-schedule-rule' + (autoPaused ? ' ds-schedule-paused' : ''),
                      'data-testid': 'schedule-rule-' + ruleId,
                    },
                    h(
                      'div',
                      { className: 'ds-row' },
                      h('b', null, packLabel + (rule && rule.goal ? ' · ' + String(rule.goal) : '')),
                      h('span', { className: 'badge ' + (enabled ? 'ok' : autoPaused ? 'err' : '') }, enabled ? '已启用' : autoPaused ? '风控自动暂停' : '已停用'),
                    ),
                    h(
                      'div',
                      { className: 'ds-lead-meta' },
                      h('span', null, '周期：' + scheduleCadenceLabel(rule)),
                      h('span', null, '时区：' + String((rule && rule.timezone) || '+08:00')),
                      h('span', { 'data-testid': 'schedule-next-' + ruleId }, '下次运行：' + (rule && rule.next_run_at ? formatAge(rule.next_run_at) : '—')),
                      h('span', { 'data-testid': 'schedule-last-' + ruleId }, '上次运行：' + scheduleStatusLabel(rule && rule.last_status)),
                      rule && rule.city ? h('span', null, '城市：' + String(rule.city)) : null,
                    ),
                    autoPaused
                      ? h(
                          'div',
                          { className: 'ds-warn', 'data-testid': 'schedule-risk-paused-' + ruleId },
                          '因真实安全验证墙已自动暂停本规则（不会自动复活）。请先在「设置 → 抓取来源与安全状态」人工解除熔断，再手动点「启用」。',
                        )
                      : null,
                    h(
                      'div',
                      { className: 'ds-rowbtns' },
                      h(
                        'button',
                        {
                          type: 'button',
                          className: 'btn mini',
                          'data-testid': 'schedule-toggle-' + ruleId,
                          disabled: busy,
                          onClick: () => toggleRule(rule),
                        },
                        enabled ? '停用' : '启用',
                      ),
                      h(
                        'button',
                        {
                          type: 'button',
                          className: 'btn mini',
                          'data-testid': 'schedule-trigger-' + ruleId,
                          disabled: busy,
                          onClick: () => triggerRule(rule),
                        },
                        '立即试跑一次',
                      ),
                      h(
                        'button',
                        {
                          type: 'button',
                          className: 'btn danger mini',
                          'data-testid': 'schedule-delete-' + ruleId,
                          disabled: busy || pendingDeleteId === ruleId,
                          onClick: () => askDeleteRule(rule),
                        },
                        '删除',
                      ),
                    ),
                    pendingDeleteId === ruleId
                      ? h(
                          'div',
                          {
                            className: 'ds-confirm',
                            'data-testid': 'schedule-delete-confirm-box-' + ruleId,
                          },
                          h(
                            'div',
                            { className: 'ds-warn' },
                            '再次确认：删除定时规则「' +
                              packLabel +
                              (rule && rule.goal ? ' · ' + String(rule.goal) : '') +
                              '」？删除后已产生的运行记录保持不变，但此规则不可恢复。',
                          ),
                          h(
                            'div',
                            { className: 'ds-rowbtns' },
                            h(
                              'button',
                              {
                                type: 'button',
                                className: 'btn danger mini',
                                'data-testid': 'schedule-delete-confirm-' + ruleId,
                                disabled: busy,
                                onClick: () => deleteRule(rule),
                              },
                              '确认删除',
                            ),
                            h(
                              'button',
                              {
                                type: 'button',
                                className: 'btn ghost mini',
                                'data-testid': 'schedule-delete-cancel-' + ruleId,
                                disabled: busy,
                                onClick: () => setPendingDeleteId(''),
                              },
                              '取消',
                            ),
                          ),
                        )
                      : null,
                  )
                }),
              )
            : h(
                'div',
                { className: 'ds-muted', 'data-testid': 'schedule-empty' },
                '暂无定时规则。可在下方新建规则（每 1 小时 / 每 2 小时 / 每日 HH:MM / 仅一次，默认时区 +08:00）。',
              ),
          h(
            'div',
            { className: 'ds-card', 'data-testid': 'schedule-create-form' },
            h('div', { className: 'ds-subtitle' }, '新建定时规则'),
            h(
              'div',
              { className: 'ds-row' },
              h(
                'label',
                { className: 'ds-field' },
                h('span', { className: 'ds-label' }, '行业包'),
                packs.length
                  ? h(
                      'select',
                      {
                        'data-testid': 'schedule-pack-select',
                        className: 'ds-long-select',
                        value: packKey,
                        disabled: busy,
                        onChange: (event) => setLocalPackKey(event.target.value),
                      },
                      packs.map((entry) =>
                        h(
                          'option',
                          { key: packKeyOf(entry), value: packKeyOf(entry) },
                          String(entry.display_name || entry.name) + '（' + entry.name + '@' + entry.version + '）',
                        ),
                      ),
                    )
                  : h('span', { className: 'ds-muted' }, '当前无可用行业包'),
              ),
              h(
                'label',
                { className: 'ds-field' },
                h('span', { className: 'ds-label' }, '任务需求'),
                h('input', {
                  value: goal,
                  'data-testid': 'schedule-goal-input',
                  placeholder: '例如：找近期准备装修的业主（选填）',
                  disabled: busy,
                  onChange: (event) => setGoal(event.target.value),
                }),
              ),
              h(
                'label',
                { className: 'ds-field' },
                h('span', { className: 'ds-label' }, '城市（选填）'),
                h('input', {
                  value: city,
                  'data-testid': 'schedule-city-input',
                  placeholder: '例如：杭州',
                  disabled: busy,
                  onChange: (event) => setCity(event.target.value),
                }),
              ),
            ),
            h(
              'div',
              { className: 'ds-row' },
              h(
                'label',
                { className: 'ds-field' },
                h('span', { className: 'ds-label' }, '周期'),
                h(
                  'select',
                  {
                    'data-testid': 'schedule-cadence',
                    value: cadence,
                    disabled: busy,
                    onChange: (event) => setCadence(event.target.value),
                  },
                  cdOptions.map(([value, label]) => h('option', { key: value, value }, label)),
                ),
              ),
              cadence === 'daily'
                ? h(
                    'label',
                    { className: 'ds-field' },
                    h('span', { className: 'ds-label' }, '每日时间（HH:MM）'),
                    h('input', {
                      type: 'time',
                      value: time,
                      'data-testid': 'schedule-time-input',
                      disabled: busy,
                      onChange: (event) => setTime(event.target.value),
                    }),
                  )
                : null,
              cadence === 'once'
                ? h(
                    'label',
                    { className: 'ds-field' },
                    h('span', { className: 'ds-label' }, '仅一次运行时间'),
                    h('input', {
                      type: 'datetime-local',
                      value: runAt,
                      'data-testid': 'schedule-run-at-input',
                      disabled: busy,
                      onChange: (event) => setRunAt(event.target.value),
                    }),
                  )
                : null,
              h(
                'label',
                { className: 'ds-field' },
                h('span', { className: 'ds-label' }, '时区（默认 +08:00）'),
                h('input', {
                  value: timezone,
                  'data-testid': 'schedule-timezone-input',
                  placeholder: '+08:00',
                  disabled: busy,
                  onChange: (event) => setTimezone(event.target.value),
                }),
              ),
            ),
            h(
              'div',
              { className: 'ds-note', 'data-testid': 'schedule-create-note' },
              '仅工作区进程内调度，不写 Windows 计划任务；定时严禁自动推卡。与手动跑批共享工作区互斥锁，重启仅恢复本户已启用规则且不补发关机期间错过的历史批次。',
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
                  'data-testid': 'schedule-create',
                  disabled: busy || !selectedPack,
                  onClick: createRule,
                },
                '新建定时规则',
              ),
            ),
          ),
        )
      : null,
    message
      ? h(
          'div',
          {
            className: messageTone === 'error' ? 'ds-error' : 'ds-notice',
            role: 'status',
            'data-testid': 'schedule-message',
          },
          message,
        )
      : null,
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
  const [localTaskId, setLocalTaskId] = React.useState('')
  const [localRunId, setLocalRunId] = React.useState('')
  const [showAllTasks, setShowAllTasks] = React.useState(false)
  const [batchHistoryExpanded, setBatchHistoryExpanded] = React.useState(false)
  const [schedulePreset, setSchedulePreset] = React.useState({
    nonce: 0,
    packKey: '',
    goal: '',
    city: '',
  })
  const selectedTaskId =
    props.selectedTaskId !== undefined ? String(props.selectedTaskId || '') : localTaskId
  const selectedRunId =
    props.selectedRunId !== undefined ? String(props.selectedRunId || '') : localRunId
  const foldNonce = props.foldNonce === undefined ? 0 : Number(props.foldNonce) || 0
  React.useEffect(() => {
    setGoal('')
    setCity('')
    setTaskId('')
    setMarker('')
    setSmallTrialSingle(false)
    setCreating(false)
    setEditingTask(false)
    setLocalTaskId('')
    setLocalRunId('')
    setShowAllTasks(false)
    setBatchHistoryExpanded(false)
    setSchedulePreset({ nonce: 0, packKey: '', goal: '', city: '' })
  }, [props.scopeKey])
  React.useEffect(() => {
    setShowAllTasks(false)
    setBatchHistoryExpanded(false)
  }, [foldNonce])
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

  const runTime = (run) => Date.parse((run && run.created_at) || '') || 0
  const sortRunsAsc = (items) =>
    items
      .slice()
      .sort((a, b) => runTime(a) - runTime(b))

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
    if (runTime(run) >= runTime(group.latest)) group.latest = run
  })
  taskGroups.sort((a, b) => runTime(b.latest) - runTime(a.latest))
  const activeGroup = taskGroups.find((group) => group.runs.some((run) => runIsActive(run))) || null
  const selectedGroup =
    taskGroups.find((group) => group.taskId === selectedTaskId) ||
    activeGroup ||
    taskGroups[0] ||
    null
  const selectedGroupRunsAsc = selectedGroup ? sortRunsAsc(selectedGroup.runs) : []
  const selectedRun = selectedGroup
    ? selectedGroupRunsAsc.find((run) => String(run.run_id || '') === selectedRunId) ||
      selectedGroup.latest
    : null
  const selectedBatchNo = selectedRun
    ? Math.max(1, selectedGroupRunsAsc.indexOf(selectedRun) + 1)
    : 1
  const deliveryList =
    data.deliveries && Array.isArray(data.deliveries.items)
      ? data.deliveries.items
      : Array.isArray(data.deliveries)
        ? data.deliveries
        : []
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
  const livePendingFor = (taskIdValue) => {
    const key = String(taskIdValue || '')
    if (!livePendingComplete || !key) return null
    return livePendingByTask[key] || 0
  }
  const openReviewFor = (taskIdValue) => {
    if (typeof props.onOpenReview === 'function') props.onOpenReview(taskIdValue || '')
  }
  const openBatchOrReview = (taskIdValue, batchIdValue, runIdValue) => {
    if (batchIdValue && typeof props.onOpenBatch === 'function') {
      props.onOpenBatch(String(taskIdValue || ''), String(batchIdValue), String(runIdValue || ''))
      return
    }
    openReviewFor(taskIdValue)
  }
  const openScheduleFromTask = () => {
    const sourceRun = selectedRun || (selectedGroup && selectedGroup.latest) || null
    const runPack = sourceRun ? runPackKey(sourceRun) : ''
    const presetPackKey = packs.some((entry) => packKeyOf(entry) === runPack) ? runPack : packKey
    const presetGoal = String(
      (sourceRun && sourceRun.goal) ||
        (selectedGroup && selectedGroup.latest && selectedGroup.latest.goal) ||
        '',
    ).trim()
    const presetCity = String(
      (sourceRun && sourceRun.city) ||
        (selectedGroup && selectedGroup.latest && selectedGroup.latest.city) ||
        '',
    ).trim()
    setSchedulePreset((previous) => ({
      nonce: (Number(previous && previous.nonce) || 0) + 1,
      packKey: presetPackKey,
      goal: presetGoal,
      city: presetCity,
    }))
  }
  const selectTask = (taskIdValue) => {
    const key = String(taskIdValue || '')
    setLocalTaskId(key)
    setLocalRunId('')
    if (typeof props.onSelectTask === 'function') props.onSelectTask(key)
    if (typeof props.onSelectRun === 'function') props.onSelectRun('')
    setCreating(false)
    setEditingTask(false)
  }
  const selectRun = (runIdValue) => {
    const key = String(runIdValue || '')
    setLocalRunId(key)
    if (typeof props.onSelectRun === 'function') props.onSelectRun(key)
  }
  const TASK_PREVIEW = 5
  let shownGroups = showAllTasks || taskGroups.length <= TASK_PREVIEW ? taskGroups : taskGroups.slice(0, TASK_PREVIEW)
  if (selectedGroup && !shownGroups.some((group) => group.taskId === selectedGroup.taskId)) {
    shownGroups = shownGroups.concat([selectedGroup])
  }
  const showComposer = runs.length === 0 || creating
  const goalSplitHint =
    '提示：直接用自然语言描述目标客户与诉求；真实跑批前会自动结合当前行业包与目标城市消化生成买家检索词（可用「词」锁定精确词）。'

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
    setLocalTaskId(group.taskId)
    if (typeof props.onSelectTask === 'function') props.onSelectTask(group.taskId)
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
              ? '请到「设置」中由人工解除熔断。'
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
      setLocalTaskId('')
      if (typeof props.onSelectTask === 'function') props.onSelectTask('')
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

  const chosenPack = packs.find((item) => packKeyOf(item) === packKey) || null
  const chosenPackLabel = chosenPack
    ? String(chosenPack.display_name || chosenPack.name) + (chosenPack.source === 'workspace' ? ' · 工作区' : ' · 内置')
    : ''
  const packSelect = packs.length
    ? h(
        'select',
        {
          'data-testid': 'pack-select',
          className: 'ds-long-select',
          title: chosenPackLabel,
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
                            ? '（所有抓取源暂时无法启动，请到「设置」中由人工解除熔断）'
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
                          ? '抓取源：风控熔断（需人工恢复）生效中，离线样例与真实只读线暂时均无法启动；请到「设置」中由人工解除熔断。'
                          : '抓取源：风险状态异常（不放行）生效中，离线样例与真实只读线暂时均无法启动；不会自动清理，请人工检查本机风险状态。',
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

  const readinessNode = readinessSources.length
    ? h(
        'div',
        { className: 'ds-task-readiness', 'data-testid': 'task-readiness-bar', role: 'status' },
        h('strong', null, '抓取源状态'),
        readinessSources.map((entry) => {
          const statusText = riskWalled
            ? riskResumeAllowed
              ? SOURCE_STATUS_LABELS.risk_wall
              : SOURCE_STATUS_LABELS.state_abnormal
            : sourceStatusLabel(entry)
          const tone = riskWalled ? 'ds-chip-bad' : entry.available ? 'ds-chip-ok' : 'ds-chip-warn'
          return h(
            'span',
            { key: entry.id, className: 'ds-chip ' + tone, 'data-testid': 'task-source-' + entry.id },
            String(entry.label || entry.id || '来源') + '：' + statusText,
          )
        }),
        h(
          'span',
          { className: 'ds-muted' },
          riskWalled
            ? '风控熔断/异常期间所有来源均不可启动；请到「设置」由人工处理，不会自动恢复。'
            : '真实来源按就绪状态与限额选用；未就绪时不会回退样例或伪装成功。',
        ),
        typeof props.onRefresh === 'function'
          ? h(
              'button',
              {
                type: 'button',
                className: 'btn mini',
                'data-testid': 'task-readiness-recheck',
                disabled: props.busy || props.switchingClient,
                onClick: () => props.onRefresh(),
              },
              '刷新状态',
            )
          : null,
      )
    : null

  const scheduleBanner = h(
    'div',
    { className: 'ds-schedule-banner', 'data-testid': 'schedule-banner', role: 'note' },
    h('strong', null, '定时任务（工作区级 · 进程内调度）'),
    h('span', null, '仅工作区进程内调度，不写 Windows 计划任务；定时严禁自动推卡，可在下方「定时任务」面板新建、启停或立即试跑。'),
  )

  const detail = selectedGroup && selectedRun
    ? (() => {
        const run = selectedRun
        const counts = run.counts || {}
        const metrics = runBatchMetrics(run)
        const snapshotPending = Number(counts.pending_review || 0)
        const livePending = livePendingFor(selectedGroup.taskId)
        const pendingCount = livePending !== null ? livePending : snapshotPending
        const leadsCount = Number(counts.leads_total || 0)
        const batchNo = selectedBatchNo
        const nextBatchNo = selectedGroupRunsAsc.length + 1
        const running = runIsActive(run)
        const runDeliveries = deliveryList.filter((item) => deliveryMatchesRun(item, run))
        const deliveredCount = runDeliveries.filter((item) => item && item.status === 'delivered').length
        const feedbackCount = runDeliveries.filter((item) => {
          if (!item || item.status !== 'delivered') return false
          const code = deliveryFeedbackCode(item)
          return code === 'A' || code === 'B' || code === 'C' || code === 'D'
        }).length
        const plan = run.plan && typeof run.plan === 'object' ? run.plan : {}
        const keywords =
          Array.isArray(plan.queries) && plan.queries.length
            ? plan.queries
            : Array.isArray(plan.base_queries)
              ? plan.base_queries
              : []
        const rejectReasons = Array.isArray(run.reject_reasons) ? run.reject_reasons : []
        const valueOrDash = (value) => (value === undefined || value === null ? '—' : String(value))
        const loadsText =
          metrics.loads === null
            ? '—'
            : String(metrics.loads) + (metrics.loadLimit ? ' / ' + String(metrics.loadLimit) : '')
        const metricCell = (label, value, testid) =>
          h(
            'div',
            { key: label },
            h('dt', null, label),
            h('dd', { 'data-testid': testid }, valueOrDash(value)),
          )
        const openThisBatch = () =>
          openBatchOrReview(selectedGroup.taskId, run.batch_id, run.run_id)
        const actionsDisabled = props.busy || props.switchingClient
        const primary = running
          ? h(
              'button',
              {
                type: 'button',
                className: 'btn primary',
                'data-primary': 'true',
                'data-testid': 'open-review-task',
                disabled: true,
              },
              '跑批进行中…',
            )
          : pendingCount > 0
            ? h(
                'button',
                {
                  type: 'button',
                  className: 'btn primary',
                  'data-primary': 'true',
                  'data-testid': 'open-review-task',
                  disabled: actionsDisabled,
                  onClick: openThisBatch,
                },
                '审核第 ' + batchNo + ' 批 · ' + pendingCount + ' 条',
              )
            : leadsCount > 0
              ? h(
                  'button',
                  {
                    type: 'button',
                    className: 'btn primary',
                    'data-primary': 'true',
                    'data-testid': 'open-batch',
                    disabled: actionsDisabled,
                    onClick: openThisBatch,
                  },
                  '查看本批线索 · ' + leadsCount + ' 条',
                )
              : h(
                  'button',
                  {
                    type: 'button',
                    className: 'btn primary',
                    'data-primary': 'true',
                    'data-testid': 'run-next',
                    disabled: actionsDisabled || Boolean(activeRun),
                    onClick: () => beginEditTask(selectedGroup),
                  },
                  '开跑第 ' + nextBatchNo + ' 批',
                )
        return h(
          'div',
          { className: 'card ds-task-detail', 'data-testid': 'run-' + run.run_id },
          h(
            'div',
            { className: 'jd-h' },
            h(
              'div',
              null,
              h('h3', null, runGoal(run)),
              h(
                'div',
                { className: 'meta' },
                h('span', null, packDisplay(run.pack, packs)),
                h('span', { 'data-testid': 'batch-meta-time' }, shortClock(run.created_at)),
                h('span', null, '第 ' + batchNo + ' 批'),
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
                  'data-testid': 'schedule-task',
                  disabled: Boolean(props.busy) || Boolean(props.switchingClient),
                  title: '按当前任务的行业包与需求预填下方「定时任务」面板（不自动创建、不自动推卡）',
                  onClick: openScheduleFromTask,
                },
                '定时任务',
              ),
              primary,
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'rerun-same',
                  disabled: actionsDisabled || Boolean(activeRun),
                  title: activeRun
                    ? '有任务正在运行，结束或停止后可继续跑批'
                    : '沿用本任务需求与编号再跑第 ' + nextBatchNo + ' 批',
                  onClick: () => beginEditTask(selectedGroup),
                },
                '开跑第 ' + nextBatchNo + ' 批',
              ),
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'rerun-task',
                  disabled: actionsDisabled,
                  onClick: () => beginEditTask(selectedGroup),
                },
                '改需求再跑',
              ),
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'requery-task',
                  disabled: actionsDisabled,
                  title: '载入原需求并提示到设置中调整检索词；不伪造新词',
                  onClick: () => {
                    beginEditTask(selectedGroup)
                    if (typeof props.setNotice === 'function') {
                      props.setNotice({
                        kind: 'info',
                        text: '已载入原需求；换词请到「设置 › 关键词调词与拒因对账」调整并预览后再跑；不会伪造新检索词。',
                      })
                    }
                  },
                },
                '换词再跑',
              ),
            ),
          ),
          h('div', { className: 'ds-detail-sub' }, '本批关键词 · 第 1 轮'),
          h(
            'div',
            { className: 'ds-keyword-chips', 'data-testid': 'batch-keywords' },
            keywords.length
              ? keywords.map((word, index) =>
                  h('span', { key: String(word) + ':' + index, className: 'ds-chip' }, String(word)),
                )
              : h('span', { className: 'ds-muted' }, '本批未记录关键词（离线样例跑批不生成检索词）。'),
          ),
          h('div', { className: 'ds-detail-sub' }, '本批结果'),
          h(
            'div',
            { className: 'ds-task-status' },
            h('span', { className: 'badge ' + runTone(run), 'data-testid': 'batch-status-badge' }, runStatusText(run)),
            run.stop_requested ? h('span', null, '已收到停止请求') : null,
            run.status === 'interrupted' ? h('span', null, '服务重启或手动停止导致中断，可重新发起。') : null,
            run.status === 'stopped' ? h('span', null, '任务已按停止请求中途停止。') : null,
          ),
          h(
            'dl',
            { className: 'ds-batch-metrics' },
            metricCell('页面加载', loadsText, 'batch-metric-loads'),
            metricCell('搜到的帖子', metrics.discovered, 'batch-metric-discovered'),
            metricCell('机器判定合格', metrics.qualified, 'batch-metric-qualified'),
            metricCell('新增或更新', metrics.ingested, 'batch-metric-ingested'),
            metricCell('待审核', pendingCount, 'batch-metric-pending'),
            metricCell('已推送', deliveredCount, 'batch-metric-delivered'),
            metricCell('已回执', feedbackCount, 'batch-metric-feedback'),
          ),
          livePending !== null && livePending !== snapshotPending
            ? h(
                'div',
                { className: 'ds-note', 'data-testid': 'pending-reconcile-note' },
                '跑批时快照待审核 ' +
                  snapshotPending +
                  ' 条，当前实际待审核 ' +
                  livePending +
                  ' 条（差额来自跑批后线索状态变化，如新增入库、自动判定或人工审核）。',
              )
            : null,
          h(
            'div',
            { className: 'ds-note', 'data-testid': 'task-sync-note' },
                  '腾讯表同步：未同步（当前版本不写入腾讯表）。',
          ),
          h(
            'div',
            { className: 'ds-note', 'data-testid': 'batch-stop-reason' },
            '停止原因：' + runStopReason(run),
          ),
          h('div', { className: 'ds-detail-sub' }, '未通过主因'),
          h(
            'div',
            { className: 'ds-reject-chips', 'data-testid': 'batch-reject-reasons' },
            rejectReasons.length
              ? rejectReasons.map((entry, index) =>
                  h(
                    'span',
                    { key: String((entry && entry.label) || '') + ':' + index, className: 'ds-chip ds-chip-warn' },
                    String((entry && entry.label) || '其他原因') +
                      ' ×' +
                      String(entry && entry.count !== undefined ? entry.count : 0),
                  ),
                )
              : h('span', { className: 'ds-muted' }, '本批没有记录未通过原因。'),
          ),
          run.notice ? h('div', { className: 'ds-note' }, run.notice) : null,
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
          run.status === 'failed' || run.status === 'interrupted'
            ? h('div', { className: 'ds-note' }, '本批未正常完成；技术诊断已收在左侧任务卡的「运行详情与诊断」中。')
            : null,
        )
      })()
    : null

  const HISTORY_PREVIEW = 5
  const hiddenHistoryCount = Math.max(0, selectedGroupRunsAsc.length - HISTORY_PREVIEW)
  const historyRuns =
    batchHistoryExpanded || hiddenHistoryCount === 0
      ? selectedGroupRunsAsc
      : selectedGroupRunsAsc.slice(hiddenHistoryCount)
  const historyNode = selectedGroup
    ? h(
        'div',
        { className: 'ds-batch-history', 'data-testid': 'batch-history' },
        h(
          'div',
          { className: 'ds-batch-history-head' },
          h('h4', null, '历史批次'),
          selectedGroupRunsAsc.length > HISTORY_PREVIEW
            ? h(
                'button',
                {
                  type: 'button',
                  className: 'btn mini',
                  'data-testid': 'batch-history-toggle',
                  'aria-expanded': batchHistoryExpanded ? 'true' : 'false',
                  onClick: () => setBatchHistoryExpanded((value) => !value),
                },
                batchHistoryExpanded
                  ? '收起，只看最近 5 批'
                  : '展开全部 ' + selectedGroupRunsAsc.length + ' 批（还有 ' + hiddenHistoryCount + ' 批）',
              )
            : null,
        ),
        hiddenHistoryCount > 0 && !batchHistoryExpanded
          ? h(
              'div',
              { className: 'ds-note', 'data-testid': 'batch-history-fold-note' },
              '已折叠最早 ' + hiddenHistoryCount + ' 批，下表只显示最近 5 批。',
            )
          : null,
        h(
          'div',
          { className: 'ds-note' },
          '逐批明细：点「第 N 批」切换上方详情；搜到 = 列表抓到，建卡 = 过初筛，合格 = 机器判为真需求，入库 = 真正写进库的条数。',
        ),
        h(
          'div',
          { className: 'ds-table-wrap' },
          h(
            'table',
            { className: 'ds-table ds-batch-history-table' },
            h(
              'thead',
              null,
              h(
                'tr',
                null,
                ['批次', '开始', '时长', '页', '搜到', '建卡', '合格', '入库', '停止原因', '状态', '线索'].map(
                  (label) => h('th', { key: label }, label),
                ),
              ),
            ),
            h(
              'tbody',
              null,
              historyRuns.map((run) => {
                const no = selectedGroupRunsAsc.indexOf(run) + 1
                const metrics = runBatchMetrics(run)
                const leadCount =
                  run.lead_count !== undefined && run.lead_count !== null
                    ? Number(run.lead_count || 0)
                    : metrics.ingested
                const isCurrent = run === selectedRun
                const hasBatch = Boolean(run.batch_id)
                const leadsDisabled = !(hasBatch && leadCount > 0)
                const pickRun = () => selectRun(String(run.run_id || ''))
                const openThisBatchRow = () => {
                  if (leadsDisabled) return
                  if (typeof props.onOpenBatch === 'function') {
                    props.onOpenBatch(
                      String(selectedGroup.taskId || ''),
                      String(run.batch_id),
                      String(run.run_id || ''),
                    )
                  } else {
                    openReviewFor(selectedGroup.taskId)
                  }
                }
                return h(
                  'tr',
                  {
                    key: String(run.run_id || no),
                    'data-testid': 'batch-row-' + String(run.run_id || no),
                    className: isCurrent ? 'selected' : '',
                  },
                  h(
                    'td',
                    null,
                    h(
                      'button',
                      {
                        type: 'button',
                        className: 'btn mini',
                        'data-testid': 'batch-pick-' + String(run.run_id || no),
                        'aria-pressed': isCurrent ? 'true' : 'false',
                        onClick: pickRun,
                      },
                      '第 ' + no + ' 批',
                    ),
                  ),
                  h('td', null, shortClock(run.started_at || run.created_at)),
                  h('td', null, runDurationText(run)),
                  h('td', null, metrics.loads === null ? '—' : String(metrics.loads)),
                  h('td', null, String(metrics.discovered)),
                  h('td', null, String(metrics.cards)),
                  h('td', null, String(metrics.qualified)),
                  h('td', null, String(metrics.ingested)),
                  h('td', null, runStopReason(run)),
                  h('td', null, h('span', { className: 'badge ' + runTone(run) }, runStatusText(run))),
                  h(
                    'td',
                    null,
                    h(
                      'button',
                      {
                        type: 'button',
                        className: 'btn mini',
                        'data-testid': 'batch-leads-' + String(run.run_id || no),
                        disabled: leadsDisabled,
                        title: leadsDisabled ? '这一批没有入库线索' : '只看这一批的线索',
                        onClick: (event) => {
                          if (event && event.stopPropagation) event.stopPropagation()
                          openThisBatchRow()
                        },
                      },
                      '本批线索',
                    ),
                  ),
                )
              }),
            ),
          ),
        ),
      )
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
                  'aria-expanded': showAllTasks ? 'true' : 'false',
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
          const countTail = running
            ? leads
              ? '已入库 ' + leads
              : '进行中'
            : pending > 0
              ? '待审 ' + pending
              : leads > 0
                ? '线索 ' + leads
                : '本批无合格线索'
          return h(
            'div',
            {
              key: group.taskId,
              className: 'jcard' + (isSelected ? ' on' : ''),
              role: 'button',
              tabIndex: 0,
              'aria-pressed': isSelected ? 'true' : 'false',
              'data-testid': 'task-card-' + group.taskId,
              onClick: () => selectTask(group.taskId),
              onKeyDown: (event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault()
                  selectTask(group.taskId)
                }
              },
            },
            h(
              'div',
              { className: 'jc-h' },
              h('span', { className: 'jc-dot' + (running ? ' on' : '') }),
              h('span', { className: 'jc-time' }, shortClock(latest.created_at)),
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
                { style: { marginLeft: 'auto' }, 'data-testid': 'task-counts-' + group.taskId },
                group.runs.length + ' 批 · ' + countTail,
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
        meta: '采集目标平台买家需求，按批次查看进度和审核线索。',
        right: props.onOpenReview
          ? h(
              'button',
              { type: 'button', className: 'btn', disabled: props.busy, onClick: () => openReviewFor('') },
              '去线索处理',
            )
          : null,
      }),
      readinessNode,
      scheduleBanner,
      h(SchedulePanel, {
        packs,
        readiness,
        selectedPackKey: props.selectedPackKey,
        preset: schedulePreset,
        scopeKey: props.scopeKey,
        busy: props.busy,
        switchingClient: props.switchingClient,
        setNotice: props.setNotice,
      }),
      composer,
    )
  }

  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '任务',
      meta: '采集目标平台买家需求，按批次查看进度和审核线索。',
      right: h(
        'button',
        {
          type: 'button',
          className: 'btn primary',
          'data-primary': 'true',
          'data-testid': 'new-task',
          disabled: props.busy || Boolean(activeRun),
          title: props.busy
            ? '正在刷新任务数据，请稍候'
            : activeRun
              ? '有任务正在运行，结束或停止后可新建任务'
              : '新建任务',
          onClick: beginNewTask,
        },
        '新建任务',
      ),
    }),
    readinessNode,
    scheduleBanner,
    h(SchedulePanel, {
      packs,
      readiness,
      selectedPackKey: props.selectedPackKey,
      preset: schedulePreset,
      scopeKey: props.scopeKey,
      busy: props.busy,
      switchingClient: props.switchingClient,
      setNotice: props.setNotice,
    }),
    activeBanner,
    h(
      'div',
      { className: 'split ds-task-split' },
      list,
      h(
        'div',
        { className: 'ds-task-right ds-col' },
        showComposer ? composer : h(React.Fragment, null, detail, historyNode),
      ),
    ),
  )
}

function clearArmedTimer(ref) {
  if (!ref) return
  const timer = ref.current
  ref.current = null
  if (timer !== null && timer !== undefined && typeof clearTimeout === 'function') {
    try {
      clearTimeout(timer)
    } catch (error) {
      // deterministic test stubs may not implement clearTimeout
    }
  }
}

function armConfirmTimer(ref, reset) {
  clearArmedTimer(ref)
  if (typeof setTimeout !== 'function') return
  const timer = setTimeout(() => {
    if (ref) ref.current = null
    reset()
  }, 6000)
  if (ref) ref.current = timer
  if (timer && typeof timer.unref === 'function') timer.unref()
}

function reviewClassificationKey(lead) {
  const analysis = leadAnalysisOf(lead)
  const raw = cleanLeadText(analysis.classification)
  return raw || 'unclassified'
}

function reviewClassificationLabel(key) {
  if (key === 'unclassified') return '未分类'
  return CLASSIFICATION_LABELS[key] || '其他类型'
}

function leadPackKeyForFilter(lead) {
  if (!lead || typeof lead !== 'object') return ''
  if (lead.pack && typeof lead.pack === 'object' && lead.pack.name) {
    return String(lead.pack.name) + (lead.pack.version ? '@' + String(lead.pack.version) : '')
  }
  if (lead.pack_name) {
    return String(lead.pack_name) + (lead.pack_version ? '@' + String(lead.pack_version) : '')
  }
  if (typeof lead.pack === 'string' && lead.pack) return lead.pack
  return ''
}

function leadPackName(lead) {
  const key = leadPackKeyForFilter(lead)
  return key ? key.split('@')[0] : ''
}

// 当前 DSH 实时界面：包筛选固定 4 项、不显示计数；行内包名用短名（设计/旅游/AI 视频）。
const PACK_SHORT_LABELS = { design: '设计', travel: '旅游', aivideo: 'AI 视频' }
const REVIEW_PACK_FILTERS = [
  { key: 'all', label: '全部' },
  { key: 'design', label: '设计' },
  { key: 'travel', label: '旅游' },
  { key: 'aivideo', label: 'AI 视频' },
]

function packShortLabelForLead(lead, packs) {
  const name = leadPackName(lead)
  if (!name) return lead ? packLabelForLead(lead, packs) : '行业包'
  return PACK_SHORT_LABELS[name] || packLabelForLead(lead, packs)
}

function leadMatchesPackFilter(lead, filterKey) {
  if (!lead || !filterKey || filterKey === 'all') return true
  return leadPackName(lead) === String(filterKey)
}

// 【live 引擎兼容】预览引擎可能仍是旧后端：忽略 ?scope=ran，且 /deliveries 不返回
// 展示字段。这里用 /runs 的 batch_id 集合 + 每条线索的批次归属（batches / first_batch_id）
// 在前端自算「跑过的批次」子集与派生 funnel；新后端返回 scope:'ran' 时仍走后端精确路径。
const RAN_LEADS_LIMIT = 500

function ranBatchIdsOf(runs) {
  const set = {}
  ;(Array.isArray(runs) ? runs : []).forEach((run) => {
    const batchId = String((run && run.batch_id) || '')
    if (batchId) set[batchId] = true
  })
  return set
}

function leadRanBatchesOf(lead) {
  if (!lead || typeof lead !== 'object') return []
  // New backend exposes first_batch_id (the exact column used by scope=ran);
  // old live engine only exposes batches[0]. Prefer first_batch_id when present.
  const first = String(lead.first_batch_id || '')
  if (first) return [first]
  const out = []
  const add = (value) => {
    const id = String(value || '')
    if (id && out.indexOf(id) < 0) out.push(id)
  }
  add(lead.batch_id)
  if (Array.isArray(lead.batches)) lead.batches.forEach(add)
  return out
}

function leadInRanBatches(lead, batchSet) {
  if (!batchSet) return true
  const batches = leadRanBatchesOf(lead)
  if (!batches.length) return false
  return batches.some((id) => Boolean(batchSet[id]))
}

// 旧引擎兜底的严格验收：/leads?limit=500 未截断，且每一条 lead 的 batches
// 数组都至少命中一个 runs 批次时，才可确认「跑过的批次 == 全量」并接受
// scope=ran 视图；缺 batches 或任一 lead 不在 runs 中一律按无法验证回退。
function leadHasRanBatch(lead, batchSet) {
  if (!lead || typeof lead !== 'object' || !Array.isArray(lead.batches) || !lead.batches.length) return false
  return lead.batches.some((id) => Boolean(batchSet[String(id || '')]))
}

function allLeadsInRanBatches(leads, batchSet) {
  return Array.isArray(leads) && leads.every((lead) => leadHasRanBatch(lead, batchSet))
}

function deriveRanFunnel(leads) {
  const funnel = {
    total_leads: 0,
    pending_review: 0,
    needs_rejudge: 0,
    unresolved: 0,
    rejected_auto: 0,
    rejected_human: 0,
    approved: 0,
    delivered_cards: 0,
    pending_push: 0,
    feedback: { A: 0, B: 0, C: 0, D: 0, pending_feedback: 0 },
  }
  ;(Array.isArray(leads) ? leads : []).forEach((lead) => {
    if (!lead || typeof lead !== 'object') return
    funnel.total_leads += 1
    const state = String(lead.state || '')
    if (state === 'pending_review') funnel.pending_review += 1
    else if (state === 'needs_rejudge') funnel.needs_rejudge += 1
    else if (state === 'unresolved' || state === 'decided_other') funnel.unresolved += 1
    else if (state === 'rejected_auto') funnel.rejected_auto += 1
    else if (state === 'rejected_human') funnel.rejected_human += 1
    else if (state === 'approved') {
      funnel.approved += 1
      const delivered = Number(lead.delivery_count || 0)
      if (delivered > 0) {
        funnel.delivered_cards += delivered
        const code = String(lead.feedback_code || '').toUpperCase()
        if (code === 'A' || code === 'B' || code === 'C' || code === 'D') funnel.feedback[code] += 1
        else funnel.feedback.pending_feedback += delivered
      } else if (!lead.withdrawn) {
        funnel.pending_push += 1
      }
    }
  })
  return funnel
}

const ARCHIVE_LEADS_LIMIT = 200
const ARCHIVE_DISPLAY_LIMIT = 200

function ReviewView(props) {
  const data = props.data || {}
  const packs = data.packs || []
  const queue = data.queue || { queue: [], count: 0 }
  const pending = data.leadsPending || []
  const taskFilter = String(props.taskFilter || '')
  const deliveries = data.deliveries || { items: [], targets: [] }
  const statusDoc = data.status && data.status.status ? data.status.status : {}
  const funnel = statusDoc.funnel || {}
  const runs = Array.isArray(data.runs) ? data.runs : []
  const scopeKey = String(props.scopeKey || '')
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
  const [tab, setTab] = React.useState('review')
  const [pushSub, setPushSub] = React.useState('unpushed')
  const [archiveSub, setArchiveSub] = React.useState('rejected')
  const [packFilter, setPackFilter] = React.useState('all')
  const [passArmed, setPassArmed] = React.useState(false)
  const [batchBusy, setBatchBusy] = React.useState(false)
  const [pushBatchConfirm, setPushBatchConfirm] = React.useState(false)
  const [pushBatchBusy, setPushBatchBusy] = React.useState(false)
  const passTimerRef = React.useRef ? React.useRef(null) : { current: null }
  const [focusPushCode, setFocusPushCode] = React.useState('')
  const [scopeMode, setScopeMode] = React.useState('all')
  const emptyRanState = () => ({ loading: false, loaded: false, error: '', status: null, deliveries: null, leads: [], derived: false, ranSet: null, note: '' })
  const [ranData, setRanData] = React.useState(emptyRanState)
  const [rangeError, setRangeError] = React.useState('')
  const [archiveState, setArchiveState] = React.useState({ loading: false, error: '', items: [], loaded: false, truncated: false })
  const [archiveTick, setArchiveTick] = React.useState(0)
  const focusPushNonce = props.focusPush && props.focusPush.nonce ? String(props.focusPush.nonce) : ''
  const [batchData, setBatchData] = React.useState({ loading: false, loaded: false, error: '', status: null, leads: [], deliveries: null })
  const [batchStage, setBatchStage] = React.useState('review')
  const [batchTick, setBatchTick] = React.useState(0)
  const [batchArchiveState, setBatchArchiveState] = React.useState({ loading: false, error: '', items: [], loaded: false, truncated: false })
  const [batchArchiveTick, setBatchArchiveTick] = React.useState(0)
  const [batchPassArmed, setBatchPassArmed] = React.useState(false)
  const batchPassTimerRef = React.useRef ? React.useRef(null) : { current: null }
  const focusBatchRaw = props.focusBatch && typeof props.focusBatch === 'object' ? props.focusBatch : null
  const focusBatchTaskId = focusBatchRaw && focusBatchRaw.taskId ? String(focusBatchRaw.taskId) : ''
  const focusBatchBatchId = focusBatchRaw && focusBatchRaw.batchId ? String(focusBatchRaw.batchId) : ''
  const focusBatchRunId = focusBatchRaw && focusBatchRaw.runId ? String(focusBatchRaw.runId) : ''
  const batchFocusActive = Boolean(focusBatchRaw && focusBatchTaskId && focusBatchBatchId)
  const reviewNonce = props.nonce === undefined ? 0 : Number(props.nonce) || 0

  React.useEffect(() => {
    return () => {
      clearArmedTimer(passTimerRef)
      clearArmedTimer(batchPassTimerRef)
    }
  }, [])
  React.useEffect(() => {
    setBatchStage('review')
    setBatchPassArmed(false)
    setBatchArchiveState({ loading: false, error: '', items: [], loaded: false, truncated: false })
    clearArmedTimer(batchPassTimerRef)
  }, [focusBatchTaskId, focusBatchBatchId, scopeKey])
  React.useEffect(() => {
    setBatchPassArmed(false)
    clearArmedTimer(batchPassTimerRef)
  }, [batchStage])
  React.useEffect(() => {
    if (!batchFocusActive) return undefined
    let cancelled = false
    const requestScope = scopeKey
    setBatchData((previous) => ({
      loading: true,
      loaded: previous.loaded,
      error: '',
      status: previous.status,
      leads: previous.leads,
      deliveries: previous.deliveries,
    }))
    Promise.all([
      requestJson(API + '/status' + withQuery('', { task_id: focusBatchTaskId, batch_id: focusBatchBatchId })),
      requestJson(
        API +
          '/leads' +
          withQuery('', {
            state: 'pending_review',
            task_id: focusBatchTaskId,
            batch_id: focusBatchBatchId,
            limit: 300,
          }),
      ),
      requestJson(API + '/deliveries'),
      requestJson(
        API +
          '/leads' +
          withQuery('', {
            state: 'approved',
            task_id: focusBatchTaskId,
            batch_id: focusBatchBatchId,
            limit: 500,
          }),
      ).catch(() => ({ ok: false, leads: [] })),
    ])
      .then((documents) => {
        if (cancelled) return
        if (requestScope && !documents.every((document) => responseScopeMatches(requestScope, document))) {
          setBatchData({
            loading: false,
            loaded: false,
            error: '响应作用域不匹配，已丢弃',
            status: null,
            leads: [],
            deliveries: null,
          })
          return
        }
        setBatchData({
          loading: false,
          loaded: true,
          error: '',
          status: documents[0] || null,
          leads: (documents[1] && documents[1].leads) || [],
          deliveries: enrichDeliveryDoc(documents[2] || null, documents[3] && documents[3].leads),
        })
      })
      .catch((failure) => {
        if (cancelled) return
        setBatchData({ loading: false, loaded: false, error: errorText(failure), status: null, leads: [], deliveries: null })
      })
    return () => {
      cancelled = true
    }
  }, [batchFocusActive, focusBatchTaskId, focusBatchBatchId, scopeKey, batchTick, reviewNonce])
  React.useEffect(() => {
    if (!batchFocusActive || batchStage !== 'archive') return undefined
    let cancelled = false
    const requestScope = scopeKey
    setBatchArchiveState((previous) => ({
      loading: true,
      error: '',
      items: previous.items,
      loaded: previous.loaded,
      truncated: previous.truncated,
    }))
    Promise.all([
      requestJson(
        API +
          '/leads' +
          withQuery('', {
            state: 'rejected_human',
            limit: ARCHIVE_LEADS_LIMIT,
            task_id: focusBatchTaskId,
            batch_id: focusBatchBatchId,
          }),
      ),
      requestJson(
        API +
          '/leads' +
          withQuery('', {
            state: 'rejected_auto',
            limit: ARCHIVE_LEADS_LIMIT,
            task_id: focusBatchTaskId,
            batch_id: focusBatchBatchId,
          }),
      ),
    ])
      .then((documents) => {
        if (cancelled) return
        if (requestScope && !documents.every((document) => responseScopeMatches(requestScope, document))) {
          setBatchArchiveState({ loading: false, error: '响应作用域不匹配，已丢弃', items: [], loaded: true, truncated: false })
          return
        }
        let truncated = false
        const merged = []
        const seen = {}
        documents.forEach((document) => {
          const leads = (document && document.leads) || []
          if (leads.length >= ARCHIVE_LEADS_LIMIT) truncated = true
          leads.forEach((lead) => {
            if (!lead || typeof lead !== 'object') return
            const key = String(lead.lead_code || lead.lead_id || '')
            if (key && seen[key]) return
            if (key) seen[key] = true
            merged.push(lead)
          })
        })
        setBatchArchiveState({ loading: false, error: '', items: merged, loaded: true, truncated })
      })
      .catch((failure) => {
        if (cancelled) return
        setBatchArchiveState({ loading: false, error: errorText(failure), items: [], loaded: false, truncated: false })
      })
    return () => {
      cancelled = true
    }
  }, [batchFocusActive, batchStage, focusBatchTaskId, focusBatchBatchId, scopeKey, batchArchiveTick, reviewNonce])

  React.useEffect(() => {
    return () => {
      clearArmedTimer(passTimerRef)
    }
  }, [])
  React.useEffect(() => {
    setTab('review')
    setPushSub('unpushed')
    setArchiveSub('rejected')
    setPackFilter('all')
    setPassArmed(false)
    setPushBatchConfirm(false)
    setFocusPushCode('')
    setScopeMode('all')
    setRanData(emptyRanState())
    setRangeError('')
    setArchiveState({ loading: false, error: '', items: [], loaded: false, truncated: false })
  }, [scopeKey])
  React.useEffect(() => {
    if (!props.focusPush) return
    setTab('push')
    setPushSub(props.focusPush.pushSub || 'unpushed')
    setFocusPushCode(String(props.focusPush.leadCode || ''))
  }, [focusPushNonce])
  React.useEffect(() => {
    setPassArmed(false)
    setPushBatchConfirm(false)
    clearArmedTimer(passTimerRef)
  }, [tab, pushSub, archiveSub, packFilter, taskFilter, scopeKey])

  // 当前 DSH 实时界面顶部 focusbar「只看跑过的批次」：只读 GET /status、/deliveries、/leads（scope=ran），
  // 管线 / tabs / 胶囊 / 列表全部按该范围重算；失败时恢复显示全部历史并诚实提示。
  // 【live 引擎兼容】旧后端忽略 ?scope=ran（响应无 scope:'ran'）时，用 /runs 的 batch_id 集合
  // + /leads?limit=500 全部线索的 batches 归属严格核验：仅当未截断且每条线索都命中 runs
  // （ran == 全量）才接受 scope=ran 响应为合法 ran 视图；无线程批次、截断、缺 batches
  // 或有线索不在 runs 中时诚实回退到全部历史并说明，不把全量或部分子集冒充 ran。
  React.useEffect(() => {
    if (scopeMode !== 'ran') return undefined
    if (ranData.loaded && !ranData.error) return undefined
    let cancelled = false
    const requestScope = scopeKey
    setRanData({ loading: true, loaded: false, error: '', status: null, deliveries: null, leads: [], derived: false, ranSet: null })
    Promise.all([
      requestJson(API + '/status' + withQuery('', { scope: 'ran' })),
      requestJson(API + '/deliveries' + withQuery('', { scope: 'ran' })),
      requestJson(API + '/leads' + withQuery('', { state: 'pending_review', limit: 300, scope: 'ran' })),
      requestJson(
        API + '/leads' + withQuery('', { state: 'approved', limit: 500, scope: 'ran' }),
      ).catch(() => ({ ok: false, leads: [] })),
    ])
      .then(async (documents) => {
        if (cancelled) return
        if (requestScope && !documents.every((document) => responseScopeMatches(requestScope, document))) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError('响应作用域不匹配，已丢弃并恢复显示全部历史。')
          return
        }
        const statusDoc = documents[0]
        const deliveriesDoc = documents[1]
        const pendingDoc = documents[2]
        const approvedDoc = documents[3]
        if (!statusDoc) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError('当前引擎未提供「只看跑过的批次」范围，已恢复显示全部历史。')
          return
        }
        if (statusDoc.scope === 'ran') {
          setRanData({
            loading: false,
            loaded: true,
            error: '',
            status: statusDoc,
            deliveries: enrichDeliveryDoc(deliveriesDoc, approvedDoc && approvedDoc.leads),
            leads: (pendingDoc && pendingDoc.leads) || [],
            derived: false,
            ranSet: null,
          })
          return
        }
        // 旧引擎兼容路径：/runs 批次集合 + /leads 批次归属自算。
        let runsList = runs
        if (!runsList.length) {
          const runsDoc = await requestJson(API + '/runs')
          if (cancelled) return
          if (requestScope && !responseScopeMatches(requestScope, runsDoc)) {
            setRanData(emptyRanState())
            setScopeMode('all')
            setRangeError('响应作用域不匹配，已丢弃并恢复显示全部历史。')
            return
          }
          runsList = (runsDoc && runsDoc.runs) || []
        }
        const ranSet = ranBatchIdsOf(runsList)
        if (!Object.keys(ranSet).length) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError('当前引擎未提供「只看跑过的批次」范围（没有可用的运行批次），已恢复显示全部历史。')
          return
        }
        const allDoc = await requestJson(API + '/leads' + withQuery('', { limit: RAN_LEADS_LIMIT }))
        if (cancelled) return
        if (requestScope && !responseScopeMatches(requestScope, allDoc)) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError('响应作用域不匹配，已丢弃并恢复显示全部历史。')
          return
        }
        const allRows = allDoc && Array.isArray(allDoc.leads) ? allDoc.leads : null
        if (!allRows) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError('只看跑过的批次读取失败：线索列表响应无效；已恢复显示全部历史。')
          return
        }
        if (allRows.length >= RAN_LEADS_LIMIT) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError(
            '当前引擎未提供「只看跑过的批次」精确范围（线索超过 ' +
              RAN_LEADS_LIMIT +
              ' 条上限，无法完整自算），已恢复显示全部历史。',
          )
          return
        }
        if (!allLeadsInRanBatches(allRows, ranSet)) {
          setRanData(emptyRanState())
          setScopeMode('all')
          setRangeError(
            '当前引擎未提供「只看跑过的批次」精确范围（无法确认全部线索都属于跑过的批次），已恢复显示全部历史。',
          )
          return
        }
        // 未截断且全部 lead 的 batches 都命中 runs 批次（ran == 全量）：接受本次
        // scope=ran 响应为合法 ran 视图，不二次过滤、不把全量冒充 ran。
        const baseStatus =
          statusDoc && statusDoc.status && typeof statusDoc.status === 'object' ? statusDoc.status : {}
        const acceptedStatus =
          baseStatus.funnel && baseStatus.funnel.total_leads !== undefined
            ? statusDoc
            : Object.assign({}, statusDoc, {
                status: Object.assign({}, baseStatus, { funnel: deriveRanFunnel(allRows) }),
              })
        setRanData({
          loading: false,
          loaded: true,
          error: '',
          status: acceptedStatus,
          deliveries: enrichDeliveryDoc(deliveriesDoc, approvedDoc && approvedDoc.leads),
          leads: (pendingDoc && pendingDoc.leads) || [],
          derived: true,
          ranSet: ranSet,
        })
      })
      .catch((failure) => {
        if (cancelled) return
        setRanData(emptyRanState())
        setScopeMode('all')
        setRangeError('只看跑过的批次读取失败：' + errorText(failure) + '；已恢复显示全部历史。')
      })
    return () => {
      cancelled = true
    }
  }, [scopeMode, scopeKey, archiveTick])

  const ranActive = scopeMode === 'ran' && ranData.loaded && !ranData.error
  const effectiveStatusDoc = ranActive && ranData.status && ranData.status.status ? ranData.status.status : statusDoc
  const funnelNow = effectiveStatusDoc.funnel || {}
  const effectiveDeliveries = ranActive && ranData.deliveries ? ranData.deliveries : deliveries
  const deliveryItemsAll = Array.isArray(effectiveDeliveries.items) ? effectiveDeliveries.items : []
  const deliveryItems = taskFilter
    ? deliveryItemsAll.filter((item) => String((item && item.task_id) || '') === taskFilter)
    : deliveryItemsAll
  const pendingAll = ranActive
    ? Array.isArray(ranData.leads)
      ? ranData.leads
      : []
    : Array.isArray(pending)
      ? pending
      : []
  const visiblePending = taskFilter
    ? pendingAll.filter((lead) => String((lead && lead.task_id) || '') === taskFilter)
    : pendingAll
  const feedback = funnelNow.feedback || {}

  React.useEffect(() => {
    if (tab !== 'sent') return undefined
    if (scopeMode === 'ran' && !ranActive) return undefined
    let cancelled = false
    const requestScope = scopeKey
    const scopeQuery = ranActive ? { scope: 'ran' } : {}
    setArchiveState((previous) => ({ loading: true, error: '', items: previous.items, loaded: previous.loaded, truncated: previous.truncated }))
    Promise.all([
      requestJson(
        API +
          '/leads' +
          withQuery('', Object.assign({ state: 'rejected_human', limit: ARCHIVE_LEADS_LIMIT, task_id: taskFilter }, scopeQuery)),
      ),
      requestJson(
        API +
          '/leads' +
          withQuery('', Object.assign({ state: 'rejected_auto', limit: ARCHIVE_LEADS_LIMIT, task_id: taskFilter }, scopeQuery)),
      ),
    ])
      .then((documents) => {
        if (cancelled) return
        if (requestScope && !documents.every((document) => responseScopeMatches(requestScope, document))) {
          setArchiveState({ loading: false, error: '响应作用域不匹配，已丢弃', items: [], loaded: true, truncated: false })
          return
        }
        let truncated = false
        const merged = []
        const seen = {}
        documents.forEach((document) => {
          const leads = (document && document.leads) || []
          if (leads.length >= ARCHIVE_LEADS_LIMIT) truncated = true
          leads.forEach((lead) => {
            if (!lead || typeof lead !== 'object') return
            const key = String(lead.lead_code || lead.lead_id || '')
            if (key && seen[key]) return
            if (key) seen[key] = true
            merged.push(lead)
          })
        })
        // 旧引擎忽略 scope=ran：归档列表按已自算的批次集合在本地过滤，保证「已结束」计数一致。
        const scopedMerged =
          ranActive && ranData.derived && ranData.ranSet
            ? merged.filter((lead) => leadInRanBatches(lead, ranData.ranSet))
            : merged
        setArchiveState({ loading: false, error: '', items: scopedMerged, loaded: true, truncated })
      })
      .catch((failure) => {
        if (cancelled) return
        setArchiveState({ loading: false, error: errorText(failure), items: [], loaded: false, truncated: false })
      })
    return () => {
      cancelled = true
    }
  }, [tab, taskFilter, scopeKey, archiveTick, scopeMode, ranActive])

  const pickTab = (next) => {
    setTab(next)
    if (next === 'push') setPushSub('unpushed')
    if (next === 'sent') setArchiveSub('rejected')
    setFocusPushCode('')
  }
  const pickPushSub = (next) => {
    setPushSub(next)
    setFocusPushCode('')
  }
  const pickArchiveSub = (next) => {
    setArchiveSub(next)
  }
  const toggleFocusScope = () => {
    if (ranData.loading) return
    setRangeError('')
    setScopeMode(scopeMode === 'ran' ? 'all' : 'ran')
  }
  const queueCount = Number(queue.count || 0)
  const pendingCount =
    funnelNow.pending_review !== undefined && funnelNow.pending_review !== null
      ? Number(funnelNow.pending_review || 0)
      : pendingAll.length
  const pushCount =
    funnelNow.pending_push !== undefined && funnelNow.pending_push !== null
      ? Number(funnelNow.pending_push || 0)
      : deliveryItems.filter(
          (item) =>
            item.status === 'awaiting_authorize' ||
            item.status === 'pending_execute' ||
            item.status === 'sending' ||
            item.status === 'failed' ||
            item.status === 'needs_reconcile' ||
            item.status === 'revoked' ||
            item.status === 'blocked',
        ).length
  const approvedCount = Number(funnelNow.approved || 0)
  const funnelHasRejected = funnelNow.rejected_human !== undefined || funnelNow.rejected_auto !== undefined
  const rejectedCount = funnelHasRejected
    ? Number(funnelNow.rejected_human || 0) + Number(funnelNow.rejected_auto || 0)
    : archiveState.items.length
  const itemFeedbackCounts = { A: 0, B: 0, C: 0, D: 0, pending: 0 }
  deliveryItems.forEach((item) => {
    if (!item || typeof item !== 'object') return
    const code = deliveryFeedbackCode(item)
    if (code === 'A' || code === 'B' || code === 'C' || code === 'D') itemFeedbackCounts[code] += 1
    else if (item.status === 'delivered') itemFeedbackCounts.pending += 1
  })
  const feedbackNumber = (key, fallback) =>
    feedback[key] !== undefined && feedback[key] !== null ? Number(feedback[key] || 0) : fallback
  const contactedCount = feedbackNumber('A', itemFeedbackCounts.A)
  const notContactedCount = feedbackNumber('B', itemFeedbackCounts.B)
  const notInterestedCount = feedbackNumber('C', itemFeedbackCounts.C)
  const dealCount = feedbackNumber('D', itemFeedbackCounts.D)
  const taskPushCounts = taskFilter ? pushSubCountsOf(deliveryItems) : null
  const effectivePushCount = taskPushCounts ? taskPushCounts.unpushed : pushCount
  const deliveredRecordCount = deliveredEntriesOf(
    effectiveDeliveries,
    taskFilter,
    'all',
    runs,
    packs,
  ).length
  const effectivePushedCount = deliveredRecordCount
  const effectiveContactedCount = taskPushCounts ? taskPushCounts.contacted : contactedCount
  const pushTotal = effectivePushCount + effectivePushedCount
  const archiveCount = rejectedCount + notContactedCount + notInterestedCount + dealCount
  const historyTotal =
    funnel.total_leads !== undefined && funnel.total_leads !== null
      ? Number(funnel.total_leads || 0)
      : pending.length + Number(funnel.approved || 0) + Number(funnel.rejected_human || 0) + Number(funnel.rejected_auto || 0)
  const totalLeads =
    funnelNow.total_leads !== undefined && funnelNow.total_leads !== null
      ? Number(funnelNow.total_leads || 0)
      : pendingAll.length + approvedCount + rejectedCount
  const focusText = ranActive
    ? '只看实际跑过的批次：' + totalLeads + ' 条（历史 ' + historyTotal + ' 条已隐藏）'
    : scopeMode === 'ran'
      ? '只看实际跑过的批次：载入中…（历史 ' + historyTotal + ' 条）'
      : '正在显示全部历史：' + historyTotal + ' 条'

  const rows = visiblePending.filter((lead) => leadMatchesPackFilter(lead, packFilter))
  const resetBatchArmed = () => {
    setPassArmed(false)
    clearArmedTimer(passTimerRef)
  }
  const postReview = (lead, decision, reasonText) => {
    const body = {
      actor: 'human',
      scope: 'review_only',
      decision,
      task_id: lead.task_id,
      content_revision: lead.content_revision,
    }
    if (decision === 'reject') {
      body.reason_code = 'human_reject'
      body.reason_text = reasonText || ''
    }
    return requestJson(API + '/leads/' + encodeURIComponent(lead.lead_code) + '/review', {
      method: 'POST',
      body,
    })
  }
  const runBatchPass = () => {
    if (busy || batchBusy) return
    const targets = rows.filter((lead) => lead && lead.lead_code)
    if (!targets.length || typeof props.act !== 'function') return
    setBatchBusy(true)
    resetBatchArmed()
    Promise.resolve(
      props.act(
        () => Promise.all(targets.map((lead) => postReview(lead, 'pass', ''))),
        (documents) => {
          const count = Array.isArray(documents) ? documents.length : targets.length
          return '已批量通过 ' + count + ' 条：仅记录审核结论并进入待推送（不会自动外发）'
        },
      ),
    ).then(() => {
      setBatchBusy(false)
    })
  }
  const armPass = () => {
    if (busy || batchBusy || !rows.length) return
    if (passArmed) {
      runBatchPass()
      return
    }
    setPassArmed(true)
    armConfirmTimer(passTimerRef, () => setPassArmed(false))
  }

  const unpushedRowsForBatch = deliveryItems
    .filter((item) => deliveryMatchesPushSub(item, 'unpushed'))
    .filter((item) => packFilter === 'all' || pushItemPack(item, runs, packs).key === String(packFilter))
  const batchPushRows = unpushedRowsForBatch.slice(0, 10)
  const batchPushN = batchPushRows.length
  const openBatchPush = () => {
    if (busy || pushBatchBusy || !batchPushN) return
    setPushBatchConfirm(true)
  }
  const runBatchPush = () => {
    if (busy || pushBatchBusy || !batchPushRows.length || typeof props.act !== 'function') return
    const targetId =
      (effectiveDeliveries.targets && effectiveDeliveries.targets[0] && effectiveDeliveries.targets[0].id) ||
      'simulated_local'
    const targets = batchPushRows.filter((item) => item && item.lead_code && item.content_revision)
    if (!targets.length) return
    setPushBatchBusy(true)
    Promise.resolve(
      props.act(
        () =>
          Promise.all(
            targets.map((item) =>
              requestJson(API + '/deliveries/authorize', {
                method: 'POST',
                body: {
                  actor: 'human',
                  confirm: true,
                  lead_code: item.lead_code,
                  target: targetId,
                  scope: 'im_card',
                  content_revision: item.content_revision,
                },
              }),
            ),
          ),
        (documents) => {
          const count = Array.isArray(documents) ? documents.length : targets.length
          return '已批量本地模拟推送 ' + count + ' 条（无真实外发）'
        },
      ),
    ).then(() => {
      setPushBatchBusy(false)
      setPushBatchConfirm(false)
    })
  }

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
  const feedbackArchiveLeads = deliveryItemsAll
    .filter((item) => {
      const code = deliveryFeedbackCode(item)
      if (code !== 'B' && code !== 'C' && code !== 'D') return false
      if (taskFilter && String((item && item.task_id) || '') !== taskFilter) return false
      return true
    })
    .map((item) => deliveryItemToLead(item, runs))
    .filter(Boolean)
  const rejectedArchiveLeads = (archiveState.items || []).filter((lead) => {
    if (taskFilter && String((lead && lead.task_id) || '') !== taskFilter) return false
    return true
  })
  const countFeedbackLeads = (code) =>
    feedbackArchiveLeads.filter((lead) => String(lead.feedback_code || '').toUpperCase() === code).length
  const archiveScopeLoaded = archiveState.loaded && !archiveState.error
  const countText = (value) => (value === null || value === undefined ? '—' : String(value))
  const archiveSubCounts = archiveState.error
    ? { rejected: null, B: null, C: null, D: null }
    : taskFilter
      ? {
          rejected: archiveScopeLoaded ? rejectedArchiveLeads.length : null,
          B: countFeedbackLeads('B'),
          C: countFeedbackLeads('C'),
          D: countFeedbackLeads('D'),
        }
      : {
          rejected: funnelHasRejected ? rejectedCount : archiveScopeLoaded ? rejectedArchiveLeads.length : null,
          B: feedbackNumber('B', itemFeedbackCounts.B),
          C: feedbackNumber('C', itemFeedbackCounts.C),
          D: feedbackNumber('D', itemFeedbackCounts.D),
        }
  const archiveSubParts = [archiveSubCounts.rejected, archiveSubCounts.B, archiveSubCounts.C, archiveSubCounts.D]
  const archiveSubTotal = archiveSubParts.some((value) => value === null)
    ? null
    : archiveSubParts.reduce((sum, value) => sum + value, 0)
  const archiveStepCount = archiveSubTotal !== null ? archiveSubTotal : archiveState.error ? null : archiveCount
  const archiveBaseRows =
    archiveSub === 'rejected'
      ? rejectedArchiveLeads
      : archiveSub === 'B' || archiveSub === 'C' || archiveSub === 'D'
        ? feedbackArchiveLeads.filter((lead) => String(lead.feedback_code || '').toUpperCase() === archiveSub)
        : rejectedArchiveLeads
  const archivePackFiltered = archiveBaseRows.filter((lead) => leadMatchesPackFilter(lead, packFilter))
  const archiveRows = archivePackFiltered.slice(0, ARCHIVE_DISPLAY_LIMIT)
  const funnelArchiveSubTotal =
    archiveSub === 'rejected'
      ? funnelHasRejected
        ? rejectedCount
        : null
      : archiveSub === 'B'
        ? feedback.B !== undefined && feedback.B !== null
          ? Number(feedback.B || 0)
          : null
        : archiveSub === 'C'
          ? feedback.C !== undefined && feedback.C !== null
            ? Number(feedback.C || 0)
            : null
          : archiveSub === 'D'
            ? feedback.D !== undefined && feedback.D !== null
              ? Number(feedback.D || 0)
              : null
            : null
  const archiveTotalForBar =
    taskFilter || packFilter !== 'all'
      ? archivePackFiltered.length
      : funnelArchiveSubTotal !== null
        ? funnelArchiveSubTotal
        : archivePackFiltered.length
  const autoRejectedTotal =
    taskFilter || packFilter !== 'all'
      ? archivePackFiltered.filter((lead) => lead && lead.state === 'rejected_auto').length
      : funnelNow.rejected_auto !== undefined && funnelNow.rejected_auto !== null
        ? Number(funnelNow.rejected_auto || 0)
        : archiveBaseRows.filter((lead) => lead && lead.state === 'rejected_auto').length
  const archiveEmptyHint = (sub) => {
    if (sub === 'rejected') return '还没有归档的线索。拒绝，或回执 B/C/D 后会归档。'
    if (sub === 'B') return '还没有「未联系」的线索。记回执 B 后出现在这里。'
    if (sub === 'C') return '还没有「不感兴趣」的线索。记回执 C 后出现在这里。'
    if (sub === 'D') return '还没有「已成单」的线索。记回执 D 后出现在这里。'
    return '还没有归档的线索。拒绝，或回执 B/C/D 后会归档。'
  }

  const steps = [
    { key: 'collect', label: '采集入库', n: totalLeads, on: false, go: null },
    {
      key: 'audit',
      label: '待审核',
      n: taskFilter ? visiblePending.length : pendingCount,
      on: tab === 'review',
      go: () => pickTab('review'),
    },
    {
      key: 'unpushed',
      label: '待推送',
      n: effectivePushCount,
      on: tab === 'push' && pushSub === 'unpushed',
      go: () => {
        pickTab('push')
        pickPushSub('unpushed')
      },
    },
    {
      key: 'sent',
      label: '已推送',
      n: effectivePushedCount,
      on: tab === 'push' && pushSub === 'sent',
      go: () => {
        pickTab('push')
        pickPushSub('sent')
      },
    },
    {
      key: 'contacted',
      label: '已联系',
      n: effectiveContactedCount,
      on: tab === 'push' && pushSub === 'contacted',
      go: () => {
        pickTab('push')
        pickPushSub('contacted')
      },
    },
    {
      key: 'archive',
      label: '已归档',
      n: archiveStepCount,
      on: tab === 'sent',
      go: () => pickTab('sent'),
    },
  ]
  const tabButton = (id, label, count) =>
    h(
      'button',
      {
        type: 'button',
        role: 'tab',
        'aria-selected': tab === id ? 'true' : 'false',
        className: tab === id ? 'on' : '',
        'data-testid': 'review-tab-' + id,
        onClick: () => pickTab(id),
      },
      h('span', null, label),
      h('span', { className: 'n' }, countText(count)),
    )
  const headRight =
    tab === 'review'
      ? h(
          'button',
          {
            type: 'button',
            className: 'btn',
            'data-testid': 'batch-pass',
            disabled: busy || batchBusy || !rows.length,
            title: !rows.length
              ? '当前筛选没有待审核线索'
              : passArmed
                ? '再点一次确认批量通过；仅记录审核结论并进入跟进中，不会自动发卡'
                : '批量通过当前筛选的待审核线索；点一次后需再次确认，通过后进入跟进中，不会自动发卡',
            onClick: armPass,
          },
          batchBusy
            ? '批量处理中…'
            : passArmed
              ? '确认通过 ' + rows.length + ' 条（不自动发卡）'
              : '批量通过（不自动发卡）',
        )
      : tab === 'push' && pushSub === 'unpushed' && batchPushN > 0
        ? h(
            'button',
            {
              type: 'button',
              className: 'btn primary',
              'data-primary': 'true',
              'data-testid': 'batch-push',
              disabled: busy || pushBatchBusy || !batchPushN,
              title: !batchPushN
                ? '当前筛选没有待推送线索'
                : '批量推送当前筛选的前 ' + batchPushN + ' 条待推送线索（仅本地模拟，不会真实外发）',
              onClick: openBatchPush,
            },
            '批量推送（最多 ' + batchPushN + ' 条）',
          )
        : null
  const pushViewData = ranActive ? Object.assign({}, data, { deliveries: effectiveDeliveries }) : data
  const machineNote =
    !archiveState.error && archiveSub === 'rejected' && autoRejectedTotal > 0
      ? h(
          'div',
          { className: 'ds-machine-note', 'data-testid': 'archive-machine-note' },
          '本页含 ' + autoRejectedTotal + ' 条机器初筛未通过的线索（未进腾讯表，也不是人工拒绝）。',
        )
      : null
  const overflowBar =
    !archiveState.error && archiveTotalForBar > ARCHIVE_DISPLAY_LIMIT
      ? h(
          'div',
          { className: 'ds-overflow-bar', 'data-testid': 'archive-truncated' },
          '共 ' + archiveTotalForBar + ' 条 · 已显示前 ' + ARCHIVE_DISPLAY_LIMIT + ' 条',
        )
      : null

  const packFilterChips = (testidPrefix) => [
    h('span', { className: 'flabel', key: 'flabel' }, '包'),
    REVIEW_PACK_FILTERS.map((entry) =>
      h(
        'button',
        {
          key: entry.key,
          type: 'button',
          className: packFilter === entry.key ? 'on' : '',
          'aria-pressed': packFilter === entry.key ? 'true' : 'false',
          'data-testid': testidPrefix + entry.key,
          onClick: () => setPackFilter(entry.key),
        },
        entry.label,
      ),
    ),
  ]

  // ── 本批线索 focus（从任务页某批进入；只读 GET /status?task_id&batch_id、/leads、/deliveries，
  // 已归档环节懒加载 rejected_human/rejected_auto；不展示原文正文、无复选框、无 tabs/筛选/表头）──
  const batchStatusDoc = batchData.status && batchData.status.status ? batchData.status.status : {}
  const batchFunnel = batchStatusDoc.funnel || {}
  const batchFeedback = batchFunnel.feedback || {}
  const batchEscalation = escalationAlertOf(batchStatusDoc)
  const batchRawDeliveries =
    batchData.deliveries && Array.isArray(batchData.deliveries.items) ? batchData.deliveries.items : []
  const batchDeliveries = batchRawDeliveries.filter((item) => {
    if (!item || typeof item !== 'object') return false
    const itemBatch = String(item.batch_id || '')
    if (itemBatch) return itemBatch === focusBatchBatchId
    return String(item.task_id || '') === focusBatchTaskId
  })
  const batchPendingRows = (Array.isArray(batchData.leads) ? batchData.leads : []).filter((lead) => {
    if (!lead || typeof lead !== 'object') return false
    const state = lead.state === undefined || lead.state === null ? 'pending_review' : String(lead.state)
    if (state !== 'pending_review') return false
    if (lead.task_id && String(lead.task_id) !== focusBatchTaskId) return false
    return true
  })
  const batchCountFrom = (value, fallback) =>
    value !== undefined && value !== null && Number.isFinite(Number(value)) ? Number(value) : fallback
  const batchPendingCount = batchCountFrom(batchFunnel.pending_review, batchPendingRows.length)
  const batchUnpushedItems = batchDeliveries.filter((item) => deliveryMatchesPushSub(item, 'unpushed'))
  const batchSentItems = batchDeliveries.filter((item) => deliveryMatchesPushSub(item, 'sent'))
  const batchContactedItems = batchDeliveries.filter((item) => deliveryMatchesPushSub(item, 'contacted'))
  const batchFeedbackItems = batchDeliveries.filter((item) => {
    const code = deliveryFeedbackCode(item)
    return code === 'B' || code === 'C' || code === 'D'
  })
  const batchRejectedCount =
    batchCountFrom(batchFunnel.rejected_human, 0) + batchCountFrom(batchFunnel.rejected_auto, 0)
  const batchNotContactedCount = batchCountFrom(
    batchFeedback.B,
    batchFeedbackItems.filter((item) => deliveryFeedbackCode(item) === 'B').length,
  )
  const batchNotInterestedCount = batchCountFrom(
    batchFeedback.C,
    batchFeedbackItems.filter((item) => deliveryFeedbackCode(item) === 'C').length,
  )
  const batchDealCount = batchCountFrom(
    batchFeedback.D,
    batchFeedbackItems.filter((item) => deliveryFeedbackCode(item) === 'D').length,
  )
  const batchArchiveCount =
    batchRejectedCount + batchNotContactedCount + batchNotInterestedCount + batchDealCount
  const batchUnpushedCount = batchCountFrom(batchFunnel.pending_push, batchUnpushedItems.length)
  const batchSentCount = batchCountFrom(batchFeedback.pending_feedback, batchSentItems.length)
  const batchContactedCount = batchCountFrom(batchFeedback.A, batchContactedItems.length)
  const batchTotal = batchCountFrom(
    batchFunnel.total_leads,
    batchPendingCount + batchUnpushedCount + batchSentCount + batchContactedCount + batchArchiveCount,
  )
  const batchStageSum =
    batchPendingCount + batchUnpushedCount + batchSentCount + batchContactedCount + batchArchiveCount
  const batchStageDelta = batchTotal - batchStageSum
  const batchTargets = batchStage === 'review' ? batchPendingRows.filter((lead) => lead && lead.lead_code) : []
  const runBatchPassHere = () => {
    if (busy || batchBusy) return
    if (!batchTargets.length || typeof props.act !== 'function') return
    setBatchBusy(true)
    setBatchPassArmed(false)
    clearArmedTimer(batchPassTimerRef)
    Promise.resolve(
      props.act(
        () => Promise.all(batchTargets.map((lead) => postReview(lead, 'pass', ''))),
        (documents) => {
          const count = Array.isArray(documents) ? documents.length : batchTargets.length
          return '已批量通过 ' + count + ' 条：仅记录审核结论并进入待推送（不会自动外发）'
        },
      ),
    ).then(() => {
      setBatchBusy(false)
      setBatchTick((value) => value + 1)
    })
  }
  const armBatchPass = () => {
    if (busy || batchBusy || batchStage !== 'review' || !batchTargets.length) return
    if (batchPassArmed) {
      runBatchPassHere()
      return
    }
    setBatchPassArmed(true)
    armConfirmTimer(batchPassTimerRef, () => setBatchPassArmed(false))
  }
  const batchHeadRight = h(
    'button',
    {
      type: 'button',
      className: 'btn',
      'data-testid': 'batch-pass',
      disabled: busy || batchBusy || batchStage !== 'review' || !batchTargets.length,
      title:
        batchStage !== 'review'
          ? '仅待审核环节可批量通过；已归档不可批量通过'
          : !batchTargets.length
            ? '这一批没有待审核线索'
            : batchPassArmed
              ? '再点一次确认批量通过；仅记录审核结论并进入跟进中，不会自动发卡'
              : '批量通过本批待审核线索；点一次后需再次确认，通过后进入跟进中，不会自动发卡',
      onClick: armBatchPass,
    },
    batchBusy
      ? '批量处理中…'
      : batchPassArmed
        ? '确认通过 ' + batchTargets.length + ' 条（不自动发卡）'
        : '批量通过（不自动发卡）',
  )
  const batchSteps = [
    { key: 'collect', label: '采集入库', n: batchTotal, go: null },
    { key: 'audit', stageKey: 'review', label: '待审核', n: batchPendingCount, go: () => setBatchStage('review') },
    { key: 'unpushed', label: '待推送', n: batchUnpushedCount, go: () => setBatchStage('unpushed') },
    { key: 'sent', label: '已推送', n: batchSentCount, go: () => setBatchStage('sent') },
    { key: 'contacted', label: '已联系', n: batchContactedCount, go: () => setBatchStage('contacted') },
    { key: 'archive', label: '已归档', n: batchArchiveCount, go: () => setBatchStage('archive') },
  ]
  const batchRowNode = (lead, opts) => {
    const code = String(lead.lead_code || '')
    const summary = opts.summary !== undefined ? opts.summary : leadFlowSummary(lead)
    const open = () => openLead(lead)
    return h(
      'div',
      {
        key: lead.lead_id || code || opts.key,
        className: 'row flow clickable ds-flow-row-row',
        role: 'button',
        tabIndex: 0,
        'data-testid': 'batch-flow-' + code,
        onClick: open,
        onKeyDown: (event) => {
          if (event && (event.key === 'Enter' || event.key === ' ')) {
            event.preventDefault()
            open()
          }
        },
      },
      h('span', { className: 'ds-flow-code' }, code),
      h(
        'span',
        { className: 'cell' },
        h('span', { className: 'packdot', 'data-pack': leadPackName(lead) }),
        h('span', { className: 'packname' }, packShortLabelForLead(lead, packs)),
      ),
      h(
        'span',
        { className: 't ds-flow-copy' },
        h('b', { title: leadTitle(lead), 'data-testid': 'batch-flow-title-' + code }, leadTitle(lead)),
        summary
          ? h(
              'span',
              { className: 'ds-flow-summary', title: summary, 'data-testid': 'batch-flow-summary-' + code },
              summary,
            )
          : null,
      ),
      h(
        'span',
        { className: 'ds-flow-statuses' },
        h(
          'span',
          { className: 'badge ' + (opts.tone || ''), 'data-testid': 'batch-flow-status-' + code },
          opts.badge,
        ),
      ),
      h(
        'button',
        {
          type: 'button',
          className: 'nextstep',
          'data-testid': 'batch-flow-next-' + code,
          onClick: (event) => {
            if (event && event.stopPropagation) event.stopPropagation()
            open()
          },
        },
        opts.next,
      ),
      h('span', { className: 'chev', 'aria-hidden': 'true' }, '›'),
    )
  }
  let batchRows = []
  let batchEmptyHint = '这一环节还没有线索。'
  if (batchStage === 'review') {
    batchRows = batchPendingRows.map((lead) =>
      batchRowNode(lead, { badge: '待审核', tone: 'acc', next: '审核' }),
    )
    batchEmptyHint = '这一批没有待审线索了。通过或拒绝后，线索会进入跟进或归档。'
  } else if (batchStage === 'unpushed') {
    batchRows = batchUnpushedItems
      .map((item) => deliveryItemToLead(item, runs))
      .filter(Boolean)
      .map((lead) => batchRowNode(lead, { badge: '待推送', tone: 'warn', next: '去推送' }))
    batchEmptyHint = '这一批没有待推送的线索。审核通过后会停在这里，等你推送执行卡。'
  } else if (batchStage === 'sent') {
    batchRows = batchSentItems
      .map((item) => deliveryItemToLead(item, runs))
      .filter(Boolean)
      .map((lead) => batchRowNode(lead, { badge: '已推送', tone: 'warn', next: '等待回执' }))
    batchEmptyHint = '这一批还没有已推送的线索。推送后会出现在这里。'
  } else if (batchStage === 'contacted') {
    batchRows = batchContactedItems
      .map((item) => deliveryItemToLead(item, runs))
      .filter(Boolean)
      .map((lead) => batchRowNode(lead, { badge: '已联系', tone: 'ok', next: '已联系' }))
    batchEmptyHint = '这一批还没有已联系的线索。记回执 A 后出现在这里。'
  } else {
    const rejectedRows = (batchArchiveState.items || [])
      .filter((lead) => lead && (!lead.task_id || String(lead.task_id) === focusBatchTaskId))
      .map((lead) =>
        batchRowNode(lead, {
          badge: lead.state === 'rejected_auto' && !lead.lead_code ? '未通过初筛' : '已拒绝',
          tone: 'err',
          next: '已归档',
          summary: rejectReasonLabel(lead) || leadFlowSummary(lead),
        }),
      )
    const feedbackRows = batchFeedbackItems
      .map((item) => {
        const lead = deliveryItemToLead(item, runs)
        if (!lead) return null
        const code = deliveryFeedbackCode(item)
        const badge = code === 'B' ? '未联系' : code === 'C' ? '不感兴趣' : '已成单'
        const tone = code === 'D' ? 'ok' : code === 'C' ? 'err' : ''
        return batchRowNode(lead, { badge, tone, next: '已归档' })
      })
      .filter(Boolean)
    batchRows = rejectedRows.concat(feedbackRows)
    batchEmptyHint = '这一批还没有已归档的线索。拒绝，或回执 B/C/D 后会归档。'
  }
  const batchFocusbarText =
    batchData.loading && !batchData.loaded
      ? '本批：载入中…'
      : '本批：待审 ' +
        batchPendingCount +
        ' · 待推送 ' +
        batchUnpushedCount +
        ' · 已推送 ' +
        batchSentCount +
        ' · 已归档 ' +
        batchArchiveCount
  const batchBody = batchData.error
    ? h(
        'div',
        { className: 'ds-error', role: 'alert', 'data-testid': 'batch-error' },
        '本批线索读取失败：' + batchData.error,
        h(
          'button',
          {
            type: 'button',
            className: 'btn mini',
            'data-testid': 'batch-retry',
            style: { marginLeft: 8 },
            onClick: () => setBatchTick((value) => value + 1),
          },
          '重试',
        ),
      )
    : batchData.loading && !batchData.loaded
      ? h(
          'div',
          { className: 'empty', 'data-testid': 'batch-loading' },
          h('b', null, '载入本批线索…'),
          h('span', null, '正在读取本批实时计数、待审核线索与本地模拟交付记录。'),
        )
      : h(
          React.Fragment,
          null,
          h(
            'div',
            { className: 'pipeline', 'aria-label': '本批线索流转' },
            batchSteps.map((step, index) => {
              const stepBody = [
                h('span', { className: 'pn', key: 'pn' }, countText(step.n)),
                h('span', { className: 'pl', key: 'pl' }, step.label),
              ]
              return h(
                React.Fragment,
                { key: step.key },
                step.go
                  ? h(
                      'button',
                      {
                        type: 'button',
                        className: 'pstep clickable' + (batchStage === (step.stageKey || step.key) ? ' on' : ''),
                        'data-testid': 'batch-pipeline-' + step.key,
                        'aria-pressed': batchStage === (step.stageKey || step.key) ? 'true' : 'false',
                        onClick: step.go,
                      },
                      stepBody,
                    )
                  : h(
                      'span',
                      {
                        className: 'pstep',
                        'data-testid': 'batch-pipeline-' + step.key,
                        'aria-disabled': 'true',
                      },
                      stepBody,
                    ),
                index < batchSteps.length - 1
                  ? h('span', { className: 'parrow', 'aria-hidden': 'true' }, '›')
                  : null,
              )
            }),
          ),
          batchStageDelta !== 0
            ? h(
                'div',
                { className: 'ds-batch-stage-note', 'data-testid': 'batch-pipeline-note' },
                batchStageDelta > 0
                  ? '另有 ' +
                    batchStageDelta +
                    ' 条待重判/未判定/已撤回，未计入六个环节（采集入库 ' +
                    batchTotal +
                    ' 条）。'
                  : '环节合计比采集入库多 ' +
                    String(-batchStageDelta) +
                    ' 条（含撤回或历史交付），以各环节实时计数为准。',
              )
            : null,
          batchStage === 'archive' && batchArchiveState.error
            ? h(
                'div',
                { className: 'ds-error', role: 'alert', 'data-testid': 'batch-archive-error' },
                '归档线索读取失败：' + batchArchiveState.error,
                h(
                  'button',
                  {
                    type: 'button',
                    className: 'btn mini',
                    'data-testid': 'batch-archive-retry',
                    style: { marginLeft: 8 },
                    onClick: () => setBatchArchiveTick((value) => value + 1),
                  },
                  '重试',
                ),
              )
            : batchStage === 'archive' && batchArchiveState.loading && !batchRows.length
              ? h(
                  'div',
                  { className: 'empty', 'data-testid': 'batch-archive-loading' },
                  h('b', null, '载入归档线索…'),
                  h('span', null, '正在读取本批已拒绝与已登记回执记录。'),
                )
              : batchRows.length
                ? h('div', { className: 'list ds-flow-list', 'data-testid': 'batch-list' }, batchRows)
                : h(
                    'div',
                    { className: 'empty', 'data-testid': 'batch-empty' },
                    h('b', null, '这一环节还没有线索'),
                    h('span', null, batchEmptyHint),
                  ),
        )
  const batchFocusNode = h(
    'div',
    { className: 'ds-col', 'data-testid': 'batch-focus' },
    h(
      'button',
      {
        type: 'button',
        className: 'btn ghost mini ds-batch-back',
        'data-testid': 'batch-back',
        onClick: () => {
          if (typeof props.onBackToTasks === 'function') props.onBackToTasks()
        },
      },
      '‹ 返回任务',
    ),
    h(
      'div',
      { className: 'ds-focusbar', 'data-testid': 'batch-focusbar', role: 'status' },
      h('span', { 'data-testid': 'batch-focusbar-text' }, batchFocusbarText),
      h(
        'button',
        {
          type: 'button',
          className: 'btn mini',
          'data-testid': 'batch-focus-show-all',
          disabled: busy,
          onClick: () => {
            if (typeof props.onShowAllBatch === 'function') props.onShowAllBatch()
          },
        },
        '显示全部',
      ),
    ),
    batchEscalation
      ? h(
          'div',
          { className: 'ds-banner', role: 'status', 'data-testid': 'escalation-bar' },
          String(batchEscalation.text),
        )
      : null,
    h(ViewHead, {
      title: '本批线索',
      meta: '一条线索只走一条路：待审核 → 跟进（推送/回执）→ 已归档',
      right: batchHeadRight,
    }),
    batchBody,
  )
  if (batchFocusActive) return batchFocusNode

  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-focusbar', 'data-testid': 'focusbar', role: 'status' },
      h('span', { 'data-testid': 'focusbar-text' }, focusText),
      h(
        'button',
        {
          type: 'button',
          className: 'btn mini',
          'data-testid': 'focusbar-toggle',
          disabled: ranData.loading || busy,
          onClick: toggleFocusScope,
        },
        scopeMode === 'ran' ? '显示全部历史' : '只看跑过的批次',
      ),
    ),
    rangeError
      ? h('div', { className: 'ds-error', role: 'alert', 'data-testid': 'focusbar-error' }, rangeError)
      : null,
    h(ViewHead, {
      title: '线索处理',
      meta: '一条线索只走一条路：待审核 → 跟进（推送/回执）→ 已归档',
      right: headRight,
    }),
    h(
      'div',
      { className: 'pipeline', 'aria-label': '线索流转' },
      steps.map((step, index) => {
        const stepBody = [
          h('span', { className: 'pn', key: 'pn' }, countText(step.n)),
          h('span', { className: 'pl', key: 'pl' }, step.label),
        ]
        return h(
          React.Fragment,
          { key: step.key },
          step.go
            ? h(
                'button',
                {
                  type: 'button',
                  className: 'pstep clickable' + (step.on ? ' on' : ''),
                  'data-testid': 'pipeline-' + step.key,
                  onClick: step.go,
                },
                stepBody,
              )
            : h(
                'span',
                {
                  className: 'pstep' + (step.on ? ' on' : ''),
                  'data-testid': 'pipeline-' + step.key,
                  'aria-disabled': 'true',
                },
                stepBody,
              ),
          index < steps.length - 1
            ? h('span', { className: 'parrow', 'aria-hidden': 'true' }, '›')
            : null,
        )
      }),
    ),
    taskFilter
      ? h(
          'div',
          {
            className: 'ds-notice ds-review-filter',
            role: 'status',
            'data-testid': 'review-task-filter',
            'data-task-id': taskFilter,
          },
          h(
            'span',
            null,
            tab === 'review'
              ? '仅显示所选任务的待审核线索（当前 ' + visiblePending.length + ' 条）'
              : tab === 'push'
                ? '仅显示所选任务的待推送/已推送/已联系线索（当前 ' + pushTotal + ' 条）'
                : archiveState.error
                  ? '仅显示所选任务的已结束归档线索（归档读取失败）'
                  : !archiveState.loaded
                    ? '仅显示所选任务的已结束归档线索（载入中…）'
                    : '仅显示所选任务的已结束归档线索（当前 ' + archiveRows.length + ' 条）',
          ),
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
            tab === 'review' ? '查看全部待审核' : '查看全部线索',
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
      tabButton('push', '跟进中', pushTotal),
      tabButton('sent', '已结束', archiveSubTotal),
    ),
    tab === 'review'
      ? h(
          React.Fragment,
          null,
          h(
            'div',
            { className: 'filters', 'data-testid': 'review-filters' },
            packFilterChips('pack-filter-'),
            h('span', { className: 'flabel', style: { marginLeft: 16 } }, '环节'),
            h(
              'button',
              {
                type: 'button',
                className: 'on',
                'aria-pressed': 'true',
                'data-testid': 'review-filter-pending',
                onClick: () => pickTab('review'),
              },
              '待审核',
              h('span', { className: 'n' }, countText(taskFilter ? visiblePending.length : pendingCount)),
            ),
          ),
          rows.length
            ? h(
                'div',
                { className: 'list ds-flow-list' },
                rows.map((lead) => {
                  const stateKey = lead.state ? String(lead.state) : 'pending_review'
                  const code = String(lead.lead_code || '')
                  const summary = leadFlowSummary(lead)
                  const commentMeta = []
                  if (isCommentLead(lead)) {
                    commentMeta.push('评论')
                    if (lead.parent_stable_source_id) commentMeta.push('父帖 ' + String(lead.parent_stable_source_id))
                    if (lead.author_display) commentMeta.push('作者 ' + displayAuthorName(lead.author_display))
                  }
                  return h(
                    'div',
                    {
                      key: lead.lead_id || lead.lead_code,
                      className: 'row flow clickable ds-flow-row-row',
                      role: 'button',
                      tabIndex: 0,
                      'data-testid': 'flow-lead-' + code,
                      onClick: () => openLead(lead),
                      onKeyDown: (event) => {
                        if (event && (event.key === 'Enter' || event.key === ' ')) {
                          event.preventDefault()
                          openLead(lead)
                        }
                      },
                    },
                    h('span', { className: 'ds-flow-code' }, code),
                    h(
                      'span',
                      { className: 'cell' },
                      h('span', { className: 'packdot', 'data-pack': leadPackName(lead) }),
                      h('span', { className: 'packname' }, packShortLabelForLead(lead, packs)),
                    ),
                    h(
                      'span',
                      { className: 't ds-flow-copy' },
                      h(
                        'b',
                        { title: leadTitle(lead), 'data-testid': 'flow-title-' + code },
                        leadTitle(lead),
                      ),
                      summary
                        ? h(
                            'span',
                            { className: 'ds-flow-summary', title: summary, 'data-testid': 'flow-summary-' + code },
                            summary,
                          )
                        : null,
                      commentMeta.length
                        ? h('span', { className: 'ds-flow-meta ds-flow-comment-meta' }, commentMeta.join(' · '))
                        : null,
                    ),
                    h(
                      'span',
                      { className: 'ds-flow-statuses' },
                      h(
                        'span',
                        { className: 'badge ' + leadStateTone(lead), 'data-testid': 'flow-status-' + code },
                        leadStateLabel(stateKey, lead),
                      ),
                    ),
                    h(
                      'button',
                      {
                        type: 'button',
                        className: 'nextstep',
                        'data-testid': 'flow-next-' + code,
                        onClick: (event) => {
                          if (event && event.stopPropagation) event.stopPropagation()
                          openLead(lead)
                        },
                      },
                      leadNextAction(lead),
                    ),
                    h('span', { className: 'chev', 'aria-hidden': 'true' }, '›'),
                  )
                }),
              )
            : h(
                'div',
                { className: 'empty', 'data-testid': 'review-empty' },
                h('b', null, '这一环节还没有线索'),
                h(
                  'span',
                  null,
                  props.loading
                    ? '载入中…'
                    : taskFilter
                      ? '该任务没有待审核线索了。通过或拒绝后，线索会进入跟进或归档；可点击上方「查看全部待审核」恢复全部线索。'
                      : '这一批没有待审线索了。通过或拒绝后，线索会进入跟进或归档。',
                ),
              ),
        )
      : tab === 'push'
        ? h(
            React.Fragment,
            null,
            pushBatchConfirm
              ? h(
                  'div',
                  { className: 'ds-confirm', 'data-testid': 'batch-push-confirm', role: 'status' },
                  h('div', { className: 'ds-subtitle' }, '二次确认：批量推送（仅本地模拟，无真实外发）'),
                  h(
                    'div',
                    { className: 'ds-evidence' },
                    '将按当前筛选顺序处理前 ' +
                      batchPushN +
                      ' 条待推送线索：仅写入本工作区本地模拟交付记录，不会调用企微/飞书或任何外部服务。',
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
                        'data-testid': 'batch-push-confirm-final',
                        disabled: busy || pushBatchBusy,
                        onClick: runBatchPush,
                      },
                      pushBatchBusy ? '处理中…' : '确认批量推送 ' + batchPushN + ' 条（本地模拟）',
                    ),
                    h(
                      'button',
                      {
                        type: 'button',
                        className: 'btn ghost',
                        'data-testid': 'batch-push-confirm-cancel',
                        disabled: pushBatchBusy,
                        onClick: () => setPushBatchConfirm(false),
                      },
                      '取消',
                    ),
                  ),
                )
              : null,
            h(PushView, {
              data: pushViewData,
              busy,
              sub: pushSub,
              onSubChange: pickPushSub,
              counts: { unpushed: effectivePushCount, sent: effectivePushedCount, contacted: effectiveContactedCount },
              taskFilter,
              focusLeadCode: focusPushCode,
              focusNonce: focusPushNonce,
              switchingClient: Boolean(props.switchingClient),
              scopeKey,
              act: props.act,
              loading: props.loading,
              runs,
              packFilter,
              onPackFilterChange: setPackFilter,
            }),
          )
        : h(
            'div',
            { className: 'ds-col', 'data-testid': 'archive-panel' },
            h(
              'div',
              { className: 'filters', 'data-testid': 'archive-filters' },
              packFilterChips('pack-filter-'),
              h('span', { className: 'flabel', style: { marginLeft: 16 } }, '环节'),
              [
                { key: 'rejected', label: '已拒绝', n: archiveSubCounts.rejected },
                { key: 'B', label: '未联系', n: archiveSubCounts.B },
                { key: 'C', label: '不感兴趣', n: archiveSubCounts.C },
                { key: 'D', label: '已成单', n: archiveSubCounts.D },
              ].map((option) =>
                h(
                  'button',
                  {
                    key: option.key,
                    type: 'button',
                    className: archiveSub === option.key ? 'on' : '',
                    'aria-pressed': archiveSub === option.key ? 'true' : 'false',
                    'data-testid': 'archive-filter-' + option.key,
                    onClick: () => pickArchiveSub(option.key),
                  },
                  option.label,
                  h('span', { className: 'n' }, countText(option.n)),
                ),
              ),
            ),
            machineNote,
            overflowBar,
            archiveState.error
              ? h(
                  'div',
                  { className: 'ds-error', role: 'alert', 'data-testid': 'archive-error' },
                  '归档线索读取失败：' + archiveState.error,
                  h(
                    'button',
                    {
                      type: 'button',
                      className: 'btn mini',
                      'data-testid': 'archive-retry',
                      style: { marginLeft: 8 },
                      onClick: () => setArchiveTick((value) => value + 1),
                    },
                    '重试',
                  ),
                )
              : archiveState.loading && !archiveRows.length
                ? h(
                    'div',
                    { className: 'empty', 'data-testid': 'archive-loading' },
                    h('b', null, '载入归档线索…'),
                    h('span', null, '正在读取本工作区的已拒绝与已登记回执记录。'),
                  )
                : archiveRows.length
                  ? h(
                      'div',
                      { className: 'list ds-flow-list' },
                      archiveRows.map((lead, index) => {
                        const code = String(lead.lead_code || '')
                        const feedbackCode = String(lead.feedback_code || '').toUpperCase()
                        const rejected = lead.state === 'rejected_human' || lead.state === 'rejected_auto'
                        const badgeLabel = rejected
                          ? lead.state === 'rejected_auto' && !lead.lead_code
                            ? '未通过初筛'
                            : '已拒绝'
                          : feedbackCode
                            ? { B: '未联系', C: '不感兴趣', D: '已成单' }[feedbackCode] || '已归档'
                            : '已归档'
                        const badgeTone = rejected
                          ? 'err'
                          : feedbackCode === 'D'
                            ? 'ok'
                            : feedbackCode === 'C'
                              ? 'err'
                              : ''
                        const summary = rejected ? rejectReasonLabel(lead) || leadFlowSummary(lead) : leadFlowSummary(lead)
                        return h(
                          'div',
                          {
                            key: lead.lead_id || code || String(index),
                            className: 'row flow clickable ds-archive-row',
                            role: 'button',
                            tabIndex: 0,
                            'data-testid': 'archive-lead-' + code,
                            onClick: () => openLead(lead),
                            onKeyDown: (event) => {
                              if (event && (event.key === 'Enter' || event.key === ' ')) {
                                event.preventDefault()
                                openLead(lead)
                              }
                            },
                          },
                          h('span', { className: 'ds-flow-code' }, code),
                          h(
                            'span',
                            { className: 'cell' },
                            h('span', { className: 'packdot', 'data-pack': leadPackName(lead) }),
                            h('span', { className: 'packname' }, packShortLabelForLead(lead, packs)),
                          ),
                          h(
                            'span',
                            { className: 't ds-flow-copy' },
                            h(
                              'b',
                              { title: leadTitle(lead), 'data-testid': 'archive-title-' + code },
                              leadTitle(lead),
                            ),
                            summary
                              ? h(
                                  'span',
                                  { className: 'ds-flow-summary', title: summary, 'data-testid': 'archive-summary-' + code },
                                  summary,
                                )
                              : null,
                          ),
                          h(
                            'span',
                            { className: 'ds-flow-statuses' },
                            h(
                              'span',
                              { className: 'badge ' + badgeTone, 'data-testid': 'archive-status-' + code },
                              badgeLabel,
                            ),
                          ),
                          h(
                            'button',
                            {
                              type: 'button',
                              className: 'nextstep',
                              'data-testid': 'archive-next-' + code,
                              onClick: (event) => {
                                if (event && event.stopPropagation) event.stopPropagation()
                                openLead(lead)
                              },
                            },
                            '已归档',
                          ),
                          h('span', { className: 'chev', 'aria-hidden': 'true' }, '›'),
                        )
                      }),
                    )
                  : h(
                      'div',
                      { className: 'empty', 'data-testid': 'archive-empty' },
                      h('b', null, '这一环节还没有线索'),
                      h('span', null, props.loading ? '载入中…' : archiveEmptyHint(archiveSub)),
                    ),
          ),
  )
}

function maskPushContact(text) {
  return String(text || '')
    .replace(/https?:\/\/[^\s，。；、）)】\]]+/gi, '[链接已折叠]')
    .replace(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g, '[联系方式已折叠]')
    .replace(/(?:\+?86[\s-]?)?1[3-9]\d[\s-]?\d{4}[\s-]?\d{4}/g, '[联系方式已折叠]')
    .replace(/(?:微信号|微信|WeChat|wechat|vx|VX|v信|V信|QQ|qq)\s*[：:号]?\s*[A-Za-z0-9_-]{5,}/g, '[联系方式已折叠]')
    .replace(/(?:微信号|微信|WeChat|wechat|vx|VX|v信|V信|QQ|qq)\s*[：:]\s*[^\s，。；、]+/g, '[联系方式已折叠]')
}

function pushCardPreview(item) {
  const source = item && typeof item === 'object' ? item : {}
  const extended = source.extended && typeof source.extended === 'object' ? source.extended : {}
  const rawText = cleanLeadText(source.text || source.quote || '')
  const maskedTitle = maskPushContact(cleanLeadText(source.title || extended.title || ''))
  // 当前 DSH 实时界面：缺标题显示「（无标题）」，不拿正文首句伪装标题；
  // 摘要只来自 evidence/summary（leadSummary 已禁止正文兜底），无摘要返回空串，调用方省略摘要行。
  const title = maskedTitle || '（无标题）'
  const titleText = title.length > 64 ? title.slice(0, 64) + '…' : title
  const rawSummary = leadFlowSummary(Object.assign({}, source, { text: '', quote: '' }))
  const maskedSummary = maskPushContact(rawSummary)
  let summary = maskedSummary
  if (summary.length > 80) summary = summary.slice(0, 80) + '…'
  return { title: titleText, summary, original: rawText }
}

function deliveryTargetOptions(deliveries) {
  const source = deliveries && typeof deliveries === 'object' ? deliveries : {}
  const list = []
  const push = (entry) => {
    if (!entry || typeof entry !== 'object') return
    const id = String(entry.id || '').trim()
    if (!id || list.some((item) => item.id === id)) return
    list.push({ id, label: String(entry.label || id) })
  }
  ;(Array.isArray(source.targets) ? source.targets : []).forEach(push)
  ;(Array.isArray(source.real_targets) ? source.real_targets : []).forEach(push)
  if (!list.length) list.push({ id: 'simulated_local', label: '本地模拟出口（无真实外发）' })
  return list
}

function targetIsSimulated(targetId) {
  const id = targetId === undefined || targetId === null ? '' : String(targetId).trim()
  return !id || id === 'simulated_local' || id === 'simulated_im_card'
}

function pushTargetReadiness(targetId, sinksDoc) {
  if (targetIsSimulated(targetId)) {
    return { ready: true, note: '本地模拟通道：仅写入本工作区记录，不向飞书/企微或任何外部通道发送。' }
  }
  const id = String(targetId || '').trim()
  if (!sinksDoc || typeof sinksDoc !== 'object') {
    return { ready: true, note: '真实通道：发送前会按工作区配置与发前验活门禁校验，并由人工二次确认。' }
  }
  const credentials = sinksDoc.credentials && typeof sinksDoc.credentials === 'object' ? sinksDoc.credentials : {}
  if (id === 'feishu_im') {
    const feishu = sinksDoc.feishu && typeof sinksDoc.feishu === 'object' ? sinksDoc.feishu : {}
    const cred = credentials.feishu && typeof credentials.feishu === 'object' ? credentials.feishu : {}
    const configured = Boolean(cred.configured || (cred.app_id_configured && cred.app_secret_configured))
    if (!configured) {
      return { ready: false, note: '飞书尚未配置：请到「设置 → 推送通道设置」完成 3 步向导（填应用凭据 → 绑定会话 → 发送测试卡片）。' }
    }
    if (!String(feishu.chat_id || '').trim()) {
      return { ready: false, note: '飞书应用已配置，但尚未绑定接收会话：请在「设置 → 推送通道设置」启动长连接并给机器人发一句「你好」自动绑定单聊，或选择群聊。' }
    }
    if (feishu.enabled === false) {
      return { ready: false, note: '飞书通道尚未启用：请到「设置 → 推送通道设置」保存凭据并启用。' }
    }
    return { ready: true, note: '真实通道：飞书通道已配置并绑定会话，可发送真实执行反馈卡。' }
  }
  if (id === 'wecom_webhook') {
    const wecom = sinksDoc.wecom && typeof sinksDoc.wecom === 'object' ? sinksDoc.wecom : {}
    const cred = credentials.wecom && typeof credentials.wecom === 'object' ? credentials.wecom : {}
    if (!cred.webhook_configured) {
      return { ready: false, note: '企业微信 Webhook 尚未配置：请到「设置 → 推送通道设置」选择群机器人 Webhook 档保存 Webhook。' }
    }
    if (wecom.enabled === false) {
      return { ready: false, note: '企业微信通道尚未启用：请到「设置 → 推送通道设置」保存并启用。' }
    }
    return { ready: true, note: '真实通道：企业微信群机器人已配置，可发送 Markdown 执行卡。' }
  }
  if (id === 'wecom_app') {
    const wecom = sinksDoc.wecom && typeof sinksDoc.wecom === 'object' ? sinksDoc.wecom : {}
    const cred = credentials.wecom && typeof credentials.wecom === 'object' ? credentials.wecom : {}
    if (!String(wecom.corp_id || '').trim() || !String(wecom.agent_id || '').trim() || !cred.secret_configured) {
      return { ready: false, note: '企业微信自建应用凭据不完整：请到「设置 → 推送通道设置」填写 CorpID、AgentID 与 Secret。' }
    }
    if (wecom.enabled === false) {
      return { ready: false, note: '企业微信通道尚未启用：请到「设置 → 推送通道设置」保存并启用。' }
    }
    return { ready: true, note: '真实通道：企业微信自建应用已配置；请确认企业可信 IP 已生效。' }
  }
  return { ready: true, note: '真实通道：发送前会按工作区配置与发前验活门禁校验。' }
}

function sourceUnavailableText(detail) {
  const raw = String(detail || '').trim().toLowerCase()
  if (raw.includes('deleted') || raw.includes('removed') || raw.includes('missing')) {
    return '原帖已删除或失效，已阻断发送（不会发卡）。'
  }
  if (raw.includes('expired')) return '原帖已过期，已阻断发送（不会发卡）。'
  if (raw.includes('changed') || raw.includes('mutated')) return '原帖内容已变化，请重新核对后再推送（不会发卡）。'
  return '发前验活判定原帖已失效或不可访问，已阻断发送（不会发卡）。'
}

function PushCard(props) {
  const item = props.item || {}
  const targetOptions =
    Array.isArray(props.targets) && props.targets.length ? props.targets : deliveryTargetOptions(null)
  const scopeKey = String(props.scopeKey || '')
  const code = String(item.lead_code || '')
  const isAwaiting = item.status === 'awaiting_authorize'
  const pickInitialTarget = () => {
    if (targetOptions.length === 1) return targetOptions[0].id
    const simulated = targetOptions.find((entry) => targetIsSimulated(entry.id))
    if (simulated) return simulated.id
    return targetOptions[0] ? targetOptions[0].id : 'simulated_local'
  }
  const [target, setTarget] = React.useState(pickInitialTarget)
  const [confirm, setConfirm] = React.useState(null)
  const [feedbackBusy, setFeedbackBusy] = React.useState(false)
  const [copy, setCopy] = React.useState(null)
  const [copyBusy, setCopyBusy] = React.useState(false)
  const [copyNotice, setCopyNotice] = React.useState('')
  const [copyError, setCopyError] = React.useState('')
  const [copyRequested, setCopyRequested] = React.useState(false)
  const [sinksDoc, setSinksDoc] = React.useState(null)
  const sinksRequestedRef = React.useRef ? React.useRef(false) : { current: false }
  const [actionError, setActionError] = React.useState('')
  const [verifyAsk, setVerifyAsk] = React.useState(null)
  const [localBusy, setLocalBusy] = React.useState(false)
  const focus = Boolean(props.focus)
  const cardRef = React.useRef ? React.useRef(null) : { current: null }
  const copySeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const scopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  scopeRef.current = scopeKey
  const busy = Boolean(props.busy) || Boolean(props.switchingClient) || feedbackBusy || localBusy
  const hasRealTarget = targetOptions.some((entry) => !targetIsSimulated(entry.id))
  const previewTrigger = Boolean(props.previewOpen) || copyRequested
  React.useEffect(() => {
    if (!focus) return undefined
    const node = cardRef.current
    if (node && typeof node.scrollIntoView === 'function') {
      try {
        node.scrollIntoView({ block: 'start', behavior: 'smooth' })
      } catch (error) {
        node.scrollIntoView()
      }
    }
    if (node && typeof node.focus === 'function') {
      try {
        node.focus({ preventScroll: true })
      } catch (error) {
        node.focus()
      }
    }
    return undefined
  }, [focus, code])
  React.useEffect(() => {
    setConfirm(null)
    setVerifyAsk(null)
    setActionError('')
    setCopy(null)
    setCopyError('')
    setCopyNotice('')
    setCopyRequested(false)
    setCopyBusy(false)
    setSinksDoc(null)
    sinksRequestedRef.current = false
    copySeqRef.current += 1
  }, [scopeKey, item.lead_code, item.content_revision, item.target, item.task_ref, item.status, item.text, item.quote])
  React.useEffect(() => {
    if (!isAwaiting || !code || !previewTrigger) return undefined
    let cancelled = false
    const requestScope = scopeKey
    const seq = copySeqRef.current + 1
    copySeqRef.current = seq
    setCopyBusy(true)
    setCopyError('')
    setCopyNotice('')
    Promise.resolve()
      .then(() =>
        requestJson(
          API +
            '/leads/' +
            encodeURIComponent(code) +
            '/copy' +
            withQuery('', { task_id: item.task_id || '' }),
        ),
      )
      .then((doc) => {
        if (cancelled || copySeqRef.current !== seq || scopeRef.current !== requestScope) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        const card = doc && (doc.copy || doc.card || (doc.material_hash || doc.value_headline ? doc : null))
        setCopy(card || null)
        if (!card) setCopyError('情报卡预览尚未返回，可稍后重试。')
      })
      .catch((failure) => {
        if (cancelled || copySeqRef.current !== seq || scopeRef.current !== requestScope) return
        setCopy(null)
        setCopyError('情报卡预览加载失败：' + errorText(failure))
      })
      .then(() => {
        if (cancelled || copySeqRef.current !== seq || scopeRef.current !== requestScope) return
        setCopyBusy(false)
      })
    return () => {
      cancelled = true
    }
  }, [scopeKey, code, item.content_revision, item.task_id, isAwaiting, previewTrigger])
  React.useEffect(() => {
    if (!hasRealTarget || sinksDoc || sinksRequestedRef.current) return undefined
    let cancelled = false
    const requestScope = scopeKey
    sinksRequestedRef.current = true
    Promise.resolve()
      .then(() => requestJson(API + '/settings/sinks'))
      .then((doc) => {
        if (cancelled || scopeRef.current !== requestScope) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        setSinksDoc(doc && typeof doc === 'object' ? doc : null)
      })
      .catch(() => {
        sinksRequestedRef.current = false
      })
    return () => {
      cancelled = true
    }
  }, [hasRealTarget, sinksDoc, scopeKey])
  const statusLabel = DELIVERY_STATUS_LABELS[item.status] || '状态未明'
  const chooseTarget = () => {
    if (targetOptions.some((entry) => entry.id === target)) return target
    if (targetOptions.length === 1) return targetOptions[0].id
    const simulated = targetOptions.find((entry) => targetIsSimulated(entry.id))
    if (simulated) return simulated.id
    return targetOptions[0] ? targetOptions[0].id : 'simulated_local'
  }
  const targetLabel = (id) => {
    const found = targetOptions.find((entry) => entry.id === id)
    if (found) return found.label
    if (id === item.target && item.target_label) return item.target_label
    if (targetIsSimulated(id)) return id === 'simulated_im_card' ? '本地模拟通道' : '本地模拟出口'
    return deliveryChannelLabel(id, item)
  }
  const targetReadiness = pushTargetReadiness(chooseTarget(), sinksDoc)
  const chosenTargetId = isAwaiting ? chooseTarget() : item.target || chooseTarget()
  const chosenSimulated = targetIsSimulated(chosenTargetId)
  const platformName = platformDisplayLabel(
    item.platform,
    (copy && copy.platform_label) || item.platform_label,
  )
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
  const verifyAskValid = Boolean(
    verifyAsk &&
      verifyAsk.scope === scopeKey &&
      verifyAsk.lead_code === item.lead_code &&
      verifyAsk.target === chooseTarget() &&
      verifyAsk.content_revision === item.content_revision,
  )
  const regenerateCopy = () => {
    if (busy || copyBusy || !code) return
    const requestScope = scopeKey
    const seq = copySeqRef.current + 1
    copySeqRef.current = seq
    setCopyBusy(true)
    setCopyError('')
    setCopyNotice('')
    setConfirm(null)
    setVerifyAsk(null)
    setActionError('')
    Promise.resolve()
      .then(() =>
        requestJson(API + '/leads/' + encodeURIComponent(code) + '/copy', {
          method: 'POST',
          body: { actor: 'human', regenerate: true, task_id: item.task_id || undefined },
        }),
      )
      .then((doc) => {
        if (copySeqRef.current !== seq || scopeRef.current !== requestScope) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        const card = doc && (doc.copy || doc.card || (doc.material_hash || doc.value_headline ? doc : null))
        if (!card) {
          setCopyError('重新生成未返回有效情报卡，请稍后重试。')
          return
        }
        setCopy(card)
        setCopyNotice('已重新生成话术，请重新核对后再确认推送（原确认已失效）。')
      })
      .catch((failure) => {
        if (copySeqRef.current !== seq || scopeRef.current !== requestScope) return
        setCopyError('重新生成话术失败：' + errorText(failure))
      })
      .then(() => {
        if (copySeqRef.current !== seq || scopeRef.current !== requestScope) return
        setCopyBusy(false)
      })
  }
  const openAuthorizeConfirm = () => {
    if (busy || !targetOptions.length) return
    const chosen = chooseTarget()
    const info = pushTargetReadiness(chosen, sinksDoc)
    if (!info.ready) {
      setActionError(info.note)
      return
    }
    setActionError('')
    setVerifyAsk(null)
    setConfirm({
      scope: scopeKey,
      mode: 'authorize',
      lead_code: item.lead_code,
      target: chosen,
      target_label: targetLabel(chosen),
      content_revision: item.content_revision,
      quote: item.quote || item.text || '',
      source_url: item.source_url || '',
      parent_source_url: item.parent_source_url || '',
      comment_locator: item.comment_locator || null,
      object_type: item.object_type || 'post',
      card_material_hash: copy && copy.material_hash ? String(copy.material_hash) : item.card_material_hash || '',
      payload_hash: item.payload_hash ? String(item.payload_hash) : '',
    })
  }
  const authorize = (extra) => {
    if (busy || !authorizeConfirmValid || !confirm) return
    const snap = confirm
    const chosen = snap.target
    const real = !targetIsSimulated(chosen)
    const body = {
      actor: 'human',
      confirm: true,
      lead_code: item.lead_code,
      target: chosen,
      scope: 'im_card',
      content_revision: snap.content_revision,
    }
    if (snap.card_material_hash) body.card_material_hash = snap.card_material_hash
    if (snap.payload_hash) body.payload_hash = snap.payload_hash
    if (extra && extra.confirm_unverified === true) body.confirm_unverified = true
    const describe = (doc) => {
      if (doc && doc.real_outbound) {
        return pushSentSuccessMessage(deliveryChannelLabel(chosen, item))
      }
      if (doc && doc.status === 'already_delivered') {
        return '该线索已完成本地模拟交付，本次未重复发送（无真实外发）'
      }
      if (doc && doc.status === 'delivered') return '模拟交付完成（本地模拟出口，无真实外发）'
      return '已记录本地模拟结果（无真实外发）'
    }
    if (!real) {
      setActionError('')
      props
        .act(
          () => requestJson(API + '/deliveries/authorize', { method: 'POST', body }),
          describe,
        )
        .then(() => setConfirm(null))
      return
    }
    const requestScope = scopeKey
    setLocalBusy(true)
    setActionError('')
    setVerifyAsk(null)
    Promise.resolve()
      .then(() => requestJson(API + '/deliveries/authorize', { method: 'POST', body }))
      .then((doc) => {
        if (scopeRef.current !== requestScope) return null
        setConfirm(null)
        setVerifyAsk(null)
        if (typeof props.act === 'function') {
          return Promise.resolve(props.act(() => Promise.resolve(doc), describe))
        }
        if (typeof props.setNotice === 'function') props.setNotice({ kind: 'info', text: describe(doc) })
        return null
      })
      .catch((failure) => {
        if (scopeRef.current !== requestScope) return
        const errorCode = failure && failure.code ? String(failure.code) : ''
        if (errorCode === 'verification_required') {
          setConfirm(null)
          setVerifyAsk({
            scope: scopeKey,
            lead_code: item.lead_code,
            target: chosen,
            content_revision: snap.content_revision,
            base_body: body,
          })
          return
        }
        if (errorCode === 'source_unavailable') {
          setConfirm(null)
          setActionError(sourceUnavailableText(failure.detail))
          return
        }
        if (errorCode === 'card_material_changed') {
          setConfirm(null)
          setActionError('确认的情报卡与当前待发情报卡不一致；请重新加载或点「重新生成话术」后再确认推送。')
          return
        }
        if (errorCode === 'sink_not_configured') {
          setActionError('推送通道尚未配置完成：请到「设置 → 推送通道设置」完成配置后重试。')
          return
        }
        setActionError('推送失败：' + errorText(failure))
      })
      .then(() => {
        if (scopeRef.current === requestScope) setLocalBusy(false)
      })
  }
  const confirmUnverified = () => {
    if (!verifyAsk || busy) return
    const ask = verifyAsk
    if (
      ask.scope !== scopeKey ||
      ask.lead_code !== item.lead_code ||
      ask.target !== chooseTarget() ||
      ask.content_revision !== item.content_revision
    ) {
      setVerifyAsk(null)
      return
    }
    const body = Object.assign({}, ask.base_body || {}, { confirm_unverified: true })
    const requestScope = scopeKey
    setLocalBusy(true)
    setActionError('')
    const describe = (doc) =>
      doc && doc.real_outbound
        ? pushSentSuccessMessage(
            deliveryChannelLabel(ask.target, item),
            '（本次经人工确认跳过验活），请以平台回执为准',
          )
        : '已记录本次推送结果（无真实外发）'
    Promise.resolve()
      .then(() => requestJson(API + '/deliveries/authorize', { method: 'POST', body }))
      .then((doc) => {
        if (scopeRef.current !== requestScope) return null
        setVerifyAsk(null)
        setConfirm(null)
        if (typeof props.act === 'function') {
          return Promise.resolve(props.act(() => Promise.resolve(doc), describe))
        }
        if (typeof props.setNotice === 'function') props.setNotice({ kind: 'info', text: describe(doc) })
        return null
      })
      .catch((failure) => {
        if (scopeRef.current !== requestScope) return
        const errorCode = failure && failure.code ? String(failure.code) : ''
        if (errorCode === 'source_unavailable') {
          setVerifyAsk(null)
          setActionError(sourceUnavailableText(failure.detail))
          return
        }
        if (errorCode === 'verification_required') {
          setActionError('仍需人工确认后才能推送，请重新核对目标与情报卡。')
          return
        }
        setActionError('推送失败：' + errorText(failure))
      })
      .then(() => {
        if (scopeRef.current === requestScope) setLocalBusy(false)
      })
  }
  const executePending = () => {
    if (busy || !item.task_ref || !executeConfirmValid || !confirm) return
    const snap = confirm
    const body = {
      actor: 'human',
      confirm: true,
      target: snap.target,
      content_revision: snap.content_revision,
    }
    if (snap.card_material_hash) body.card_material_hash = snap.card_material_hash
    if (snap.payload_hash) body.payload_hash = snap.payload_hash
    props
      .act(
        () =>
          requestJson(API + '/deliveries/' + encodeURIComponent(item.task_ref) + '/execute', {
            method: 'POST',
            body,
          }),
        (doc) =>
          doc && doc.real_outbound
            ? pushSentSuccessMessage(deliveryChannelLabel(snap.target, item))
            : doc.status === 'delivered'
              ? '模拟交付完成（本地模拟出口，无真实外发）'
              : doc.status === 'suppressed'
                ? '本地模拟未重复执行：该任务已交付或状态已变化（无真实外发）'
                : doc.status === 'refused'
                  ? '本地模拟执行被拒绝：授权、内容或目标状态不满足（无真实外发）'
                  : '本地模拟执行未完成，请刷新查看最新状态（无真实外发）',
      )
      .then(() => setConfirm(null))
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
    props
      .act(
        () =>
          requestJson(API + '/deliveries/' + encodeURIComponent(item.delivery_ref) + '/feedback', {
            method: 'POST',
            body: {
              actor: 'human',
              reply: letter,
              source: 'sidebar',
              operator_id: '本机侧栏操作人',
            },
          }),
        (doc) => feedbackNoticeText(letter, doc),
      )
      .then(() => setFeedbackBusy(false))
  }
  const embedded = Boolean(props.embedded)
  const preview = pushCardPreview(item)
  const statusTone =
    item.status === 'delivered'
      ? 'ok'
      : item.status === 'needs_reconcile' || item.status === 'failed' || item.status === 'blocked'
        ? 'err'
        : item.status === 'revoked'
          ? ''
          : 'warn'
  const channelBadgeText = chosenSimulated
    ? '本地模拟出口 · 无真实外发'
    : '真实通道 · ' + deliveryChannelLabel(chosenTargetId, item)
  const metaNode = h(
    'div',
    { className: 'ds-lead-meta' },
    h('span', null, '目标：' + targetLabel(chosenTargetId)),
    h('span', { 'data-testid': 'push-card-platform-' + code }, '来源平台：' + platformName),
    leadTypeBadge(item),
  )
  const copyPreviewNode = (() => {
    if (!isAwaiting) return null
    if (!previewTrigger && !copy && !copyBusy && !copyError) {
      return h(
        'div',
        { className: 'ds-row' },
        h(
          'button',
          {
            type: 'button',
            className: 'btn mini',
            'data-testid': 'push-load-copy-' + code,
            disabled: busy || copyBusy,
            onClick: () => setCopyRequested(true),
          },
          '加载情报卡预览',
        ),
      )
    }
    if (copyBusy && !copy) {
      return h('div', { className: 'ds-muted', 'data-testid': 'push-copy-loading-' + code }, '正在生成情报卡预览…')
    }
    if (!copy) {
      return h(
        'div',
        { className: 'ds-col', 'data-testid': 'push-copy-error-box-' + code },
        copyError
          ? h('div', { className: 'ds-warn', 'data-testid': 'push-copy-error-' + code }, copyError)
          : null,
        h(
          'div',
          { className: 'ds-row' },
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              'data-testid': 'push-retry-copy-' + code,
              disabled: busy || copyBusy,
              onClick: () => setCopyRequested(true),
            },
            '重新加载情报卡预览',
          ),
        ),
      )
    }
    const copyPlatform = platformDisplayLabel(copy.platform || item.platform, copy.platform_label || item.platform_label)
    const firstTouchLabel = String(copy.first_touch_label || '首触达话术')
    const sourceHref = safeSourceUrl(copy.source_url || item.source_url || '')
    const sourceLabel = String(copy.source_link_label || '').trim() || '打开' + copyPlatform + '原文'
    const sourceNode = sourceHref
      ? h(
          'a',
          {
            className: 'ds-original-link',
            href: sourceHref,
            target: '_blank',
            rel: 'noopener noreferrer',
            title: '在新标签页' + sourceLabel,
            'data-testid': 'push-copy-source-' + code,
          },
          sourceLabel,
        )
      : h(
          'span',
          { className: 'ds-muted ds-link-disabled', 'data-testid': 'push-copy-source-' + code },
          '原文链接不可用',
        )
    const fallbackReason = String(copy.fallback_reason || '').trim()
    const fallbackText =
      copy.generation_mode === 'fallback'
        ? '本次话术由本地模板兜底生成（未调用模型或未通过校验），可直接使用或点「重新生成话术」重试。' +
          (/[\u4e00-\u9fff]/.test(fallbackReason) && !/[A-Za-z_]{8,}/.test(fallbackReason) ? '（' + fallbackReason + '）' : '')
        : ''
    const row = (label, value, testid) =>
      h(
        'div',
        { className: 'ds-copy-row' },
        h('dt', null, label),
        h('dd', { 'data-testid': testid || undefined }, value === undefined || value === null || String(value).trim() === '' ? '—' : String(value)),
      )
    return h(
      'div',
      { className: 'ds-card ds-copy-preview', 'data-testid': 'push-copy-preview-' + code },
      h(
        'div',
        { className: 'ds-row' },
        h('b', { 'data-testid': 'push-copy-headline-' + code }, String(copy.value_headline || '')),
        h('span', { className: 'badge acc', 'data-testid': 'push-copy-platform-badge-' + code }, '来源平台：' + copyPlatform),
      ),
      h(
        'div',
        { className: 'ds-muted', 'data-testid': 'push-copy-summary-' + code },
        String(copy.post_summary || preview.summary || '—'),
      ),
      h(
        'dl',
        { className: 'kv ds-copy-kv' },
        row('平台', copyPlatform, 'push-copy-platform-' + code),
        row('服务', copy.service_label || '未标注', 'push-copy-service-' + code),
        row('谁', copy.who || '', 'push-copy-who-' + code),
        row('要什么', copy.what || '', 'push-copy-what-' + code),
        row('建议打法', copy.approach || '', 'push-copy-approach-' + code),
        row(firstTouchLabel, copy.first_touch || '', 'push-copy-first-touch-' + code),
        copy.supports_comment === true
          ? row(String(copy.comment_label || '评论'), copy.comment || '', 'push-copy-comment-' + code)
          : null,
        h('div', { className: 'ds-copy-row' }, h('dt', null, '原文'), h('dd', null, sourceNode)),
      ),
      fallbackText
        ? h('div', { className: 'ds-muted', 'data-testid': 'push-copy-fallback-note-' + code }, fallbackText)
        : null,
      h(
        'div',
        { className: 'ds-rowbtns' },
        h(
          'button',
          {
            type: 'button',
            className: 'btn mini',
            'data-testid': 'push-regenerate-' + code,
            disabled: busy || copyBusy,
            onClick: regenerateCopy,
          },
          copyBusy ? '生成中…' : '重新生成话术',
        ),
      ),
      copyNotice
        ? h('div', { className: 'ds-notice', 'data-testid': 'push-copy-notice-' + code }, copyNotice)
        : null,
      copyError
        ? h('div', { className: 'ds-warn', 'data-testid': 'push-copy-refresh-error-' + code }, copyError)
        : null,
    )
  })()
  const headNodes = embedded
    ? []
    : [
        h(
          'div',
          { className: 'ds-lead-head' },
          h('span', { className: 'ds-lead-code' }, String(item.lead_code || '')),
          h('span', { className: 'badge ' + statusTone }, statusLabel),
          h('span', { className: 'badge ' + (chosenSimulated ? 'acc' : 'warn') }, channelBadgeText),
          item.feedback
            ? h('span', { className: 'badge' }, '回执 ' + feedbackLabel(item.feedback))
            : null,
        ),
        metaNode,
        h(
          'div',
          { className: 'ds-push-preview', 'data-testid': 'push-preview-' + item.lead_code },
          h(
            'b',
            {
              className: 'ds-push-title',
              title: preview.title,
              'data-testid': 'push-title-' + item.lead_code,
            },
            preview.title,
          ),
          preview.summary
            ? h(
                'div',
                {
                  className: 'ds-push-summary',
                  title: preview.summary,
                  'data-testid': 'push-summary-' + item.lead_code,
                },
                preview.summary,
              )
            : null,
        ),
      ]
  const tailNodes = [
    ...(embedded ? [metaNode, copyPreviewNode] : [copyPreviewNode]),
    h(
      'div',
      { className: 'ds-row' },
      embedded ? null : leadLinkArea(item),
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
    item.status === 'awaiting_authorize'
      ? h(
          'div',
          { className: 'ds-col' },
          targetOptions.length > 1
            ? h(
                'div',
                { className: 'ds-row' },
                h('span', { className: 'ds-label' }, '推送目标'),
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
                      setVerifyAsk(null)
                      setActionError('')
                    },
                  },
                  targetOptions.map((entry) => h('option', { key: entry.id, value: entry.id }, entry.label)),
                ),
              )
            : null,
          h(
            'div',
            {
              className: targetReadiness.ready ? 'ds-muted' : 'ds-warn',
              'data-testid': 'push-target-hint-' + item.lead_code,
            },
            targetReadiness.note,
          ),
          actionError
            ? h(
                'div',
                { className: 'ds-error', role: 'alert', 'data-testid': 'push-action-error-' + item.lead_code },
                actionError,
              )
            : null,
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
                disabled: busy || !targetOptions.length || !targetReadiness.ready,
                title: targetReadiness.ready ? '' : targetReadiness.note,
                onClick: openAuthorizeConfirm,
              },
              embedded
                ? '推送执行卡'
                : chosenSimulated
                  ? '确认授权并本地模拟'
                  : '确认推送执行卡（二次确认）',
            ),
          ),
          h(
            'div',
            { className: 'ds-note' },
            '普通通过仅进入待推送；未授权前不会创建交付记录。取消/撤出待推送仅本地记录，不会发生任何外发。真实通道（飞书/企微）需人工二次确认并经过发前验活门禁。',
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
                setActionError('')
                setVerifyAsk(null)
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
                  card_material_hash: copy && copy.material_hash ? String(copy.material_hash) : item.card_material_hash || '',
                  payload_hash: item.payload_hash ? String(item.payload_hash) : '',
                })
              },
            },
            item.status === 'failed'
              ? targetIsSimulated(item.target)
                ? '确认重试本地模拟'
                : '确认重试真实推送'
              : targetIsSimulated(item.target)
                ? '确认执行本地模拟'
                : '确认执行真实推送',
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
    actionError && item.status !== 'awaiting_authorize'
      ? h('div', { className: 'ds-error', role: 'alert', 'data-testid': 'push-action-error-' + item.lead_code }, actionError)
      : null,
    authorizeConfirmValid || executeConfirmValid
      ? h(
          'div',
          { className: 'ds-confirm', 'data-testid': 'push-confirm-panel-' + item.lead_code },
          h(
            'div',
            { className: 'ds-subtitle' },
            executeConfirmValid
              ? targetIsSimulated(confirm.target)
                ? '二次确认：执行/重试待推送任务（仅本地模拟出口，无真实外发）'
                : '二次确认：执行/重试待推送任务（真实通道，将真实外发）'
              : targetIsSimulated(confirm.target)
                ? '二次确认：仅本地模拟出口，无真实外发'
                : '二次确认：真实通道推送（将按工作区配置真实外发，请核对目标、情报卡与版本）',
          ),
          h(
            'div',
            { className: 'ds-evidence', 'data-testid': 'push-confirm-summary-' + item.lead_code },
            '实际目标：' +
              confirm.target_label +
              '\n来源平台：' +
              platformName +
              '\n内容版本：' +
              String(confirm.content_revision || '当前版本') +
              (confirm.card_material_hash
                ? '\n情报卡校验：' + String(confirm.card_material_hash).slice(0, 12) + '…'
                : '') +
              '\n摘要预览：\n' +
              (preview.summary || preview.title),
          ),
          leadLinkArea(confirm, {
            directLabel: isCommentLead(confirm)
              ? '打开评论链接核对'
              : '打开' + platformName + '原文核对',
            parentLabel: '打开父帖核对',
            disabledLabel: '原文链接不可用',
          }),
          h(
            'div',
            { className: 'ds-muted' },
            targetIsSimulated(confirm.target)
              ? '将按以上实际目标、内容与版本写入本工作区模拟交付记录；不会调用企微/飞书或任何外部服务，也不代表真实推送成功。切换目标或内容版本会使本确认失效，必须重新核对。'
              : '真实通道：确认后将按本工作区配置向' +
                  deliveryChannelLabel(confirm.target, item) +
                  '发送执行反馈卡；受发前验活与人工二次确认门禁约束，原帖失效会被阻断不发卡。切换目标或内容版本会使本确认失效，必须重新核对。',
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
                onClick: executeConfirmValid ? executePending : () => authorize(),
              },
              executeConfirmValid
                ? targetIsSimulated(confirm.target)
                  ? '我已核对目标、内容与版本，确认模拟推送'
                  : '我已核对目标、情报卡与版本，确认真实推送'
                : targetIsSimulated(confirm.target)
                  ? '我已核对目标、内容与版本，确认模拟推送'
                  : '我已核对目标、情报卡与版本，确认真实推送',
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
    verifyAskValid
      ? h(
          'div',
          { className: 'ds-confirm', 'data-testid': 'push-verify-unverified-' + item.lead_code },
          h('div', { className: 'ds-subtitle' }, '发前验活未能确认原帖状态'),
          h(
            'div',
            { className: 'ds-evidence', 'data-testid': 'push-verify-reason-' + item.lead_code },
            '原帖暂时无法完成验活（可能处于冷却、离线、平台不支持或风控限制）。系统不会自动绕过验活，也不会暗开付费源或突破冷却。你可以人工确认后跳过本次验活并继续推送，或取消本次推送。',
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
                'data-testid': 'push-verify-confirm-' + item.lead_code,
                disabled: busy,
                onClick: confirmUnverified,
              },
              '仍确认推送（跳过本次验活）',
            ),
            h(
              'button',
              {
                type: 'button',
                className: 'btn ghost',
                'data-testid': 'push-verify-cancel-' + item.lead_code,
                disabled: busy,
                onClick: () => setVerifyAsk(null),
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
          h('span', null, '上次发送结果不确定，不自动重发；可先核对后撤销授权。'),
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
            h(
              'span',
              null,
              targetIsSimulated(item.target)
                ? '本地模拟交付（无真实外发）'
                : '已推送至 ' + deliveryChannelLabel(item.target, item),
            ),
            h('span', null, item.delivery_ref ? '已有交付记录' : ''),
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
          h('div', { className: 'ds-note' }, '回执口径：A 已联系不计成交；B 未联系；C 不感兴趣；仅 D 已成单计为成交。支持多阶段改点（如先 A 后 D/C），飞书卡片超过 14 天后自动降级为本地留痕。'),
        )
      : null,
    item.status === 'revoked' || item.status === 'blocked'
      ? h('div', { className: 'ds-note' }, '该待推送授权已撤销或被阻断，不会再执行发送。')
      : null,
    h(
      'details',
      { className: 'ds-more', 'data-testid': 'push-original-' + item.lead_code },
      h('summary', null, '查看原帖原文（含联系方式，默认折叠）'),
      h(
        'div',
        { className: 'ds-evidence', 'data-testid': 'push-original-text-' + item.lead_code },
        String(item.text || item.quote || '') || '（无原文）',
      ),
    ),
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
        h('div', null, '推送目标：' + String(item.target || '—')),
        item.delivery_ref ? h('div', null, '交付记录：' + String(item.delivery_ref)) : null,
        item.authorization_id ? h('div', null, '授权记录：' + String(item.authorization_id)) : null,
        item.last_error ? h('div', null, '最近错误：' + String(item.last_error)) : null,
      ),
    ),
  ]
  if (embedded) {
    return h(
      'div',
      {
        className: 'ds-lead ds-push-card ds-push-embedded',
        'data-testid': 'push-detail-' + item.lead_code,
      },
      headNodes,
      tailNodes,
    )
  }
  return h(
    'li',
    {
      ref: cardRef,
      className: 'ds-lead ds-push-card' + (focus ? ' ds-push-focus' : ''),
      'data-testid': 'push-' + item.lead_code,
      'data-focus': focus ? 'true' : undefined,
      tabIndex: focus ? -1 : undefined,
      'aria-current': focus ? 'true' : undefined,
    },
    headNodes,
    tailNodes,
  )
}
const PUSH_SUB_LABELS = { unpushed: '待推送', sent: '已推送', contacted: '已联系' }
const PUSH_SUB_TONE = { unpushed: 'acc', sent: 'ok', contacted: 'ok' }
const PUSH_SUB_NEXT = { unpushed: '推送执行卡', sent: '等待回执', contacted: '已联系，跟进中' }
const PUSH_SUB_EMPTY = {
  unpushed: {
    title: '这一环节还没有线索',
    hint: '没有待推送的线索。审核通过后会停在这里，等你推送执行卡。',
  },
  sent: {
    title: '这一环节还没有线索',
    hint: '还没有推送记录。审核通过后，推送执行卡会出现在这里；回执状态与多阶段跟进记录会同步展示。',
  },
  contacted: {
    title: '这一环节还没有线索',
    hint: '还没有已联系的线索。记回执 A 后出现在这里。',
  },
}

function deliveryMatchesPushSub(item, sub) {
  if (!item || typeof item !== 'object') return false
  const code = deliveryFeedbackCode(item)
  if (sub === 'sent') return item.status === 'delivered'
  if (sub === 'contacted') return code === 'A'
  return item.status !== 'delivered'
}

function pushSubCountsOf(items) {
  const counts = { unpushed: 0, sent: 0, contacted: 0 }
  ;(items || []).forEach((item) => {
    if (!item || typeof item !== 'object') return
    if (item.status === 'delivered') {
      counts.sent += 1
      if (deliveryFeedbackCode(item) === 'A') counts.contacted += 1
    } else {
      counts.unpushed += 1
    }
  })
  return counts
}

function pushItemPack(item, runs, packs) {
  const lead = deliveryItemToLead(item, runs)
  const key = leadPackName(lead)
  if (!key) return { key: 'other', label: '未分类' }
  return { key, label: packShortLabelForLead(lead, packs) || key }
}

// 当前 DSH 实时界面「线索处理」紧凑行：线索 ID / 分类点+分类名 / 加粗标题 + 单行摘要 /
// 状态徽标 / 右侧下一步链接（待推送=推送执行卡，已推送=等待回执，已联系=已联系，跟进中）。
// 待推送列表绝不铺开原文正文；完整原文只在点开后的抽屉中折叠展示。
function PushRow(props) {
  const item = props.item || {}
  const sub = props.sub || 'unpushed'
  const code = String(item.lead_code || '')
  const preview = pushCardPreview(item)
  const pack = pushItemPack(item, props.runs || [], props.packs || [])
  const platformName = platformDisplayLabel(item.platform, item.platform_label)
  const focus = Boolean(props.focus)
  const rowRef = React.useRef ? React.useRef(null) : { current: null }
  React.useEffect(() => {
    if (!focus) return undefined
    const node = rowRef.current
    if (node && typeof node.scrollIntoView === 'function') {
      try {
        node.scrollIntoView({ block: 'start', behavior: 'smooth' })
      } catch (error) {
        node.scrollIntoView()
      }
    }
    return undefined
  }, [focus, code])
  const open = () => {
    if (typeof props.onOpen === 'function') props.onOpen(code)
  }
  return h(
    'div',
    {
      ref: rowRef,
      className: 'row flow clickable ds-push-row' + (focus ? ' ds-push-focus' : ''),
      role: 'button',
      tabIndex: focus ? -1 : 0,
      'data-testid': 'push-' + code,
      'data-push-sub': sub,
      'data-focus': focus ? 'true' : undefined,
      'aria-current': focus ? 'true' : undefined,
      onClick: open,
      onKeyDown: (event) => {
        if (event && (event.key === 'Enter' || event.key === ' ')) {
          event.preventDefault()
          open()
        }
      },
    },
    h(
      'span',
      { className: 'ds-flow-code' },
      code ? code : h('span', { className: 'badge warn' }, '无编号'),
    ),
    h(
      'span',
      { className: 'cell' },
      h('span', { className: 'packdot', 'data-pack': pack.key }),
      h('span', { className: 'packname' }, pack.label),
    ),
    h(
      'span',
      { className: 'cell ds-flow-platform', 'data-testid': 'push-row-platform-' + code },
      h('span', { className: 'badge' }, platformName),
    ),
    h(
      'span',
      { className: 't ds-flow-copy' },
      h('b', { title: preview.title, 'data-testid': 'push-title-' + code }, preview.title),
      preview.summary
        ? h(
            'span',
            { className: 'ds-flow-summary', title: preview.summary, 'data-testid': 'push-summary-' + code },
            preview.summary,
          )
        : null,
    ),
    h(
      'span',
      { className: 'ds-flow-statuses' },
      h(
        'span',
        { className: 'badge ' + (PUSH_SUB_TONE[sub] || ''), 'data-testid': 'push-status-' + code },
        PUSH_SUB_LABELS[sub] || sub,
      ),
    ),
    h(
      'button',
      {
        type: 'button',
        className: 'nextstep',
        'data-testid': 'push-next-' + code,
        onClick: (event) => {
          if (event && event.stopPropagation) event.stopPropagation()
          open()
        },
      },
      PUSH_SUB_NEXT[sub] || '',
    ),
    h('span', { className: 'chev', 'aria-hidden': 'true' }, '›'),
  )
}

function PushTimeline(props) {
  const item = (props && props.item) || {}
  const feedbackCode = deliveryFeedbackCode(item)
  const delivered = item.status === 'delivered'
  const archived = Boolean(feedbackCode) && feedbackCode !== 'A'
  const batchText = item.batch_id ? '批次 ' + String(item.batch_id) : '已入库'
  const feedbackText =
    feedbackCode === 'A'
      ? '已联系'
      : feedbackCode === 'B'
        ? '未联系'
        : feedbackCode === 'C'
          ? '不感兴趣'
          : feedbackCode === 'D'
            ? '已成单'
            : '等待回执'
  const steps = [
    { key: 'in', label: '入库', done: true, text: batchText },
    { key: 'review', label: '审核', done: true, text: '通过' },
    { key: 'code', label: '编号', done: Boolean(item.lead_code), text: String(item.lead_code || '待补编号') },
    { key: 'push', label: '推送', done: delivered, text: delivered ? '执行卡已发' : '未推送' },
    { key: 'feedback', label: '回执', done: Boolean(feedbackCode), text: feedbackText },
    { key: 'archive', label: '归档', done: archived, text: archived ? '已归档' : '未归档' },
  ]
  const current = steps.findIndex((step) => !step.done)
  return h(
    'ol',
    { className: 'timeline', 'data-testid': 'push-timeline-' + String(item.lead_code || '') },
    steps.map((step, index) =>
      h(
        'li',
        {
          key: step.key,
          'data-step': step.key,
          className: step.done ? 'done' : index === current ? 'current' : '',
        },
        h('span', { className: 'tdot', 'aria-hidden': 'true' }, step.done ? '✓' : String(index + 1)),
        h('span', { className: 'tlabel' }, step.label),
        h('span', { className: 'ttext' }, step.text),
      ),
    ),
  )
}

function PushDrawer(props) {
  const item = props.item || null
  const sub = props.sub || 'unpushed'
  const code = item ? String(item.lead_code || '') : ''
  const runs = props.runs || []
  const packs = props.packs || []
  const drawerRef = React.useRef ? React.useRef(null) : { current: null }
  React.useEffect(() => {
    if (!item || typeof document === 'undefined' || !document.addEventListener) return undefined
    const el = drawerRef.current
    const previous = document.activeElement
    const focusables = () => {
      if (!el || typeof el.querySelectorAll !== 'function') return []
      return Array.prototype.slice
        .call(el.querySelectorAll('button, a[href], input, textarea, select, summary, [tabindex]:not([tabindex="-1"])'))
        .filter((node) => !node.disabled)
    }
    const first = focusables()[0]
    if (first && typeof first.focus === 'function') first.focus()
    const onKey = (event) => {
      if (!event) return
      if (event.key === 'Escape') {
        if (typeof props.onClose === 'function') props.onClose()
        return
      }
      if (event.key !== 'Tab') return
      const list = focusables()
      if (!list.length) return
      const index = list.indexOf(document.activeElement)
      if (event.shiftKey && index <= 0) {
        event.preventDefault()
        if (list[list.length - 1].focus) list[list.length - 1].focus()
      } else if (!event.shiftKey && index === list.length - 1) {
        event.preventDefault()
        if (list[0].focus) list[0].focus()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      if (previous && typeof previous.focus === 'function') previous.focus()
    }
  }, [code])
  if (!item) return null
  const preview = pushCardPreview(item)
  const packLabel = pushItemPack(item, runs, packs).label
  const feedbackCode = deliveryFeedbackCode(item)
  const targetList = Array.isArray(props.targets) ? props.targets : []
  const platformName = platformDisplayLabel(item.platform, item.platform_label)
  const nextText = PUSH_SUB_NEXT[sub] || ''
  const createdText = item.created_at || item.delivered_at || item.observed_at || ''
  const scoreInfo = leadScoreInfo(item)
  const scoreText = scoreInfo.score > 0 ? String(scoreInfo.score) + ' · ' + scoreInfo.verdict : '未评分'
  const close = () => {
    if (typeof props.onClose === 'function') props.onClose()
  }
  const localCard = h(PushCard, {
    embedded: true,
    previewOpen: true,
    item,
    targets: targetList,
    busy: props.busy,
    switchingClient: props.switchingClient,
    act: props.act,
    scopeKey: props.scopeKey,
  })
  const nextBody =
    sub === 'unpushed'
      ? h(
          React.Fragment,
          null,
          localCard,
          h(
            'div',
            { className: 'ds-note' },
            '已通过，停在「待推送」。可在上方查看完整情报卡预览并点「重新生成话术」，再选择推送目标二次确认后推送；本地模拟通道仅写入本工作区记录，不会真实外发。',
          ),
          h(
            'div',
            { className: 'ds-note', 'data-testid': 'push-drawer-channel-note-' + code },
            '通道说明：飞书/企微为真实通道，受发前验活与人工二次确认门禁约束，绝不自动推卡；本地模拟通道仅用于离线验收与回退，不代表真实推送成功。',
          ),
        )
      : sub === 'sent'
        ? h(
            React.Fragment,
            null,
            h(
              'div',
              { className: 'ds-hintbox', 'data-testid': 'push-drawer-hint-' + code },
              '已发出执行反馈卡，等待回执。可在下方登记 A/B/C/D，飞书卡片支持手机直点多阶段回传并随回执同步刷新；超过 14 天自动降级为本地留痕。',
            ),
            localCard,
            h(
              'div',
              { className: 'ds-note' },
              '执行反馈卡已发出；回执由人在下方登记 A/B/C/D，支持先点 A 再改点 D/C。真实通道请以平台回执为准。',
            ),
            h(
              'div',
              { className: 'ds-note', 'data-testid': 'push-drawer-channel-note-' + code },
              '通道说明：飞书卡片回调支持多阶段回传与操作人留痕（群聊可配置允许操作人白名单）；本地模拟通道仅登记本工作区回执，无外部回传。',
            ),
          )
        : sub === 'contacted'
          ? h(
              React.Fragment,
              null,
              h(
                'div',
                { className: 'ds-hintbox', 'data-testid': 'push-drawer-hint-' + code },
                '已记回执：已联系',
              ),
              localCard,
              h(
                'div',
                { className: 'ds-note' },
                '执行反馈卡已发出；回执由人在下方登记 A/B/C/D，支持多阶段改点。真实通道请以平台回执为准。',
              ),
              h(
                'div',
                { className: 'ds-note', 'data-testid': 'push-drawer-channel-note-' + code },
                '通道说明：下方 A/B/C/D 回执会同步更新本工作区漏斗与线索状态；飞书卡片超过 14 天后自动降级为本地留痕。',
              ),
            )
          : localCard
  return h(
    'div',
    { className: 'ds-drawer-layer', 'data-testid': 'push-drawer-layer' },
    h('div', { className: 'ds-drawer-mask', 'data-testid': 'push-drawer-mask', onClick: close }),
    h(
      'aside',
      {
        className: 'ds-drawer',
        role: 'dialog',
        'aria-modal': 'true',
        'aria-label': '线索详情',
        'data-testid': 'push-drawer',
        ref: drawerRef,
      },
      h(
        'div',
        { className: 'dhead' },
        h(
          'div',
          { className: 'dh1' },
          h('b', { title: preview.title, 'data-testid': 'push-drawer-title-' + code }, preview.title),
          h(
            'div',
            { className: 'dh2' },
            h(
              'span',
              { className: 'badge ' + (PUSH_SUB_TONE[sub] || ''), 'data-testid': 'push-drawer-status-' + code },
              PUSH_SUB_LABELS[sub] || sub,
            ),
            h('span', null, packLabel),
            code ? h('span', { className: 'ds-mono' }, code) : null,
          ),
        ),
        h(
          'button',
          {
            type: 'button',
            className: 'ds-close',
            'data-testid': 'push-drawer-close',
            'aria-label': '关闭线索详情',
            onClick: close,
          },
          '×',
        ),
      ),
      h(
        'div',
        { className: 'dbody' },
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '原帖摘要'),
          h('div', { className: 'quote', 'data-testid': 'push-drawer-summary-' + code }, preview.summary || '—'),
        ),
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '来源'),
          h(
            'div',
            { className: 'ds-muted', 'data-testid': 'push-drawer-platform-' + code },
            '平台：' + platformName,
          ),
          h(
            'dl',
            { className: 'kv' },
            h('dt', null, '作者'),
            h('dd', null, displayAuthorName(item.author_display) || '—'),
            h('dt', null, '入库时间'),
            h('dd', { 'data-testid': 'push-drawer-created-' + code }, createdText ? shortStamp(createdText) : '—'),
            h('dt', null, '评分'),
            h('dd', null, scoreText),
            h('dt', null, '原帖'),
            h(
              'dd',
              null,
              leadLinkArea(item, {
                directLabel: isCommentLead(item) ? '打开评论链接' : '打开' + platformName + '原文',
                disabledLabel: '原文链接不可用',
              }) || '—',
            ),
          ),
        ),
        h('div', { className: 'sec' }, h('h4', null, '流转进度'), h(PushTimeline, { item })),
        h(
          'div',
          { className: 'sec' },
          h('h4', null, '下一步'),
          h('div', { className: 'next-hint' }, nextText),
          nextBody,
        ),
      ),
    ),
  )
}

function deliveredEntriesOf(deliveries, taskFilter, packFilter, runs, packs) {
  const source = deliveries && typeof deliveries === 'object' ? deliveries : {}
  const items = Array.isArray(source.items)
    ? source.items
    : Array.isArray(source.deliveries)
      ? source.deliveries
      : []
  const records = Array.isArray(source.delivery_records) ? source.delivery_records : []
  const entries = []
  const seen = {}
  items
    .filter((item) => item && item.status === 'delivered')
    .forEach((item) => {
      const key = String(item.delivery_ref || item.lead_code || item.lead_id || '')
      if (!key || seen[key]) return
      seen[key] = true
      entries.push({ key, item, record: null })
    })
  records.forEach((record) => {
    if (!record || typeof record !== 'object') return
    const ref = String(record.delivery_ref || '')
    const code = String(record.lead_code || '')
    let entry = ref ? entries.find((candidate) => String(candidate.item.delivery_ref || '') === ref) : null
    if (!entry && code) {
      entry = entries.find(
        (candidate) => String(candidate.item.lead_code || '') === code && !candidate.record,
      )
    }
    const fallbackItem =
      items.find(
        (item) =>
          item &&
          ((ref && String(item.delivery_ref || '') === ref) ||
            (code && String(item.lead_code || '') === code)),
      ) || {}
    if (entry) {
      entry.record = record
      if (!entry.item || !entry.item.lead_code) entry.item = fallbackItem
    } else {
      const key = ref || code || String(record.delivery_id || entries.length)
      if (seen[key]) return
      seen[key] = true
      entries.push({ key, item: fallbackItem, record })
    }
  })
  return entries
    .map((entry) => {
      const item = entry.item && typeof entry.item === 'object' ? entry.item : {}
      const record = entry.record && typeof entry.record === 'object' ? entry.record : {}
      const merged = Object.assign({}, item, {
        lead_code: item.lead_code || record.lead_code || '',
        platform: item.platform || record.platform || '',
        platform_label: item.platform_label || record.platform_label || '',
        target: record.target || item.target || '',
        target_label: record.target_label || item.target_label || '',
        delivery_ref: record.delivery_ref || item.delivery_ref || '',
        delivered_at: record.delivered_at || item.delivered_at || '',
        feedback: record.feedback || item.feedback || null,
        chat_type: record.chat_type || item.chat_type || '',
      })
      return { key: entry.key, item: merged, record }
    })
    .filter((entry) => {
      if (!entry.item.lead_code && !entry.item.delivery_ref) return false
      if (taskFilter && String(entry.item.task_id || entry.record.task_id || '') !== taskFilter) return false
      if (packFilter && packFilter !== 'all') {
        if (pushItemPack(entry.item, runs, packs).key !== String(packFilter)) return false
      }
      return true
    })
}

function DeliveredRecordsPanel(props) {
  const deliveries = props.deliveries || { items: [] }
  const runs = props.runs || []
  const packs = props.packs || []
  const scopeKey = String(props.scopeKey || '')
  const scopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  scopeRef.current = scopeKey
  const busy = Boolean(props.busy) || Boolean(props.switchingClient) || Boolean(props.localBusy)
  const entries = deliveredEntriesOf(
    deliveries,
    String(props.taskFilter || ''),
    String(props.packFilter || 'all'),
    runs,
    packs,
  )
  const hasFeishuEntry = entries.some((entry) => String(entry.item.target || '') === 'feishu_im')
  const [feishuChatType, setFeishuChatType] = React.useState('')
  React.useEffect(() => {
    if (!hasFeishuEntry) return undefined
    let cancelled = false
    const requestScope = scopeKey
    Promise.resolve()
      .then(() => requestJson(API + '/settings/sinks'))
      .then((doc) => {
        if (cancelled || scopeRef.current !== requestScope) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        const config = doc && doc.config && typeof doc.config === 'object' ? doc.config : {}
        const feishu =
          doc && doc.feishu && typeof doc.feishu === 'object' ? doc.feishu : config.feishu || {}
        setFeishuChatType(String(feishu.chat_type || '').trim().toLowerCase())
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [scopeKey, hasFeishuEntry])
  if (entries.length === 0) {
    if (!props.hasAnyDelivered) {
      return h(
        'div',
        { className: 'empty', 'data-testid': 'push-empty-sent' },
        h('b', null, PUSH_SUB_EMPTY.sent.title),
        h('span', null, props.loading ? '载入中…' : PUSH_SUB_EMPTY.sent.hint),
      )
    }
    return h(
      'div',
      { className: 'ds-card ds-delivered-panel', 'data-testid': 'delivered-records-panel' },
      h('div', { className: 'ds-title' }, '已推送记录 · 多阶段跟进（共 0 条）'),
      h(
        'div',
        { className: 'ds-muted', 'data-testid': 'delivered-records-empty' },
        props.loading ? '载入中…' : '当前筛选条件下暂无可显示的已推送记录。',
      ),
    )
  }
  return h(
    'div',
    { className: 'ds-card ds-delivered-panel', 'data-testid': 'delivered-records-panel' },
    h(
      'div',
      { className: 'ds-title' },
      '已推送记录 · 多阶段跟进（共 ' + entries.length + ' 条）',
    ),
    h(
      'div',
      { className: 'ds-muted' },
      '全部已交付执行反馈卡都会列在这里；支持先点 A 再改点 D/C，状态、操作人与更新时间实时同步；飞书卡片超过 14 天自动降级留痕。',
    ),
    entries.length
      ? h(
          'div',
          { className: 'ds-col ds-delivered-list' },
          entries.map((entry) => {
            const item = entry.item
            const record = entry.record || {}
            const key = String(entry.key || item.lead_code || '')
            const code = String(item.lead_code || record.lead_code || '')
            const feedback = item.feedback && typeof item.feedback === 'object' ? item.feedback : null
            const badge = feedbackFollowBadge(feedback)
            const preview = pushCardPreview(item)
            const platformName = platformDisplayLabel(item.platform, item.platform_label)
            const channelRecord = Object.assign({}, record, {
              chat_type:
                record.chat_type ||
                item.chat_type ||
                (String(item.target || '') === 'feishu_im' ? feishuChatType : ''),
            })
            const channel = deliveryChannelLabel(item.target, channelRecord)
            const deliveredAt = formatAge(item.delivered_at || record.delivered_at || '')
            const deliveryRef = String(item.delivery_ref || record.delivery_ref || '')
            const operatorId =
              feedback && feedback.operator_id !== undefined && feedback.operator_id !== null
                ? String(feedback.operator_id).trim()
                : ''
            const updatedAt = feedback
              ? formatAge(feedback.updated_at || feedback.recorded_at || '')
              : ''
            const sendFeedback = (letter) => {
              if (busy || !deliveryRef || typeof props.act !== 'function') return
              props.act(
                () =>
                  requestJson(API + '/deliveries/' + encodeURIComponent(deliveryRef) + '/feedback', {
                    method: 'POST',
                    body: {
                      actor: 'human',
                      reply: letter,
                      source: 'sidebar',
                      operator_id: '本机侧栏操作人',
                    },
                  }),
                (doc) => feedbackNoticeText(letter, doc),
              )
            }
            return h(
              'div',
              {
                key: scopeKey + ':' + key,
                className: 'row flow ds-delivered-record',
                'data-testid': 'delivered-record-' + key,
                'data-feedback': badge.code,
              },
              h('span', { className: 'ds-flow-code' }, code || key),
              h(
                'span',
                { className: 'cell ds-delivered-platform', 'data-testid': 'delivered-platform-' + key },
                '来源平台：' + platformName,
              ),
              h(
                'span',
                { className: 't ds-flow-copy' },
                h('b', { title: preview.title, 'data-testid': 'delivered-title-' + key }, preview.title),
                preview.summary
                  ? h(
                      'span',
                      { className: 'ds-flow-summary', title: preview.summary, 'data-testid': 'delivered-summary-' + key },
                      preview.summary,
                    )
                  : null,
              ),
              h(
                'span',
                { className: 'ds-flow-statuses' },
                h(
                  'span',
                  { className: 'badge ' + badge.tone, 'data-testid': 'delivered-feedback-state-' + key },
                  badge.label,
                ),
                h(
                  'span',
                  { className: 'ds-muted', 'data-testid': 'delivered-channel-' + key },
                  '通道：' + channel,
                ),
                h(
                  'span',
                  { className: 'ds-muted', 'data-testid': 'delivered-time-' + key },
                  '推送时间：' + (deliveredAt || '—'),
                ),
                h(
                  'span',
                  { className: 'ds-muted', 'data-testid': 'delivered-operator-' + key },
                  '操作人：' + (operatorId || '—'),
                ),
                h(
                  'span',
                  { className: 'ds-muted', 'data-testid': 'delivered-updated-' + key },
                  '更新时间：' + (updatedAt || '—'),
                ),
              ),
              h(
                'div',
                { className: 'ds-feedback-row' },
                ['A', 'B', 'C', 'D'].map((letter) =>
                  h(
                    'button',
                    {
                      key: letter,
                      type: 'button',
                      className: 'btn mini',
                      'data-testid': 'delivered-feedback-' + letter + '-' + key,
                      disabled: busy || !deliveryRef,
                      onClick: () => sendFeedback(letter),
                    },
                    FEEDBACK_LABELS[letter],
                  ),
                ),
              ),
            )
          }),
        )
      : h(
          'div',
          { className: 'ds-muted', 'data-testid': 'delivered-records-empty' },
          props.loading ? '载入中…' : '暂无已推送记录；在「待推送」确认推送后会出现在这里。',
        ),
  )
}

function PushView(props) {
  const data = props.data || {}
  const deliveries = data.deliveries || { items: [], targets: [] }
  const allItems = Array.isArray(deliveries.items) ? deliveries.items : []
  const taskFilter = String(props.taskFilter || '')
  const runs = props.runs || data.runs || []
  const packs = data.packs || []
  const targetOptions = deliveryTargetOptions(deliveries)
  const items = taskFilter
    ? allItems.filter((item) => String((item && item.task_id) || '') === taskFilter)
    : allItems
  const scopeKey = String(props.scopeKey || '')
  const [innerSub, setInnerSub] = React.useState('unpushed')
  const [innerPackFilter, setInnerPackFilter] = React.useState('all')
  const [openCode, setOpenCode] = React.useState('')
  const sub = props.sub && PUSH_SUB_LABELS[props.sub] ? props.sub : innerSub
  const packFilter = props.packFilter !== undefined ? props.packFilter : innerPackFilter
  const pickSub = (next) => {
    if (typeof props.onSubChange === 'function') props.onSubChange(next)
    else setInnerSub(next)
    setOpenCode('')
  }
  const pickPack = (next) => {
    if (typeof props.onPackFilterChange === 'function') props.onPackFilterChange(next)
    else setInnerPackFilter(next)
    setOpenCode('')
  }
  React.useEffect(() => {
    setInnerPackFilter('all')
    setOpenCode('')
  }, [scopeKey])
  React.useEffect(() => {
    setOpenCode('')
  }, [sub, taskFilter, packFilter])
  const counts = props.counts || pushSubCountsOf(items)
  const allDeliveredCount = deliveredEntriesOf(
    deliveries,
    taskFilter,
    'all',
    runs,
    packs,
  ).length
  const visibleItems = items.filter((item) => deliveryMatchesPushSub(item, sub))
  const focusCode = String(props.focusLeadCode || '')
  const focusNonce = String(props.focusNonce || '')
  const focusHit = focusCode
    ? visibleItems.some((item) => String((item && item.lead_code) || '') === focusCode)
    : false
  React.useEffect(() => {
    if (!focusCode) return
    const hit = visibleItems.some((item) => String((item && item.lead_code) || '') === focusCode)
    if (hit) setOpenCode(focusCode)
  }, [focusCode, focusNonce, sub])
  // 当前 DSH 实时界面：包筛选固定 4 胶囊、无计数、不改变环节/管线计数。
  const packFiltered = visibleItems.filter((item) => {
    if (!packFilter || packFilter === 'all') return true
    return pushItemPack(item, runs, packs).key === String(packFilter)
  })
  const openItem = openCode
    ? visibleItems.find((item) => String((item && item.lead_code) || '') === openCode) || null
    : null
  const empty = PUSH_SUB_EMPTY[sub] || PUSH_SUB_EMPTY.unpushed
  const shownRows = packFiltered.slice(0, 200)
  return h(
    'div',
    { className: 'ds-col', 'data-testid': 'push-panel', 'data-push-sub': sub },
    h(
      'div',
      { className: 'filters', 'data-testid': 'push-filters' },
      h('span', { className: 'flabel' }, '包'),
      h(
        'button',
        {
          type: 'button',
          className: packFilter === 'all' ? 'on' : '',
          'aria-pressed': packFilter === 'all' ? 'true' : 'false',
          'data-testid': 'push-pack-all',
          onClick: () => pickPack('all'),
        },
        '全部',
      ),
      REVIEW_PACK_FILTERS.filter((entry) => entry.key !== 'all').map((entry) =>
        h(
          'button',
          {
            key: entry.key,
            type: 'button',
            className: packFilter === entry.key ? 'on' : '',
            'aria-pressed': packFilter === entry.key ? 'true' : 'false',
            'data-testid': 'push-pack-filter-' + entry.key,
            onClick: () => pickPack(entry.key),
          },
          entry.label,
        ),
      ),
      h('span', { className: 'flabel', style: { marginLeft: 16 } }, '环节'),
      ['unpushed', 'sent', 'contacted'].map((key) =>
        h(
          'button',
          {
            key,
            type: 'button',
            className: sub === key ? 'on' : '',
            'aria-pressed': sub === key ? 'true' : 'false',
            'data-testid': 'push-filter-' + key,
            onClick: () => pickSub(key),
          },
          PUSH_SUB_LABELS[key],
        h(
          'span',
          { className: 'n' },
          String(
            key === 'sent'
              ? allDeliveredCount
              : Number((counts && counts[key]) || 0),
          ),
        ),
        ),
      ),
    ),
    focusCode && !focusHit && !props.loading
      ? h(
          'div',
          { className: 'ds-note', 'data-testid': 'push-focus-missing' },
          '未在「' +
            PUSH_SUB_LABELS[sub] +
            '」中找到线索 ' +
            focusCode +
            ' 的记录；它可能已被处理、撤出或不在该环节，请切换上方环节查看。',
        )
      : null,
    packFiltered.length > 200
      ? h(
          'div',
          { className: 'ds-overflow-bar', 'data-testid': 'push-overflow-note' },
          '共 ' + packFiltered.length + ' 条 · 已显示前 200 条',
        )
      : null,
    sub === 'sent'
      ? h(DeliveredRecordsPanel, {
          deliveries,
          runs,
          packs,
          taskFilter,
          packFilter,
          busy: props.busy,
          switchingClient: props.switchingClient,
          act: props.act,
          scopeKey: scopeKey,
          loading: props.loading,
          hasAnyDelivered: allDeliveredCount > 0,
        })
      : shownRows.length
        ? h(
            'div',
            { className: 'list ds-flow-list', 'data-testid': 'push-list' },
            shownRows.map((item) =>
              h(PushRow, {
                key: scopeKey + ':' + String(item.lead_code || '') + ':' + String(item.content_revision || ''),
                item,
                sub,
                runs,
                packs,
                focus: Boolean(focusCode && String(item.lead_code || '') === focusCode),
                onOpen: setOpenCode,
              }),
            ),
          )
        : h(
            'div',
            { className: 'empty', 'data-testid': 'push-empty-' + sub },
            h('b', null, empty.title),
            h('span', null, props.loading ? '载入中…' : empty.hint),
          ),
    openItem
      ? h(PushDrawer, {
          item: openItem,
          sub,
          runs,
          packs,
          targets: targetOptions,
          busy: props.busy,
          switchingClient: props.switchingClient,
          act: props.act,
          scopeKey,
          onClose: () => setOpenCode(''),
        })
      : null,
  )
}

const LIBRARY_PAGE_SIZE = 200
const LIBRARY_FETCH_LIMIT = 500

function leadFeedbackCodeOf(lead) {
  if (!lead || typeof lead !== 'object') return ''
  const code = String(lead.feedback_code || '').trim().toUpperCase()
  return code === 'A' || code === 'B' || code === 'C' || code === 'D' ? code : ''
}

// 当前 DSH 实时界面线索库状态徽标：已拒绝(红)、待审核(琥珀)、已推送(绿)、
// 不感兴趣(红)、已联系(黄)、已成单(绿)、未联系(灰)。
function leadLibraryBadge(lead) {
  if (!lead || typeof lead !== 'object') return { label: '状态未知', tone: '' }
  const state = String(lead.state || 'pending_review')
  const code = leadFeedbackCodeOf(lead)
  if (state === 'approved') {
    if (code === 'A') return { label: '已联系', tone: 'warn' }
    if (code === 'B') return { label: '未联系', tone: '' }
    if (code === 'C') return { label: '不感兴趣', tone: 'err' }
    if (code === 'D') return { label: '已成单', tone: 'ok' }
    if (Number(lead.delivery_count || 0) > 0) return { label: '已推送', tone: 'ok' }
    return { label: '待推送', tone: 'acc' }
  }
  if (state === 'rejected_human' || state === 'rejected_auto') return { label: '已拒绝', tone: 'err' }
  if (state === 'pending_review') return { label: '待审核', tone: 'warn' }
  if (state === 'needs_rejudge') return { label: '待重判', tone: 'warn' }
  if (state === 'unresolved' || state === 'decided_other') return { label: '未判定', tone: '' }
  return { label: leadStateLabel(state, lead), tone: '' }
}

function leadLibraryStamp(lead) {
  const raw = cleanLeadText(lead && (lead.created_at || lead.published_at))
  if (!raw) return { day: '—', full: '' }
  const full = raw.replace('T', ' ').replace(/\.\d+/, '').slice(0, 16)
  return { day: full.slice(0, 10), full }
}

function leadLibraryTimeKey(lead) {
  const raw = cleanLeadText(lead && (lead.created_at || lead.published_at))
  if (!raw) return 0
  const parsed = Date.parse(raw)
  return isFinite(parsed) ? parsed : 0
}

function compareLibraryLeads(a, b) {
  const timeDiff = leadLibraryTimeKey(b) - leadLibraryTimeKey(a)
  if (timeDiff !== 0) return timeDiff
  const idDiff = Number((b && b.lead_id) || 0) - Number((a && a.lead_id) || 0)
  if (idDiff !== 0) return idDiff
  return String((b && b.lead_code) || '').localeCompare(String((a && a.lead_code) || ''))
}

function numOrNull(value) {
  if (value === undefined || value === null || value === '') return null
  const number = Number(value)
  return isFinite(number) ? number : null
}

function LeadsView(props) {
  const data = props.data || {}
  const packs = data.packs || []
  const busy = Boolean(props.busy) || Boolean(props.switchingClient)
  const scopeKey = String(props.scopeKey || '')
  const baselineStatus =
    data.status && data.status.status && typeof data.status.status === 'object' ? data.status.status : null
  const [scopeMode, setScopeMode] = React.useState('all')
  const [allStatus, setAllStatus] = React.useState(null)
  const [includePending, setIncludePending] = React.useState(true)
  const [includeRejected, setIncludeRejected] = React.useState(true)
  const [packFilter, setPackFilter] = React.useState('all')
  const [search, setSearch] = React.useState('')
  const [rawView, setView] = React.useState(null)
  const view = rawView && rawView.scopeKey === scopeKey ? rawView : null
  const [loading, setLoading] = React.useState(false)
  const [filterError, setFilterError] = React.useState(null)
  const [rangeError, setRangeError] = React.useState('')
  const [visibleLimit, setVisibleLimit] = React.useState(LIBRARY_PAGE_SIZE)
  const [appendLoading, setAppendLoading] = React.useState(false)
  const [appendError, setAppendError] = React.useState('')
  const [exported, setExported] = React.useState([])
  const [reloadTick, setReloadTick] = React.useState(0)
  const lastScopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }

  // 作用域切换：清空本地搜索、包/复选筛选与导出列表（不串客户）。
  React.useEffect(() => {
    if (lastScopeRef.current === scopeKey) return
    lastScopeRef.current = scopeKey
    setSearch('')
    setPackFilter('all')
    setIncludePending(true)
    setIncludeRejected(true)
    setScopeMode('all')
    setRangeError('')
    setExported([])
    setView(null)
    setAllStatus(null)
    setFilterError(null)
    setVisibleLimit(LIBRARY_PAGE_SIZE)
  }, [scopeKey])

  // 线索库读取：先读 /status 确定范围（all / ran），再只读 GET /leads。
  // 新后端支持 ?library=1 返回精确 total/pack_counts/has_more；当前 DSH 预览
  // 引擎（基线）会忽略这些参数，此时自动降级为本地按已载入行过滤/排序/分页。
  React.useEffect(() => {
    let cancelled = false
    const requestScope = String(props.scopeKey || '')
    const needRan = scopeMode === 'ran'
    const scopeQuery = needRan ? { scope: 'ran' } : {}
    setLoading(true)
    setFilterError(null)
    setAppendError('')
    const run = async () => {
      try {
        const statusRaw = await requestJson(API + '/status' + withQuery('', scopeQuery))
        if (cancelled) return
        if (requestScope && !responseScopeMatches(requestScope, statusRaw)) {
          setView({
            scopeKey: requestScope,
            mode: 'empty',
            leads: [],
            library: null,
            rawCount: 0,
            truncated: false,
            ranStatus: null,
          })
          setVisibleLimit(LIBRARY_PAGE_SIZE)
          setLoading(false)
          return
        }
        const fetchedStatus =
          statusRaw && statusRaw.status && typeof statusRaw.status === 'object' ? statusRaw.status : null
        if (needRan) {
          if (!statusRaw || statusRaw.scope !== 'ran') {
            // 【live 引擎兼容】旧后端忽略 ?scope=ran：用 /runs 批次集合 + /leads 的批次归属
            // 在前端自算「跑过的批次」及统计；自算不完整时诚实回退并说明。
            let runsList = Array.isArray(data.runs) ? data.runs : []
            if (!runsList.length) {
              const runsDoc = await requestJson(API + '/runs')
              if (cancelled) return
              if (requestScope && !responseScopeMatches(requestScope, runsDoc)) {
                setView(null)
                setScopeMode('all')
                setRangeError('响应作用域不匹配，已丢弃并恢复显示全部历史。')
                setLoading(false)
                return
              }
              runsList = (runsDoc && runsDoc.runs) || []
            }
            const ranSet = ranBatchIdsOf(runsList)
            if (!Object.keys(ranSet).length) {
              setView(null)
              setScopeMode('all')
              setRangeError('当前引擎未提供「只看跑过的批次」范围（没有可用的运行批次），已恢复显示全部历史。')
              setLoading(false)
              return
            }
            const allRaw = await requestJson(API + '/leads' + withQuery('', { limit: RAN_LEADS_LIMIT }))
            if (cancelled) return
            if (requestScope && !responseScopeMatches(requestScope, allRaw)) {
              setView(null)
              setScopeMode('all')
              setRangeError('响应作用域不匹配，已丢弃并恢复显示全部历史。')
              setLoading(false)
              return
            }
            const allRows = allRaw && Array.isArray(allRaw.leads) ? allRaw.leads : null
            if (!allRows) {
              setView(null)
              setScopeMode('all')
              setRangeError('只看跑过的批次读取失败：线索列表响应无效；已恢复显示全部历史。')
              setLoading(false)
              return
            }
            if (allRows.length >= RAN_LEADS_LIMIT) {
              setView(null)
              setScopeMode('all')
              setRangeError(
                '当前引擎未提供「只看跑过的批次」精确范围（线索超过 ' +
                  RAN_LEADS_LIMIT +
                  ' 条上限，无法完整自算），已恢复显示全部历史。',
              )
              setLoading(false)
              return
            }
            if (!allLeadsInRanBatches(allRows, ranSet)) {
              setView(null)
              setScopeMode('all')
              setRangeError(
                '当前引擎未提供「只看跑过的批次」精确范围（无法确认全部线索都属于跑过的批次），已恢复显示全部历史。',
              )
              setLoading(false)
              return
            }
            // 未截断且全部 lead 的 batches 都命中 runs 批次（ran == 全量）：接受本次
            // scope=ran 响应为合法 ran 视图，不再二次过滤或把全量冒充 ran。
            setView({
              scopeKey: requestScope,
              mode: 'fallback',
              leads: allRows,
              library: null,
              rawCount: allRows.length,
              truncated: false,
              ranStatus:
                fetchedStatus && fetchedStatus.funnel && fetchedStatus.funnel.total_leads !== undefined
                  ? fetchedStatus
                  : { funnel: deriveRanFunnel(allRows) },
              derivedRan: true,
            })
            setVisibleLimit(LIBRARY_PAGE_SIZE)
            setRangeError('')
            setLoading(false)
            return
          }
        } else {
          setAllStatus(fetchedStatus)
        }
        const leadsRaw = await requestJson(
          API +
            '/leads' +
            withQuery(
              '',
              Object.assign(
                {
                  library: 1,
                  limit: LIBRARY_FETCH_LIMIT,
                  offset: 0,
                  include_pending: includePending ? 1 : 0,
                  include_rejected: includeRejected ? 1 : 0,
                  pack: packFilter === 'all' ? '' : packFilter,
                },
                scopeQuery,
              ),
            ),
        )
        if (cancelled) return
        if (requestScope && !responseScopeMatches(requestScope, leadsRaw)) {
          setView({
            scopeKey: requestScope,
            mode: 'empty',
            leads: [],
            library: null,
            rawCount: 0,
            truncated: false,
            ranStatus: null,
          })
          setVisibleLimit(LIBRARY_PAGE_SIZE)
          setLoading(false)
          return
        }
        const rows = leadsRaw && Array.isArray(leadsRaw.leads) ? leadsRaw.leads : []
        const library =
          leadsRaw && leadsRaw.library && typeof leadsRaw.library === 'object' ? leadsRaw.library : null
        setView({
          scopeKey: requestScope,
          mode: library ? 'library' : 'fallback',
          leads: rows,
          library,
          rawCount: rows.length,
          truncated: !library && rows.length >= LIBRARY_FETCH_LIMIT,
          ranStatus: needRan ? fetchedStatus : null,
          derivedRan: false,
        })
        setVisibleLimit(LIBRARY_PAGE_SIZE)
        if (needRan) setRangeError('')
        setLoading(false)
      } catch (failure) {
        if (cancelled) return
        if (needRan) {
          setView(null)
          setScopeMode('all')
          setRangeError('只看跑过的批次读取失败：' + errorText(failure) + '；已恢复显示全部历史。')
          setLoading(false)
          return
        }
        setView(null)
        setFilterError(errorText(failure))
        setLoading(false)
      }
    }
    run()
    return () => {
      cancelled = true
    }
  }, [scopeMode, includePending, includeRejected, packFilter, props.nonce, reloadTick, props.scopeKey])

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

  const effectiveStatus =
    view && view.ranStatus ? view.ranStatus : allStatus || baselineStatus
  const funnel = (effectiveStatus && effectiveStatus.funnel) || {}
  const allFunnel = ((allStatus || baselineStatus) && (allStatus || baselineStatus).funnel) || {}
  const keyword = search.trim().toLowerCase()
  const searchActive = keyword !== ''
  const rawLoaded = view && Array.isArray(view.leads) ? view.leads : []
  const loadedFiltered = rawLoaded
    .filter((lead) => {
      if (!lead || typeof lead !== 'object') return false
      const state = String(lead.state || 'pending_review')
      if (!includePending && state === 'pending_review') return false
      if (!includeRejected && (state === 'rejected_human' || state === 'rejected_auto')) return false
      if (packFilter !== 'all' && !leadMatchesPackFilter(lead, packFilter)) return false
      return true
    })
    .slice()
    .sort(compareLibraryLeads)
  const searchTextOf = (lead) => {
    const badge = leadLibraryBadge(lead)
    const stamp = leadLibraryStamp(lead)
    return [
      lead.lead_code,
      leadTitle(lead),
      leadFlowSummary(lead),
      lead.author_display,
      displayAuthorName(lead.author_display),
      packShortLabelForLead(lead, packs),
      platformDisplayLabel(lead.platform, lead.platform_label),
      String(lead.platform || ''),
      badge.label,
      rejectReasonLabel(lead),
      stamp.day === '—' ? '' : stamp.day,
    ]
      .filter((value) => value !== undefined && value !== null && String(value).trim() !== '')
      .join(' ')
      .toLowerCase()
  }
  const matchedRows = searchActive
    ? loadedFiltered.filter((lead) => searchTextOf(lead).includes(keyword))
    : loadedFiltered
  const visibleRows = matchedRows.slice(0, visibleLimit)

  const library = view && view.library ? view.library : null
  const counts = library && library.counts && typeof library.counts === 'object' ? library.counts : null
  const allFunnelTotal = numOrNull(allFunnel.total_leads)
  const libraryTotal = library
    ? numOrNull(library.library_total)
    : view && view.derivedRan
      ? view.rawCount
      : allFunnelTotal !== null
        ? allFunnelTotal
        : view && packFilter === 'all' && !view.truncated
          ? view.rawCount
          : null
  let fallbackFilteredTotal = null
  if (!library) {
    if (view && view.derivedRan) {
      fallbackFilteredTotal = loadedFiltered.length
    } else if (packFilter === 'all' && allFunnelTotal !== null) {
      let total = allFunnelTotal
      if (!includePending) total -= numOrNull(allFunnel.pending_review) || 0
      if (!includeRejected) {
        total -= (numOrNull(allFunnel.rejected_human) || 0) + (numOrNull(allFunnel.rejected_auto) || 0)
      }
      fallbackFilteredTotal = Math.max(0, total)
    } else if (view && !view.truncated) {
      fallbackFilteredTotal = loadedFiltered.length
    }
  }
  const displayTotal = searchActive
    ? matchedRows.length
    : library
      ? numOrNull(library.total)
      : fallbackFilteredTotal
  const showDisplayed = !searchActive && displayTotal !== null && displayTotal > LIBRARY_PAGE_SIZE
  const pendingFromFunnel = numOrNull(funnel.pending_review)
  const pendingCount = counts
    ? numOrNull(counts.pending_review)
    : pendingFromFunnel !== null
      ? pendingFromFunnel
      : view && !view.truncated
        ? rawLoaded.filter((lead) => String((lead && lead.state) || 'pending_review') === 'pending_review').length
        : null
  const dealFromFunnel = numOrNull(funnel.feedback && funnel.feedback.D)
  const dealCount = counts
    ? numOrNull(counts.deal !== undefined ? counts.deal : counts.feedback && counts.feedback.D)
    : dealFromFunnel !== null
      ? dealFromFunnel
      : view && !view.truncated
        ? rawLoaded.filter((lead) => leadFeedbackCodeOf(lead) === 'D').length
        : null

  let packCounts = null
  if (library && library.pack_counts && typeof library.pack_counts === 'object') {
    packCounts = library.pack_counts
  } else if (view && !view.truncated && (packFilter === 'all' || view.derivedRan)) {
    packCounts = { all: rawLoaded.length, design: 0, travel: 0, aivideo: 0, other: 0 }
    rawLoaded.forEach((lead) => {
      const name = leadPackName(lead)
      if (name === 'design' || name === 'travel' || name === 'aivideo') packCounts[name] += 1
      else packCounts.other += 1
    })
  }
  const chipCount = (key) => {
    if (packCounts) {
      const value = numOrNull(packCounts[key])
      if (value !== null) return String(value)
    }
    if (key === 'all') return libraryTotal !== null ? String(libraryTotal) : '—'
    if (key === packFilter) return displayTotal !== null ? String(displayTotal) : '—'
    return '—'
  }

  const canRevealMore = matchedRows.length > visibleRows.length
  const canFetchMore = Boolean(library && library.has_more && !searchActive && view && !view.truncated)
  const loadMoreRemaining = searchActive
    ? Math.max(0, matchedRows.length - visibleRows.length)
    : displayTotal !== null
      ? Math.max(0, displayTotal - visibleRows.length)
      : view && view.truncated
        ? null
        : Math.max(0, matchedRows.length - visibleRows.length)
  const showLoadMore = !loading && !filterError && (canRevealMore || canFetchMore)
  const loadMoreLabel =
    loadMoreRemaining === null
      ? '加载更多'
      : loadMoreRemaining > 0
        ? '加载更多（还有 ' + loadMoreRemaining + ' 条）'
        : '加载更多'

  const ranActive = scopeMode === 'ran' && Boolean(view && view.ranStatus)
  const ranFunnelTotal = numOrNull(funnel.total_leads)
  const historyTotal =
    allFunnelTotal !== null
      ? allFunnelTotal
      : view && view.derivedRan
        ? null
        : ranActive && ranFunnelTotal !== null
          ? ranFunnelTotal
          : libraryTotal
  const ranCount = ranActive
    ? ranFunnelTotal !== null
      ? ranFunnelTotal
      : libraryTotal !== null
        ? libraryTotal
        : rawLoaded.length
    : null
  let focusText
  if (ranActive) {
    focusText =
      '只看实际跑过的批次：' +
      (ranCount === null ? '—' : String(ranCount)) +
      ' 条（历史 ' +
      (historyTotal === null ? '—' : String(historyTotal)) +
      ' 条已隐藏）'
  } else if (scopeMode === 'ran') {
    focusText = '正在读取只看跑过的批次…'
  } else {
    focusText = '正在显示全部历史：' + (historyTotal === null ? '—' : String(historyTotal)) + ' 条'
  }

  const toggleScope = () => {
    if (busy || loading) return
    setRangeError('')
    setScopeMode(scopeMode === 'ran' ? 'all' : 'ran')
  }

  const loadMoreLeads = () => {
    if (busy || appendLoading || loading) return
    if (canRevealMore) {
      setVisibleLimit((value) => value + LIBRARY_PAGE_SIZE)
      return
    }
    if (!canFetchMore || !view || !library) return
    const requestScope = String(props.scopeKey || '')
    setAppendLoading(true)
    setAppendError('')
    requestJson(
      API +
        '/leads' +
        withQuery('', {
          library: 1,
          limit: LIBRARY_FETCH_LIMIT,
          offset: view.leads.length,
          include_pending: includePending ? 1 : 0,
          include_rejected: includeRejected ? 1 : 0,
          pack: packFilter === 'all' ? '' : packFilter,
          scope: scopeMode === 'ran' ? 'ran' : '',
        }),
    )
      .then((doc) => {
        if (requestScope && !responseScopeMatches(requestScope, doc)) {
          setAppendError('响应作用域不匹配，已丢弃追加数据。')
          return
        }
        if (!doc || !doc.library || !Array.isArray(doc.leads)) {
          setAppendError('当前引擎未返回分页数据，无法继续加载。')
          return
        }
        setView((previous) => {
          if (!previous || previous.scopeKey !== requestScope) return previous
          const seen = {}
          ;(previous.leads || []).forEach((lead) => {
            seen[String((lead && (lead.lead_code || lead.lead_id)) || '')] = true
          })
          const appended = doc.leads.filter((lead) => {
            const key = String((lead && (lead.lead_code || lead.lead_id)) || '')
            if (!key) return true
            if (seen[key]) return false
            seen[key] = true
            return true
          })
          return Object.assign({}, previous, {
            scopeKey: requestScope,
            leads: (previous.leads || []).concat(appended),
            library: doc.library,
            rawCount: (previous.leads || []).length + appended.length,
          })
        })
        setVisibleLimit((value) => value + LIBRARY_PAGE_SIZE)
      })
      .catch((failure) => {
        setAppendError('加载更多失败：' + errorText(failure))
      })
      .then(() => {
        setAppendLoading(false)
      })
  }

  const openRow = (lead, event) => {
    if (event && event.target && typeof event.target.closest === 'function') {
      if (event.target.closest('button, input, a, label')) return
    }
    if (busy || typeof props.onOpenLead !== 'function') return
    props.onOpenLead(lead)
  }

  const renderRow = (lead) => {
    const code = String((lead && lead.lead_code) || '')
    const title = leadTitle(lead)
    const summary = leadFlowSummary(lead)
    const badge = leadLibraryBadge(lead)
    const stamp = leadLibraryStamp(lead)
    const packName = packShortLabelForLead(lead, packs)
    const packTitle = packLabelForLead(lead, packs)
    const platformName = platformDisplayLabel(lead.platform, lead.platform_label)
    return h(
      'tr',
      {
        key: (lead && (lead.lead_id || lead.lead_code)) || code,
        'data-testid': 'lead-row-' + code,
        role: 'button',
        tabIndex: 0,
        className: 'clickable ds-lib-row',
        onClick: (event) => openRow(lead, event),
        onKeyDown: (event) => {
          if (!event || event.target !== event.currentTarget) return
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault()
            openRow(lead)
          }
        },
      },
      h(
        'td',
        { className: 'ds-lib-code' },
        code
          ? h('span', { className: 'ds-mono' }, code)
          : h(
              'span',
              { className: 'badge warn', 'data-testid': 'lead-nocode-' + String((lead && lead.lead_id) || '') },
              '无编号',
            ),
      ),
      h(
        'td',
        { className: 'ds-lib-pack' },
        h('span', { className: 'ds-lib-pack-chip', title: packTitle }, packName),
      ),
      h(
        'td',
        { className: 'ds-lib-platform' },
        h(
          'span',
          { className: 'ds-lib-platform-text', title: '来源平台：' + platformName, 'data-testid': 'lead-platform-' + code },
          platformName,
        ),
      ),
      h(
        'td',
        { className: 'ds-lib-title', title: title },
        h('span', { className: 'ds-lib-title-text', 'data-testid': 'lead-title-' + code }, title),
      ),
      h(
        'td',
        { className: 'ds-lib-summary', title: summary || '—' },
        h('span', { className: 'ds-lib-summary-text', 'data-testid': 'lead-summary-' + code }, summary || '—'),
      ),
      h(
        'td',
        { className: 'ds-lib-status' },
        h('span', { className: 'badge ' + badge.tone, 'data-testid': 'lead-state-' + code }, badge.label),
      ),
      h(
        'td',
        { className: 'ds-lib-date' },
        h(
          'span',
          {
            'data-testid': 'lead-date-' + code,
            title: stamp.full ? '入库 ' + stamp.full : '入库时间未知',
          },
          stamp.day,
        ),
      ),
    )
  }

  return h(
    'div',
    { className: 'ds-col' },
    h(
      'div',
      { className: 'ds-focusbar', 'data-testid': 'focusbar', role: 'status' },
      h('span', { 'data-testid': 'focusbar-text' }, focusText),
      h(
        'button',
        {
          type: 'button',
          className: 'btn mini',
          'data-testid': 'focusbar-toggle',
          disabled: loading || busy,
          onClick: toggleScope,
        },
        scopeMode === 'ran' ? '显示全部历史' : '只看跑过的批次',
      ),
    ),
    rangeError
      ? h('div', { className: 'ds-error', role: 'alert', 'data-testid': 'focusbar-error' }, rangeError)
      : null,
    h(ViewHead, {
      title: '线索库',
      meta: '归档与检索；这里看到的是引擎里真实入库的线索 · 导出仅包含已通过项',
      right: h(
        'div',
        { className: 'ds-lib-controls' },
        h('input', {
          type: 'search',
          className: 'ds-lib-search-top',
          value: search,
          'data-testid': 'leads-search-input',
          'aria-label': '搜索线索',
          placeholder: '搜标题 / 编号 / 摘要 / 作者…',
          onChange: (event) => setSearch(event.target.value),
        }),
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
      { className: 'ds-lib-filters' },
      h(
        'div',
        { className: 'filters', 'data-testid': 'leads-pack-filters', 'aria-label': '按包筛选' },
        h('span', { className: 'flabel' }, '包'),
        REVIEW_PACK_FILTERS.map((entry) =>
          h(
            'button',
            {
              key: entry.key,
              type: 'button',
              className: packFilter === entry.key ? 'on' : '',
              'data-testid': 'leads-pack-' + entry.key,
              'aria-pressed': packFilter === entry.key ? 'true' : 'false',
              onClick: () => setPackFilter(entry.key),
            },
            entry.label + ' ',
            h('span', { className: 'n' }, chipCount(entry.key)),
          ),
        ),
      ),
      h(
        'div',
        { className: 'ds-lib-checks', 'data-testid': 'leads-include-filters' },
        h('span', { className: 'flabel' }, '筛选'),
        h(
          'label',
          null,
          h('input', {
            type: 'checkbox',
            'data-testid': 'leads-include-pending',
            checked: includePending,
            onChange: (event) => setIncludePending(Boolean(event.target.checked)),
          }),
          '含待审核',
        ),
        h(
          'label',
          null,
          h('input', {
            type: 'checkbox',
            'data-testid': 'leads-include-rejected',
            checked: includeRejected,
            onChange: (event) => setIncludeRejected(Boolean(event.target.checked)),
          }),
          '含审核拒绝',
        ),
      ),
    ),
    h(
      'div',
      { className: 'ds-muted', 'data-testid': 'export-scope-label' },
      '导出范围：当前工作区全部已通过线索（固定导出全工作区已通过项，不受上方状态/任务/包筛选影响，也不受搜索关键词影响）。',
    ),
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
      { className: 'ds-card ds-lib-card' },
      filterError
        ? h(
            'div',
            { className: 'ds-error ds-leads-error', 'data-testid': 'leads-error', role: 'alert' },
            h('span', null, '筛选失败：' + filterError),
            h(
              'button',
              {
                type: 'button',
                className: 'btn mini',
                'data-testid': 'leads-retry',
                disabled: busy || loading,
                onClick: loadLeads,
              },
              '重试',
            ),
          )
        : !view && loading
          ? h('div', { className: 'ds-muted', 'data-testid': 'leads-loading' }, '载入线索中…')
          : [
              view && loading
                ? h(
                    'div',
                    {
                      key: 'refreshing',
                      className: 'ds-muted ds-lib-refreshing',
                      'data-testid': 'leads-refreshing',
                      role: 'status',
                    },
                    '正在刷新筛选结果…',
                  )
                : null,
              h(
                'div',
                { key: 'summary', className: 'libsum ds-lib-summary-row', 'data-testid': 'leads-summary' },
                h('span', null, '库内 ', h('b', null, libraryTotal === null ? '—' : String(libraryTotal)), ' 条'),
                h('span', null, '当前筛选 ', h('b', null, displayTotal === null ? '—' : String(displayTotal)), ' 条'),
                showDisplayed
                  ? h(
                      'span',
                      { 'data-testid': 'leads-displayed' },
                      '已显示 ',
                      h('b', null, String(visibleRows.length)),
                      ' / ',
                      h('b', null, String(displayTotal)),
                      ' 条',
                    )
                  : null,
                h('span', null, '待审核 ', h('b', null, pendingCount === null ? '—' : String(pendingCount)), ' 条'),
                h('span', null, '已成单 ', h('b', null, dealCount === null ? '—' : String(dealCount)), ' 条'),
              ),
              searchActive
                ? h(
                    'div',
                    { key: 'search-scope', className: 'ds-lib-degrade', 'data-testid': 'leads-search-scope' },
                    '搜索范围：仅当前已载入的 ' + rawLoaded.length + ' 条线索；未载入部分不在本次搜索结果内。',
                  )
                : null,
              visibleRows.length
                ? h(
                    'div',
                    { key: 'table-wrap', className: 'ds-table-wrap' },
                    h(
                      'table',
                      { className: 'ds-table ds-leads-table' },
                      h(
                        'thead',
                        null,
                        h(
                          'tr',
                          null,
                          ['编号', '包', '平台', '标题', '摘要', '状态', '入库时间'].map((label, index) =>
                            h('th', { key: label, className: 'ds-lib-col-' + index }, label),
                          ),
                        ),
                      ),
                      h('tbody', null, visibleRows.map((lead) => renderRow(lead))),
                    ),
                  )
                : h(
                    'div',
                    { key: 'empty', className: 'ds-lib-empty', 'data-testid': 'leads-empty' },
                    h('b', null, '暂无线索'),
                    h(
                      'div',
                      null,
                      searchActive
                        ? '没有匹配搜索词的线索。'
                        : '当前筛选条件下没有线索；可切换包筛选或勾选「含待审核」「含审核拒绝」。',
                    ),
                  ),
              appendError
                ? h(
                    'div',
                    { key: 'append-error', className: 'ds-error', 'data-testid': 'leads-load-more-error', role: 'alert' },
                    appendError,
                  )
                : null,
              showLoadMore
                ? h(
                    'div',
                    { key: 'more', className: 'ds-lib-more' },
                    h(
                      'button',
                      {
                        type: 'button',
                        className: 'ds-lib-more-btn',
                        'data-testid': 'leads-load-more',
                        disabled: appendLoading || busy,
                        onClick: loadMoreLeads,
                      },
                      appendLoading ? '正在加载…' : loadMoreLabel,
                    ),
                  )
                : null,
              view && view.mode === 'fallback' && view.truncated
                ? h(
                    'div',
                    { key: 'degrade', className: 'ds-lib-degrade', 'data-testid': 'leads-degrade-note' },
                    '当前引擎不支持分页：单次最多载入 ' +
                      LIBRARY_FETCH_LIMIT +
                      ' 条；未载入部分需先按包筛选或搜索缩小范围。',
                  )
                : null,
              view && view.mode === 'fallback' && !packCounts && packFilter !== 'all'
                ? h(
                    'div',
                    { key: 'pack-degrade', className: 'ds-lib-degrade', 'data-testid': 'leads-pack-degrade-note' },
                    '当前引擎不支持精确分包计数：未选中的包计数显示「—」。',
                  )
                : null,
            ],
    ),
  )
}

function dashValue(value) {
  return value === undefined || value === null ? '—' : String(value)
}

// 【live 引擎兼容】预览引擎可能仍是旧后端：/status 与 /funnel 不带 dashboard 聚合。
// 这里用同一个真实 funnel + /runs + /leads（只读）在前端派生同一套看板字段，
// 口径与 core/deepsale/stats.py dashboard_extras 保持一致；腾讯表编号字段保持空值不伪造。
function deriveDashboardExtras(funnel, runs, leads) {
  const base = funnel && typeof funnel === 'object' ? funnel : {}
  const feedback = base.feedback && typeof base.feedback === 'object' ? base.feedback : {}
  const num = (value) => {
    const n = Number(value || 0)
    return isFinite(n) && n > 0 ? n : 0
  }
  const contacted = num(feedback.A)
  const notContacted = num(feedback.B)
  const notInterested = num(feedback.C)
  const deal = num(feedback.D)
  const feedbackTotal = contacted + notContacted + notInterested + deal
  const rejectedAuto = num(base.rejected_auto)
  const rejectedHuman = num(base.rejected_human)
  const approved = num(base.approved)
  const delivered = num(base.delivered_cards)
  const total = num(base.total_leads)
  const enteredManual = Math.max(0, total - rejectedAuto)
  const archived = rejectedHuman + rejectedAuto + notContacted + notInterested + deal
  const overview = {
    total_leads: total,
    rejected_auto: rejectedAuto,
    entered_manual: enteredManual,
    approved: approved,
    delivered_cards: delivered,
    feedback_total: feedbackTotal,
    archived: archived,
    pending_review: num(base.pending_review),
    needs_rejudge: num(base.needs_rejudge),
    unresolved: num(base.unresolved),
    rejected_human: rejectedHuman,
    pending_push: num(base.pending_push),
  }
  const conversion = {
    manual_pass: { num: approved, den: enteredManual },
    push: { num: delivered, den: approved },
    feedback: { num: feedbackTotal, den: delivered },
    deal: { num: deal, den: delivered },
  }
  const details = {
    pending_review: overview.pending_review,
    needs_rejudge: overview.needs_rejudge,
    unresolved: overview.unresolved,
    pending_push: overview.pending_push,
    delivered_cards: delivered,
    pending_feedback: num(feedback.pending_feedback),
    feedback_total: feedbackTotal,
    feedback_breakdown: { A: contacted, B: notContacted, C: notInterested, D: deal },
    rejected_human: rejectedHuman,
    rejected_auto: rejectedAuto,
    approved: approved,
    numbered: null,
    unnumbered: null,
    numbering_available: false,
  }
  const sortedRuns = (Array.isArray(runs) ? runs : [])
    .filter((run) => run && typeof run === 'object')
    .slice()
    .sort((a, b) => {
      const sa = String(a.started_at || a.created_at || '')
      const sb = String(b.started_at || b.created_at || '')
      return sa < sb ? -1 : sa > sb ? 1 : 0
    })
  const runMetrics = (run) => {
    const counts = (run && run.counts) || {}
    const observations = num(counts.observations_total)
    const discoveredRaw = num(counts.discovered_total)
    const leadsTotal = num(counts.leads_total)
    return {
      discovered: discoveredRaw > 0 ? discoveredRaw : observations,
      cards: observations,
      qualified: num(counts.pending_review),
      ingested: leadsTotal > 0 ? leadsTotal : num(counts.observations_ingested),
    }
  }
  const rate = (numerator, denominator) => (denominator > 0 ? Math.round((numerator / denominator) * 10000) / 10000 : null)
  const byDate = {}
  sortedRuns.forEach((run) => {
    const stamp = String(run.started_at || run.created_at || '')
    const date = stamp.length >= 10 ? stamp.slice(0, 10) : '未记录日期'
    if (!byDate[date]) byDate[date] = { date: date, runs: 0, discovered: 0, cards: 0, qualified: 0, ingested: 0 }
    const metrics = runMetrics(run)
    byDate[date].runs += 1
    ;['discovered', 'cards', 'qualified', 'ingested'].forEach((key) => {
      byDate[date][key] += metrics[key]
    })
  })
  const dailyRows = Object.keys(byDate)
    .sort((a, b) => (a === '未记录日期' ? 1 : b === '未记录日期' ? -1 : a.localeCompare(b)))
    .map((date) => {
      const row = byDate[date]
      return Object.assign({}, row, {
        pass_rate: rate(row.qualified, row.cards),
        ingest_rate: rate(row.ingested, row.cards),
      })
    })
  const dailyTotals = { runs: 0, discovered: 0, cards: 0, qualified: 0, ingested: 0 }
  dailyRows.forEach((row) => {
    ;['runs', 'discovered', 'cards', 'qualified', 'ingested'].forEach((key) => {
      dailyTotals[key] += row[key]
    })
  })
  dailyTotals.pass_rate = rate(dailyTotals.qualified, dailyTotals.cards)
  dailyTotals.ingest_rate = rate(dailyTotals.ingested, dailyTotals.cards)
  const tasks = {}
  const taskOrder = []
  sortedRuns.forEach((run) => {
    const key = String(run.task_id || '')
    if (!tasks[key]) {
      const conditions = run.conditions && typeof run.conditions === 'object' ? run.conditions : {}
      const plan = run.plan && typeof run.plan === 'object' ? run.plan : {}
      const goal = conditions.goal ? String(conditions.goal) : plan.goal ? String(plan.goal) : ''
      tasks[key] = {
        task_id: key,
        goal: goal,
        pack: run.pack || {},
        batches: [],
        _latest: String(run.created_at || ''),
      }
      taskOrder.push(key)
    }
    const entry = tasks[key]
    entry._latest = String(run.created_at || entry._latest)
    const metrics = runMetrics(run)
    entry.batches.push({
      index: entry.batches.length + 1,
      label: '第 ' + (entry.batches.length + 1) + ' 批',
      start: run.started_at || run.created_at || '',
      discovered: metrics.discovered,
      cards: metrics.cards,
      qualified: metrics.qualified,
      ingested: metrics.ingested,
    })
  })
  const batchCompare = taskOrder
    .map((key) => tasks[key])
    .sort((a, b) => (a._latest < b._latest ? 1 : a._latest > b._latest ? -1 : 0))
    .map((entry) => {
      const first = entry.batches[0] || null
      const batches = entry.batches.map((batch) =>
        Object.assign({}, batch, {
          delta: {
            discovered: first ? batch.discovered - first.discovered : 0,
            cards: first ? batch.cards - first.cards : 0,
            qualified: first ? batch.qualified - first.qualified : 0,
            ingested: first ? batch.ingested - first.ingested : 0,
          },
        }),
      )
      return { task_id: entry.task_id, goal: entry.goal, pack: entry.pack, batches: batches }
    })
  const hist = {}
  sortedRuns.forEach((run) => {
    const histogram = run.plan && run.plan.reject_histogram
    if (!histogram || typeof histogram !== 'object') return
    Object.keys(histogram).forEach((code) => {
      const label = rejectCodeLabel(code)
      const count = num(histogram[code])
      if (!label || !count) return
      hist[label] = (hist[label] || 0) + count
    })
  })
  const topReject = Object.keys(hist)
    .map((label) => ({ label: label, count: hist[label] }))
    .sort((a, b) => b.count - a.count || a.label.localeCompare(b.label))
    .slice(0, 12)
  const packCounts = { design: 0, travel: 0, aivideo: 0, none: 0 }
  ;(Array.isArray(leads) ? leads : []).forEach((lead) => {
    if (!lead || typeof lead !== 'object') return
    const name = leadPackName(lead)
    if (name === 'design' || name === 'travel' || name === 'aivideo') packCounts[name] += 1
    else packCounts.none += 1
  })
  return {
    overview: overview,
    conversion: conversion,
    details: details,
    pack_distribution: [
      { pack: 'design', count: packCounts.design },
      { pack: 'travel', count: packCounts.travel },
      { pack: 'aivideo', count: packCounts.aivideo },
      { pack: null, count: packCounts.none },
    ],
    daily_runs: { rows: dailyRows, totals: dailyTotals },
    batch_compare: batchCompare,
    keyword_effects: [],
    top_reject_reasons: topReject,
    derived_on_device: true,
  }
}

function dashboardExtrasSections(dash, data, leadsTruncated) {
  if (!dash || typeof dash !== 'object' || !dash.overview) return null
  const overview = dash.overview || {}
  const conversion = dash.conversion || {}
  const details = dash.details || {}
  const packs = (data && data.packs) || []
  const packDistribution = Array.isArray(dash.pack_distribution) ? dash.pack_distribution : []
  const daily = dash.daily_runs || {}
  const dailyRows = Array.isArray(daily.rows) ? daily.rows : []
  const dailyTotals = daily.totals || null
  const topReject = Array.isArray(dash.top_reject_reasons) ? dash.top_reject_reasons : []
  const keywordEffects = Array.isArray(dash.keyword_effects) ? dash.keyword_effects : []
  const batchCompare = Array.isArray(dash.batch_compare) ? dash.batch_compare : []
  const feedbackBreakdown = details.feedback_breakdown || {}
  // 当前 DSH 实时界面「总览（从入库到归档）」7 个指标；数值仍全部来自我方 /funnel。
  const overviewCards = [
    ['入库', overview.total_leads],
    ['机审拦下', overview.rejected_auto],
    ['进人工', overview.entered_manual],
    ['人工通过', overview.approved],
    ['已推送', overview.delivered_cards],
    ['已回执', overview.feedback_total],
    ['已归档', overview.archived],
  ]
  const overviewTotal = Number(overview.total_leads || 0)
  const overviewAuto = Number(overview.rejected_auto || 0)
  const overviewApproved = Number(overview.approved || 0)
  const overviewManualRejected = Number(overview.rejected_human || 0)
  const overviewRejected = overviewAuto + overviewManualRejected
  const overviewEntered =
    overview.entered_manual === undefined || overview.entered_manual === null
      ? Math.max(0, overviewTotal - overviewAuto)
      : Number(overview.entered_manual || 0)
  const overviewPending = Math.max(0, overviewTotal - overviewApproved - overviewRejected)
  const conversionRows = [
    ['人工通过率', conversion.manual_pass, '已通过 / 进人工'],
    ['推送率', conversion.push, '已推送 / 已通过'],
    ['回执率', conversion.feedback, '已回执 / 已推送'],
    ['成单率', conversion.deal, '回执 D / 已推送（A 不计成交）'],
  ].map((row) => {
    const item = row[1] && typeof row[1] === 'object' ? row[1] : {}
    const num = Number(item.num || 0)
    const den = Number(item.den || 0)
    return {
      label: row[0],
      formula: row[2],
      num,
      den,
      pct: den > 0 ? Math.round((num / den) * 100) + '%' : '—',
    }
  })
// 实时界面「明细（用来核对上面的数）」7 个数 + 回执构成；有编号/缺编号依赖腾讯表同步，
// 尚未接入时后端返回 null（或缺失），界面显示 — 并如实说明。
  const detailRows = [
    ['待审核', details.pending_review],
    ['待推送', details.pending_push],
    ['推送过（含历史）', details.delivered_cards],
    ['等回执（已推未反馈）', details.pending_feedback],
    ['全部有回执', details.feedback_total],
    ['有编号', details.numbered],
    ['缺编号（推不出去）', details.unnumbered],
  ]
  const packBuckets = { design: 0, travel: 0, aivideo: 0, none: 0 }
  packDistribution.forEach((entry) => {
    const key = entry && entry.pack && (entry.pack === 'design' || entry.pack === 'travel' || entry.pack === 'aivideo') ? entry.pack : 'none'
    packBuckets[key] += Number((entry && entry.count) || 0)
  })
  const packRows = [
    ['design', DASH_PACK_LABELS.design],
    ['travel', DASH_PACK_LABELS.travel],
    ['aivideo', DASH_PACK_LABELS.aivideo],
    ['none', '未分类'],
  ].map((row) => ({ key: row[0], label: row[1], count: packBuckets[row[0]] }))
  const packTotal = packRows.reduce((sum, row) => sum + row.count, 0)
  const deltaCell = (value) => {
    const n = Number(value || 0)
    const cls = n > 0 ? 'ds-delta-pos' : n < 0 ? 'ds-delta-neg' : 'ds-delta-zero'
    return h('td', { className: cls }, n > 0 ? '+' + n : String(n))
  }
  return h(
    React.Fragment,
    null,
    h(
      'div',
      { className: 'ds-board-stack', 'data-testid': 'dashboard-extras' },
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-overview' },
        h('h3', null, '总览（从入库到归档）'),
        h(
          'div',
          { className: 'ds-board-grid' },
          overviewCards.map((entry) =>
            h(
              'div',
              { key: entry[0], className: 'ds-board-stat' },
              h('div', { className: 'v' }, dashValue(entry[1])),
              h('div', { className: 'l' }, entry[0]),
            ),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '机审拦下的 ' +
            overviewAuto +
            ' 条不会进人工；进人工的 ' +
            overviewEntered +
            ' 条里通过 ' +
            overviewApproved +
            '、拒绝 ' +
            overviewManualRejected +
            '（另有 ' +
            overviewAuto +
            ' 条自动拒绝也计入已拒绝，所以已拒绝总数是 ' +
            overviewRejected +
            '）。',
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '核对：入库 ' +
            overviewTotal +
            ' = 通过 ' +
            overviewApproved +
            ' + 拒绝 ' +
            overviewRejected +
            ' + 待审 ' +
            overviewPending +
            '。',
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '审核后不会写腾讯表，也没有「推送自动补齐编号」；腾讯表同步尚未接入，当前不伪造同步数据；机审拦下的线索不进待审。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-conversion' },
        h('h3', null, '转化（评价产品行不行看这四个）'),
        h(
          'div',
          { className: 'ds-conv-grid' },
          conversionRows.map((row) =>
            h(
              'div',
              { key: row.label, className: 'ds-conv-card' },
              h('div', { className: 'ds-conv-pct' }, row.pct),
              h(
                'div',
                {
                  className: 'ds-conv-label',
                  'data-testid': 'dash-conv-' + row.label,
                  title: row.formula + '；' + row.num + '/' + row.den,
                },
                row.label + '：' + row.pct + '（' + row.num + '/' + row.den + '）',
              ),
              h('div', { className: 'ds-conv-formula' }, row.formula),
            ),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '口径：人工通过率 = 人工通过 / 进人工；推送率 = 已推送 / 已通过；回执率 = 有回执 / 已推送；成单率 = 回执 D / 已推送（A 已联系不计成交，仅 D 计成交）。分母为 0 显示 —。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-details' },
        h('h3', null, '明细（用来核对上面的数）'),
        h(
          'div',
          { className: 'ds-board-kv' },
          detailRows.map((entry) =>
            h('span', { key: entry[0] }, entry[0] + '：' + dashValue(entry[1])),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-kv', style: { marginTop: '6px' } },
          h('span', { 'data-testid': 'dash-feedback-composition' }, '回执构成'),
          ['A', 'B', 'C', 'D'].map((code) =>
            h(
              'span',
              { key: code },
              '回执 ' +
                code +
                ' ' +
                ({ A: '已联系', B: '未联系', C: '不感兴趣', D: '已成单' }[code]) +
                '：' +
                dashValue(feedbackBreakdown[code]),
            ),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '执行反馈卡支持本地模拟通道与飞书/企微真实通道，回执按 A/B/C/D 记录（A 已联系不计成交，仅 D 计成交）；「有编号 / 缺编号」依赖腾讯表同步，当前显示 —，不伪造。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-packs' },
        h('h3', null, '包分布'),
        packRows.map((row) => {
          const width = packTotal > 0 ? Math.max(0, Math.min(100, Math.round((row.count / packTotal) * 100))) : 0
          return h(
            'div',
            { key: row.key, className: 'brow', 'data-testid': 'dash-pack-' + row.key },
            h('span', { className: 'bname' }, row.label),
            h('span', { className: 'bw' }, h('i', { style: { width: width + '%' } })),
            h('span', { className: 'bnum' }, String(row.count)),
          )
        }),
        leadsTruncated
          ? h('div', { className: 'ds-board-note' }, '包分布按最近 ' + RAN_LEADS_LIMIT + ' 条线索统计，可能不完整。')
          : null,
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-daily' },
        h('h3', null, '跑批时序（按天）'),
        dailyRows.length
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
                    ['日期', '批次', '抓到', '建卡', '合格', '入库', '合格率', '入库率'].map((label) =>
                      h('th', { key: label }, label),
                    ),
                  ),
                ),
                h(
                  'tbody',
                  null,
                  dailyRows.map((row) =>
                    h(
                      'tr',
                      { key: String(row.date || '') },
                      h('td', null, String(row.date || '未记录日期')),
                      h('td', null, String(row.runs === undefined ? '—' : row.runs)),
                      h('td', null, String(row.discovered === undefined ? '—' : row.discovered)),
                      h('td', null, String(row.cards === undefined ? '—' : row.cards)),
                      h('td', null, String(row.qualified === undefined ? '—' : row.qualified)),
                      h('td', null, String(row.ingested === undefined ? '—' : row.ingested)),
                      h('td', null, formatRatePercent(row.pass_rate)),
                      h('td', null, formatRatePercent(row.ingest_rate)),
                    ),
                  ),
                  dailyTotals
                    ? h(
                        'tr',
                        { className: 'ds-total-row' },
                        h('td', null, '合计'),
                        h('td', null, String(dailyTotals.runs === undefined ? '—' : dailyTotals.runs)),
                        h('td', null, String(dailyTotals.discovered === undefined ? '—' : dailyTotals.discovered)),
                        h('td', null, String(dailyTotals.cards === undefined ? '—' : dailyTotals.cards)),
                        h('td', null, String(dailyTotals.qualified === undefined ? '—' : dailyTotals.qualified)),
                        h('td', null, String(dailyTotals.ingested === undefined ? '—' : dailyTotals.ingested)),
                        h('td', null, formatRatePercent(dailyTotals.pass_rate)),
                        h('td', null, formatRatePercent(dailyTotals.ingest_rate)),
                      )
                    : null,
                ),
              ),
            )
          : h('div', { className: 'ds-muted' }, '暂无跑批记录。'),
        h(
          'div',
          { className: 'ds-board-note' },
          '口径：按运行开始日期聚合；抓到 = 列表抓到，建卡 = 过初筛，合格 = 机器判为真需求，入库 = 真正写进库；合格率 = 合格 / 建卡，入库率 = 入库 / 建卡，分母为 0 显示 —。支持本机只读跑批、人工审核与执行反馈卡推送。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-reject-top' },
        h('h3', null, '本段时间被拒原因 Top'),
        topReject.length
          ? h(
              'div',
              { className: 'ds-reject-chips' },
              topReject.map((entry, index) =>
                h(
                  'span',
                  { key: String((entry && entry.label) || '') + ':' + index, className: 'ds-chip ds-chip-warn' },
                  String((entry && entry.label) || '其他原因') +
                    ' ×' +
                    String(entry && entry.count !== undefined ? entry.count : 0),
                ),
              ),
            )
          : h('div', { className: 'ds-muted' }, '暂无被拒原因统计。'),
        h(
          'div',
          { className: 'ds-board-note' },
          '按本段时间范围全部被拒线索（自动拒绝 + 人工拒绝）汇总，均为可读中文原因，不展示内部代码。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-keywords' },
        h('h3', null, '关键词效果'),
        keywordEffects.length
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
                    ['关键词', '用了几批', '抓到', '合格', '成单'].map((label) => h('th', { key: label }, label)),
                  ),
                ),
                h(
                  'tbody',
                  null,
                  keywordEffects.map((entry, index) =>
                    h(
                      'tr',
                      { key: String((entry && entry.keyword) || '') + ':' + index },
                      h('td', null, String((entry && entry.keyword) || '—')),
                      h('td', null, String(entry && entry.runs !== undefined ? entry.runs : '—')),
                      h('td', null, String(entry && entry.discovered !== undefined ? entry.discovered : '—')),
                      h('td', null, String(entry && entry.kept !== undefined ? entry.kept : '—')),
                      h('td', null, '—'),
                    ),
                  ),
                ),
              ),
            )
          : h('div', { className: 'ds-muted' }, '暂无关键词效果数据（仅真实只读跑批会记录逐词效果）。'),
        h(
          'div',
          { className: 'ds-board-note' },
          '关键词效果来自本机只读跑批的逐词记录；成单统计来自本机 A/B/C/D 回执（仅 D 计成交），不伪造。',
        ),
      ),
      h(
        'div',
        { className: 'boardcard', 'data-testid': 'dash-batch-compare' },
        h('h3', null, '逐批对比（相对第 1 批）'),
        batchCompare.length
          ? batchCompare.map((task, index) => {
              const batches = Array.isArray(task.batches) ? task.batches : []
              return h(
                'details',
                {
                  key: String(task.task_id || index),
                  className: 'ds-more ds-batch-compare-task',
                  open: index === 0 ? true : undefined,
                },
                h('summary', null, String(task.goal || '未填写目标描述') + '（' + batches.length + ' 批）'),
                h(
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
                        ['批次', '搜到', '建卡', '合格', '入库', 'Δ搜到', 'Δ建卡', 'Δ合格', 'Δ入库'].map((label) =>
                          h('th', { key: label }, label),
                        ),
                      ),
                    ),
                    h(
                      'tbody',
                      null,
                      batches.map((batch) => {
                        const delta = batch.delta || {}
                        return h(
                          'tr',
                          { key: String(batch.index || batch.label || '') },
                          h('td', null, String(batch.label || '第 ' + String(batch.index || '') + ' 批')),
                          h('td', null, String(batch.discovered === undefined ? '—' : batch.discovered)),
                          h('td', null, String(batch.cards === undefined ? '—' : batch.cards)),
                          h('td', null, String(batch.qualified === undefined ? '—' : batch.qualified)),
                          h('td', null, String(batch.ingested === undefined ? '—' : batch.ingested)),
                          deltaCell(delta.discovered),
                          deltaCell(delta.cards),
                          deltaCell(delta.qualified),
                          deltaCell(delta.ingested),
                        )
                      }),
                    ),
                  ),
                ),
              )
            })
          : h('div', { className: 'ds-muted' }, '暂无逐批对比数据。'),
        h(
          'div',
          { className: 'ds-board-note' },
          'Δ 相对该任务第 1 批：正数表示上升（绿色），负数表示下降（红色），0 表示持平。',
        ),
      ),
    ),
  )
}

function DashboardView(props) {
  const data = props.data || {}
  const status = data.status || {}
  const funnel = (status.status && status.status.funnel) || status.funnel || {}
  const dashboardExtras = (status.status && status.status.dashboard) || status.dashboard || null
  const feedback = funnel.feedback || {}
  const runs = data.runs || []
  const scopeKey = String(props.scopeKey || '')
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
  // 【live 引擎兼容】旧后端 /status 与 /funnel 不带 dashboard：用同一真实 funnel + /runs
  // 同步派生总览/转化/明细/跑批时序/逐批对比/被拒原因，再只读补齐 /leads 的包分布。
  const hasServerDashboard = Boolean(dashboardExtras && typeof dashboardExtras === 'object' && dashboardExtras.overview)
  const [fallbackLeads, setFallbackLeads] = React.useState(null)
  const [fallbackTruncated, setFallbackTruncated] = React.useState(false)
  const needsLeadFetch = !hasServerDashboard && Boolean(status && (status.status || status.funnel))
  React.useEffect(() => {
    if (!needsLeadFetch) return undefined
    let cancelled = false
    requestJson(API + '/leads' + withQuery('', { limit: RAN_LEADS_LIMIT }))
      .then((doc) => {
        if (cancelled) return
        if (scopeKey && !responseScopeMatches(scopeKey, doc)) return
        const rows = doc && Array.isArray(doc.leads) ? doc.leads : []
        setFallbackLeads(rows)
        setFallbackTruncated(rows.length >= RAN_LEADS_LIMIT)
      })
      .catch(() => {
        if (!cancelled) setFallbackLeads([])
      })
    return () => {
      cancelled = true
    }
  }, [needsLeadFetch, scopeKey, data])
  const effectiveDashboard = hasServerDashboard ? dashboardExtras : deriveDashboardExtras(funnel, runs, fallbackLeads || [])
  return h(
    'div',
    { className: 'ds-col' },
    h(ViewHead, {
      title: '数据看板',
    meta: '所有数字同源：GET /api/v1/funnel（本机只读汇总；本地模拟与飞书/企微真实通道均按人工确认结果记录）',
    }),
    dashboardExtrasSections(effectiveDashboard, data, fallbackTruncated),
    h(
      'details',
      { className: 'ds-more ds-dash-supplement', 'data-testid': 'dash-supplement' },
      h('summary', null, '本机补充：线索流转分布 / 本地模拟交付回执 / 近期运行记录'),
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
  const [clearArmed, setClearArmed] = React.useState(false)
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
    setClearArmed(false)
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
    if (!clearArmed) {
      setClearArmed(true)
      return
    }
    setClearArmed(false)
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
    const label = field ? field.label : PREF_FIELD_LABELS[key] || key
    const hasInlinePlaceholder = Boolean(control && control.props && control.props.placeholder)
    const labelledControl =
      control && control.props
        ? Object.assign({}, control, {
            props: Object.assign({}, control.props, {
              'aria-label': control.props['aria-label'] || label,
            }),
          })
        : control
    return h(
      'div',
      { className: 'ds-field' },
      h('span', { className: 'ds-subtitle' }, label),
      labelledControl,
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
              className: 'ds-long-select',
              'aria-label': '当前行业包',
              title: selectedPack ? selectedPack.display_name + '（' + selectedPack.name + '@' + selectedPack.version + '）' : '',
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
            ? '已绑定 ' + (selectedPack.display_name || selectedPack.name) + '（表单与当前包版本一致，可保存）'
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
            h('textarea', {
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
        )
      : null,
    h(
      'div',
      { className: 'ds-pref-actions' },
            h(
              'button',
              {
                type: 'button',
                className: 'btn primary',
                'data-primary': 'true',
                'data-testid': 'preferences-save',
                disabled: busy || !bound,
                title: !bound ? '等待当前行业包偏好读取并校验完成' : busy ? '正在处理中' : '显式确认写入当前行业包私有偏好',
                onClick: save,
              },
              '保存偏好（显式确认写入）',
            ),
            h(
              'button',
              {
                type: 'button',
                className: 'btn danger',
                'data-testid': 'preferences-clear',
                disabled: busy || !bound,
                title: !bound
                  ? '等待当前行业包偏好读取并校验完成'
                  : clearArmed
                    ? '再次点击确认清空；将恢复公共默认'
                    : '清空当前行业包全部私有偏好并恢复公共默认',
                onClick: clear,
              },
              clearArmed ? '再次点击确认清空（恢复公共默认）' : '清空偏好（恢复公共默认）',
            ),
          ),
          h(
            'div',
            { className: 'ds-pref-clear-warning', 'data-testid': 'preferences-clear-warning' },
            clearArmed
              ? '确认清空：将删除本工作区当前行业包的私有偏好覆盖并恢复公共默认；已确认建议仍保留在覆盖文件中。'
              : '清空偏好会移除本工作区当前行业包的全部私有覆盖（恢复公共默认）；操作前需再次点击确认。',
          ),
    doc && bound
      ? h(
          React.Fragment,
          null,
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
            h(
              'span',
              { className: 'ds-pref-selected-count', 'data-testid': 'suggestions-selected-count' },
              '已选 ' + Object.keys(selected).filter((key) => selected[key]).length + ' 条',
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
          className: 'ds-long-select',
          title: selected ? selected.display_name + '（' + selected.name + '@' + selected.version + '）' : '',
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
          className: 'btn primary',
          'data-primary': 'true',
          'data-testid': 'query-plan-preview',
          'aria-label': '预览调词计划',
          disabled: busyLocal || props.busy || props.switchingClient || !selected,
          onClick: previewQueryPlan,
        },
        '预览调词计划',
      ),
    ),
    h(
      'div',
      { className: 'ds-muted', 'data-testid': 'query-plan-split-hint' },
      '提示：直接用自然语言描述目标客户与诉求；真实跑批前会自动结合当前行业包与目标城市消化生成买家检索词（可用「词」锁定精确词）。',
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
          (() => {
            const weighting =
              visiblePlan.feedback_weighting && typeof visiblePlan.feedback_weighting === 'object'
                ? visiblePlan.feedback_weighting
                : {}
            const preferred = Array.isArray(weighting.preferred_services)
              ? weighting.preferred_services.filter((item) => typeof item === 'string' && item.trim())
              : []
            const suppressed = Array.isArray(weighting.suppressed_services)
              ? weighting.suppressed_services.filter((item) => typeof item === 'string' && item.trim())
              : []
            const boosted = Array.isArray(weighting.boosted_queries)
              ? weighting.boosted_queries.filter((item) => typeof item === 'string' && item.trim())
              : []
            const demoted = Array.isArray(weighting.demoted_queries)
              ? weighting.demoted_queries.filter((item) => typeof item === 'string' && item.trim())
              : []
            return h(
              'div',
              { className: 'ds-card ds-feedback-weighting', 'data-testid': 'query-plan-feedback-weighting' },
              h('div', { className: 'ds-subtitle' }, '反馈调词加权（来自本工作区执行反馈）'),
              h(
                'div',
                { className: 'ds-muted', 'data-testid': 'query-plan-preferred' },
                '正向提权服务（来自 D 已成单反馈）：' +
                  (preferred.length ? preferred.join('、') : '暂无') +
                  '；提权命中的查询：' +
                  (boosted.length ? boosted.join(' ｜ ') : '暂无'),
              ),
              h(
                'div',
                { className: 'ds-muted', 'data-testid': 'query-plan-suppressed' },
                '负向降权服务（来自持续 C 不感兴趣反馈）：' +
                  (suppressed.length ? suppressed.join('、') : '暂无') +
                  '；降权命中的查询：' +
                  (demoted.length ? demoted.join(' ｜ ') : '暂无'),
              ),
              h(
                'div',
                { className: 'ds-muted', 'data-testid': 'query-plan-weighting-note' },
                '说明：仅影响本工作区搜索词排序，绝不改写行业包源文件。',
              ),
            )
          })(),
        )
      : null,
  )
}

function PushChannelsSettings(props) {
  const scopeKey = String(props.scopeKey || '')
  const scopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  scopeRef.current = scopeKey
  const lastScopeRef = React.useRef ? React.useRef(scopeKey) : { current: scopeKey }
  const inFlightRef = React.useRef ? React.useRef(false) : { current: false }
  const [sinksDoc, setSinksDoc] = React.useState(null)
  const [loading, setLoading] = React.useState(false)
  const [loadError, setLoadError] = React.useState('')
  const [localBusy, setLocalBusy] = React.useState(false)
  const [message, setMessage] = React.useState('')
  const [messageTone, setMessageTone] = React.useState('info')
  const [loadTick, setLoadTick] = React.useState(0)
  const [feishuAppId, setFeishuAppId] = React.useState('')
  const [feishuAppSecret, setFeishuAppSecret] = React.useState('')
  const [feishuChats, setFeishuChats] = React.useState([])
  const [feishuChatsNote, setFeishuChatsNote] = React.useState('')
  const [selectedChatId, setSelectedChatId] = React.useState('')
  const [allowedOperators, setAllowedOperators] = React.useState('')
  const [wsStatus, setWsStatus] = React.useState(null)
  const [feishuTestResult, setFeishuTestResult] = React.useState(null)
  const [wecomMode, setWecomMode] = React.useState('webhook')
  const [wecomWebhook, setWecomWebhook] = React.useState('')
  const [wecomCorpId, setWecomCorpId] = React.useState('')
  const [wecomAgentId, setWecomAgentId] = React.useState('')
  const [wecomSecret, setWecomSecret] = React.useState('')
  const [wecomTouser, setWecomTouser] = React.useState('@all')
  const [wecomTestResult, setWecomTestResult] = React.useState(null)
  const busy = Boolean(props.busy) || Boolean(props.switchingClient) || localBusy
  const applyDoc = (doc) => {
    if (!doc || typeof doc !== 'object') return
    setSinksDoc(doc)
    const config = doc.config && typeof doc.config === 'object' ? doc.config : {}
    const feishu = doc.feishu && typeof doc.feishu === 'object' ? doc.feishu : config.feishu || {}
    const wecom = doc.wecom && typeof doc.wecom === 'object' ? doc.wecom : config.wecom || {}
    setAllowedOperators(
      Array.isArray(feishu.allowed_operators) ? feishu.allowed_operators.join('\n') : '',
    )
    setSelectedChatId(String(feishu.chat_id || ''))
    setWecomMode(String(wecom.mode || 'webhook') === 'app' ? 'app' : 'webhook')
    setWecomCorpId(String(wecom.corp_id || ''))
    setWecomAgentId(String(wecom.agent_id || ''))
    setWecomTouser(String(wecom.touser || '@all'))
  }
  React.useEffect(() => {
    if (lastScopeRef.current === scopeKey) return
    lastScopeRef.current = scopeKey
    inFlightRef.current = false
    setSinksDoc(null)
    setLoadError('')
    setMessage('')
    setMessageTone('info')
    setLocalBusy(false)
    setFeishuAppId('')
    setFeishuAppSecret('')
    setFeishuChats([])
    setFeishuChatsNote('')
    setSelectedChatId('')
    setAllowedOperators('')
    setWsStatus(null)
    setFeishuTestResult(null)
    setWecomMode('webhook')
    setWecomWebhook('')
    setWecomCorpId('')
    setWecomAgentId('')
    setWecomSecret('')
    setWecomTouser('@all')
    setWecomTestResult(null)
  }, [scopeKey])
  React.useEffect(() => {
    if (props.switchingClient) return undefined
    let cancelled = false
    const requestScope = scopeKey
    setLoading(true)
    setLoadError('')
    Promise.resolve()
      .then(() => requestJson(API + '/settings/sinks'))
      .then((doc) => {
        if (cancelled || scopeRef.current !== requestScope) return
        if (requestScope && !responseScopeMatches(requestScope, doc)) return
        applyDoc(doc)
      })
      .catch((failure) => {
        if (cancelled || scopeRef.current !== requestScope) return
        setLoadError('推送通道配置读取失败：' + errorText(failure))
      })
      .then(() => {
        if (cancelled || scopeRef.current !== requestScope) return
        setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [scopeKey, loadTick, props.switchingClient])
  const runAction = (operation, onDoc, onError) => {
    if (props.busy || props.switchingClient || inFlightRef.current) return
    const requestScope = scopeKey
    inFlightRef.current = true
    setLocalBusy(true)
    setMessage('')
    setMessageTone('info')
    Promise.resolve()
      .then(operation)
      .then((doc) => {
        if (scopeRef.current !== requestScope) return null
        if (requestScope && doc && !responseScopeMatches(requestScope, doc)) return null
        if (onDoc) onDoc(doc)
        return doc
      })
      .catch((failure) => {
        if (scopeRef.current !== requestScope) return
        if (onError) onError(failure)
        setMessageTone('error')
        setMessage('操作失败：' + sinkFailureLabel(failure))
      })
      .then(() => {
        if (scopeRef.current !== requestScope) return
        inFlightRef.current = false
        setLocalBusy(false)
      })
  }
  const credentialsOf = () => {
    const credentials = sinksDoc && sinksDoc.credentials && typeof sinksDoc.credentials === 'object' ? sinksDoc.credentials : {}
    return {
      feishu: credentials.feishu && typeof credentials.feishu === 'object' ? credentials.feishu : {},
      wecom: credentials.wecom && typeof credentials.wecom === 'object' ? credentials.wecom : {},
    }
  }
  const feishuConfigOf = () => {
    const doc = sinksDoc && typeof sinksDoc === 'object' ? sinksDoc : {}
    const config = doc.config && typeof doc.config === 'object' ? doc.config : {}
    return doc.feishu && typeof doc.feishu === 'object' ? doc.feishu : config.feishu || {}
  }
  const wecomConfigOf = () => {
    const doc = sinksDoc && typeof sinksDoc === 'object' ? sinksDoc : {}
    const config = doc.config && typeof doc.config === 'object' ? doc.config : {}
    return doc.wecom && typeof doc.wecom === 'object' ? doc.wecom : config.wecom || {}
  }
  const creds = credentialsOf()
  const feishuConfig = feishuConfigOf()
  const wecomConfig = wecomConfigOf()
  const wsInfo = (() => {
    if (!wsStatus) return { label: '未启动', tone: 'warn', running: false }
    const status = String(wsStatus.status || '').toLowerCase()
    if (wsStatus.running === true || status === 'running' || status === 'starting') {
      if (status === 'starting') return { label: '正在连接…', tone: 'warn', running: true }
      return { label: '已连接', tone: 'ok', running: true }
    }
    if (status === 'failed' || (wsStatus.error && !wsStatus.running)) return { label: '连接失败', tone: 'err', running: false }
    return { label: '未启动', tone: 'warn', running: false }
  })()
  const p2pStatusText = () => {
    const chatId = String(feishuConfig.chat_id || '').trim()
    const chatType = String(feishuConfig.chat_type || '').trim().toLowerCase()
    if (chatId && (chatType === 'p2p' || !chatType)) return '已绑定单聊，接收会话已就绪'
    if (chatId) return '当前绑定群聊：' + String(feishuConfig.chat_name || '已选择群聊')
    return '尚未绑定单聊：请先在飞书中给机器人发一句「你好」'
  }
  const saveFeishuCredentials = () => {
    if (busy || props.switchingClient) return
    const credentials = {}
    if (feishuAppId.trim()) credentials.DEEPSALE_FEISHU_APP_ID = feishuAppId.trim()
    if (feishuAppSecret.trim()) credentials['DEEPSALE_FEISHU_APP_SECRET'] = feishuAppSecret.trim()
    const hasInput = Object.keys(credentials).length > 0
    if (!hasInput && !creds.feishu.configured) {
      setMessageTone('error')
      setMessage('请先填写飞书 App ID 与 App Secret。')
      return
    }
    const body = {
      actor: 'human',
      confirm: true,
      feishu: { enabled: true, auto_bind_p2p: true },
    }
    if (hasInput) body.credentials = credentials
    runAction(
      () =>
        requestJson(API + '/settings/sinks', {
          method: 'POST',
          body,
        }),
      (doc) => {
        applyDoc(doc)
        setFeishuAppId('')
        setFeishuAppSecret('')
        setMessageTone('info')
        setMessage(
          hasInput
            ? '飞书应用凭据已保存（仅存本工作区 secrets.env，不回显明文）；请继续第 2 步启动长连接并绑定会话。'
            : '未填写新凭据，已保留既有 App ID / App Secret（不回显明文）并保存启用配置。',
        )
      },
    )
  }
  const wsAction = (action) => {
    if (busy || props.switchingClient) return
    runAction(
      () =>
        requestJson(API + '/sinks/feishu/ws', {
          method: 'POST',
          body: { actor: 'human', action },
        }),
      (doc) => {
        setWsStatus(doc)
        const running = Boolean(doc && doc.running)
        setMessageTone(running || action === 'stop' ? 'info' : doc && doc.status === 'failed' ? 'error' : 'info')
        if (running) setMessage('飞书长连接已启动（零域名、零公网回调），已连接。')
        else if (action === 'stop') setMessage('已停止本工作区飞书长连接。')
        else if (action === 'status') setMessage('已刷新长连接状态：' + (running ? '已连接' : '未启动'))
        else setMessage('已提交长连接启动请求，请稍后刷新状态。')
      },
      (failure) => {
        setWsStatus({ status: 'failed', running: false, error: failure && failure.code })
      },
    )
  }
  const refreshBind = () => {
    if (busy || props.switchingClient) return
    runAction(
      () => requestJson(API + '/settings/sinks'),
      (doc) => {
        applyDoc(doc)
        const feishu = doc.feishu && typeof doc.feishu === 'object' ? doc.feishu : {}
        const chatId = String(feishu.chat_id || '').trim()
        const chatType = String(feishu.chat_type || '').trim().toLowerCase()
        setMessageTone('info')
        setMessage(
          chatId && (chatType === 'p2p' || !chatType)
            ? '已刷新绑定状态：已绑定单聊，接收会话已就绪。'
            : chatId
              ? '已刷新绑定状态：当前绑定群聊。'
              : '已刷新绑定状态：尚未绑定单聊，请先给机器人发一句「你好」。',
        )
      },
    )
  }
  const switchToP2p = () => {
    if (busy || props.switchingClient) return
    runAction(
      () =>
        requestJson(API + '/settings/sinks', {
          method: 'POST',
          body: {
            actor: 'human',
            confirm: true,
            feishu: {
              enabled: true,
              chat_id: '',
              chat_type: '',
              chat_name: '',
              bound_open_id: '',
              auto_bind_p2p: true,
            },
          },
        }),
      (doc) => {
        applyDoc(doc)
        setSelectedChatId('')
        setMessageTone('info')
        setMessage('已切换为单聊自动绑定模式：请在飞书中给机器人发一句「你好」即可自动绑定单聊。')
      },
    )
  }
  const loadChats = () => {
    if (busy || props.switchingClient) return
    runAction(
      () => requestJson(API + '/sinks/feishu/chats'),
      (doc) => {
        const chats = Array.isArray(doc && doc.chats) ? doc.chats : []
        setFeishuChats(chats)
        if (chats.length) {
          const nextChatId = String(chats[0].chat_id || '')
          setSelectedChatId(nextChatId)
          setFeishuChatsNote('已拉取 ' + chats.length + ' 个群聊，请选择目标群聊并保存。')
          setMessageTone('info')
          setMessage('已拉取机器人所在群列表。')
        } else {
          setFeishuChatsNote('机器人暂未加入任何群聊；可先把机器人拉进群后重试。')
          setMessageTone('info')
          setMessage('机器人暂未加入任何群聊。')
        }
      },
      (failure) => {
        setFeishuChats([])
        setFeishuChatsNote('拉取群列表失败：' + sinkFailureLabel(failure))
      },
    )
  }
  const saveFeishuGroup = () => {
    if (busy || props.switchingClient) return
    const selectedChat = feishuChats.find((chat) => String(chat && chat.chat_id) === selectedChatId) || null
    if (!selectedChat) {
      setMessageTone('error')
      setMessage('请先拉取群列表并选择要绑定的群聊。')
      return
    }
    const operators = allowedOperators
      .split(/\r?\n/)
      .map((value) => value.trim())
      .filter(Boolean)
    runAction(
      () =>
        requestJson(API + '/settings/sinks', {
          method: 'POST',
          body: {
            actor: 'human',
            confirm: true,
            feishu: {
              enabled: true,
              chat_id: String(selectedChat.chat_id || ''),
              chat_type: 'group',
              chat_name: String(selectedChat.name || '群聊'),
              allowed_operators: operators,
              auto_bind_p2p: true,
            },
          },
        }),
      (doc) => {
        applyDoc(doc)
        setMessageTone('info')
        setMessage(
          operators.length
            ? '已在群聊模式下保存绑定与允许操作人白名单（仅白名单负责人可改状态）。'
            : '已在群聊模式下保存绑定（允许操作人留空，全群均可认领点击）。',
        )
      },
    )
  }
  const saveAllowedOperators = () => {
    if (busy || props.switchingClient) return
    const operators = allowedOperators
      .split(/\r?\n/)
      .map((value) => value.trim())
      .filter(Boolean)
    runAction(
      () =>
        requestJson(API + '/settings/sinks', {
          method: 'POST',
          body: {
            actor: 'human',
            confirm: true,
            feishu: { allowed_operators: operators },
          },
        }),
      (doc) => {
        applyDoc(doc)
        setMessageTone('info')
        setMessage(
          operators.length
            ? '已保存允许操作人白名单（共 ' + operators.length + ' 人；不改变当前单聊/群聊绑定）。'
            : '已清空允许操作人白名单（不限制操作人；不改变当前单聊/群聊绑定）。',
        )
      },
    )
  }
  const testFeishuCard = () => {
    if (busy || props.switchingClient) return
    setFeishuTestResult(null)
    runAction(
      () =>
        requestJson(API + '/sinks/test', {
          method: 'POST',
          body: { actor: 'human', target: 'feishu_im' },
        }),
      (doc) => {
        setFeishuTestResult(doc)
        setMessageTone('info')
        const text = '飞书测试卡片已发送成功（仅发纯连通测试卡片，不含任何业务线索）。'
        setMessage(text)
        if (typeof props.setNotice === 'function') props.setNotice({ kind: 'info', text })
      },
      (failure) => {
        setFeishuTestResult({
          ok: false,
          target: 'feishu_im',
          error: failure && failure.code,
          detail: failure && failure.detail,
        })
        if (typeof props.setNotice === 'function') {
          props.setNotice({
            kind: 'error',
            text: '飞书测试卡片发送失败：' + sinkFailureLabel(failure),
          })
        }
      },
    )
  }
  const saveWecomWebhook = () => {
    if (busy || props.switchingClient) return
    const value = wecomWebhook.trim()
    if (!value && !creds.wecom.webhook_configured) {
      setMessageTone('error')
      setMessage('请先填写企业微信群机器人 Webhook。')
      return
    }
    const credentials = {}
    if (value) credentials['DEEPSALE_WECOM_WEBHOOK'] = value
    runAction(
      () =>
        requestJson(API + '/settings/sinks', {
          method: 'POST',
          body: {
            actor: 'human',
            confirm: true,
            credentials,
            wecom: { enabled: true, mode: 'webhook' },
          },
        }),
      (doc) => {
        applyDoc(doc)
        setWecomWebhook('')
        setMessageTone('info')
        setMessage('企业微信群机器人 Webhook 已保存（不回显明文）；可点「发送测试消息」验证连通，回执在左侧「已推送」登记。')
      },
    )
  }
  const saveWecomApp = () => {
    if (busy || props.switchingClient) return
    if (!wecomCorpId.trim() || !wecomAgentId.trim()) {
      setMessageTone('error')
      setMessage('请完整填写 CorpID、AgentID 与 Secret 后再保存企业微信自建应用配置。')
      return
    }
    const secretInput = wecomSecret.trim()
    if (!secretInput && !creds.wecom.secret_configured) {
      setMessageTone('error')
      setMessage('请填写企业微信自建应用 Secret（已配置时可留空保留原值）。')
      return
    }
    const credentials = {}
    if (secretInput) credentials['DEEPSALE_WECOM_SECRET'] = secretInput
    runAction(
      () =>
        requestJson(API + '/settings/sinks', {
          method: 'POST',
          body: {
            actor: 'human',
            confirm: true,
            credentials,
            wecom: {
              enabled: true,
              mode: 'app',
              corp_id: wecomCorpId.trim(),
              agent_id: wecomAgentId.trim(),
              touser: wecomTouser.trim() || '@all',
            },
          },
        }),
      (doc) => {
        applyDoc(doc)
        setWecomSecret('')
        setMessageTone('info')
        setMessage('企业微信自建应用配置已保存（不回显 Secret）；请先确认企业可信 IP 已配置，再发送测试消息验证连通。')
      },
    )
  }
  const testWecom = (target) => {
    if (busy || props.switchingClient) return
    setWecomTestResult(null)
    const label = target === 'wecom_app' ? '企业微信自建应用' : '企业微信群机器人'
    runAction(
      () =>
        requestJson(API + '/sinks/test', {
          method: 'POST',
          body: { actor: 'human', target },
        }),
      (doc) => {
        setWecomTestResult(doc)
        setMessageTone('info')
        const text =
          label + '测试消息已发送成功（仅发纯连通测试消息，不含任何业务线索）；回执在左侧「已推送」登记。'
        setMessage(text)
        if (typeof props.setNotice === 'function') props.setNotice({ kind: 'info', text })
      },
      (failure) => {
        setWecomTestResult({
          ok: false,
          target,
          error: failure && failure.code,
          detail: failure && failure.detail,
        })
        if (typeof props.setNotice === 'function') {
          props.setNotice({
            kind: 'error',
            text: label + '测试消息发送失败：' + sinkFailureLabel(failure),
          })
        }
      },
    )
  }
  const feishuStateText =
    (creds.feishu.app_id_configured ? 'App ID 已配置（' + String(creds.feishu.app_id_masked || '已脱敏') + '）' : 'App ID 未配置') +
    ' · ' +
    (creds.feishu.app_secret_configured ? 'App Secret 已配置（' + String(creds.feishu.app_secret_masked || '已脱敏') + '）' : 'App Secret 未配置')
  return h(
    'div',
    { className: 'sgroup', 'data-testid': 'settings-push-channels-card' },
    h('h3', null, '推送通道设置'),
    h(
      'div',
      { className: 'ds-muted' },
      '凭据仅保存在本工作区 secrets.env（chmod 600），保存后只显示脱敏状态，绝不回显明文 Secret；真实外发仍受人工二次确认与发前验活门禁约束。',
    ),
    loading ? h('div', { className: 'ds-muted', 'data-testid': 'sinks-loading' }, '正在读取推送通道配置…') : null,
    loadError
      ? h(
          'div',
          { className: 'ds-error', role: 'alert', 'data-testid': 'sinks-load-error' },
          loadError,
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              style: { marginLeft: 8 },
              'data-testid': 'sinks-reload',
              disabled: busy,
              onClick: () => setLoadTick((value) => value + 1),
            },
            '重试',
          ),
        )
      : null,
    h(
      'div',
      { className: 'ds-card ds-sink-tier', 'data-testid': 'feishu-wizard' },
      h('div', { className: 'ds-title' }, 'Tier 1 · 飞书机器人（推荐 · 零域名零服务器长连接）'),
      h(
        'div',
        { className: 'ds-subtitle' },
        '第 1 步：填入应用凭据（自建应用）',
      ),
      h(
        'div',
        { className: 'ds-muted', 'data-testid': 'feishu-credentials-state' },
        feishuStateText,
      ),
      h(
        'div',
        { className: 'ds-row' },
        h('input', {
          value: feishuAppId,
          'data-testid': 'feishu-app-id',
          placeholder: creds.feishu.app_id_configured ? '已配置（留空保存不覆盖）' : '飞书 App ID',
          disabled: busy,
          onChange: (event) => setFeishuAppId(event.target.value),
        }),
        h('input', {
          type: 'password',
          value: feishuAppSecret,
          'data-testid': 'feishu-app-secret',
          placeholder: creds.feishu.app_secret_configured ? '已配置（留空保存不覆盖）' : '飞书 App Secret',
          disabled: busy,
          onChange: (event) => setFeishuAppSecret(event.target.value),
        }),
        h(
          'button',
          {
            type: 'button',
            className: 'btn primary',
            'data-primary': 'true',
            'data-testid': 'feishu-save-credentials',
            disabled: busy,
            onClick: saveFeishuCredentials,
          },
          '保存应用凭据',
        ),
      ),
      h(
        'details',
        { className: 'ds-more', 'data-testid': 'feishu-permissions-guide' },
        h('summary', null, '查看简明中文权限清单（5 项最小 Bot 权限 + 长连接订阅）'),
        h(
          'div',
          { className: 'ds-muted' },
          '5 项最小 Bot 权限：im:message、im:message:send_as_bot、im:message:readonly、im:chat:readonly、im:message:p2p_msg:readonly；长连接订阅事件：card.action.trigger（卡片按钮回调）与 im.message.receive_v1（接收单聊「你好」自动绑定）。在飞书开放平台为自建应用开通后发布版本即可，无需公网域名或服务器。',
        ),
      ),
      h(
        'div',
        { className: 'ds-subtitle', style: { marginTop: '12px' } },
        '第 2 步：启动长连接并绑定接收会话（单聊默认 / 群聊可选）',
      ),
      h(
        'div',
        { className: 'ds-row' },
        h(
          'span',
          { className: 'ds-chip ' + (wsInfo.tone === 'ok' ? 'ds-chip-ok' : wsInfo.tone === 'err' ? 'ds-chip-bad' : 'ds-chip-warn'), 'data-testid': 'feishu-ws-status' },
          '长连接：' + wsInfo.label,
        ),
        wsStatus && wsStatus.error && wsInfo.tone === 'err'
          ? h(
              'span',
              { className: 'ds-muted', 'data-testid': 'feishu-ws-error' },
              '连接失败：' +
                sinkFailureLabel({ code: wsStatus.error }) +
                '；请检查应用凭据、权限与长连接订阅后重试',
            )
          : null,
        h(
          'button',
          {
            type: 'button',
            className: 'btn',
            'data-testid': 'feishu-ws-start',
            disabled: busy || wsInfo.running,
            onClick: () => wsAction('start'),
          },
          '启动长连接',
        ),
        h(
          'button',
          {
            type: 'button',
            className: 'btn ghost',
            'data-testid': 'feishu-ws-stop',
            disabled: busy || !wsInfo.running,
            onClick: () => wsAction('stop'),
          },
          '停止长连接',
        ),
        h(
          'button',
          {
            type: 'button',
            className: 'btn mini',
            'data-testid': 'feishu-ws-refresh',
            disabled: busy,
            onClick: () => wsAction('status'),
          },
          '刷新长连接状态',
        ),
      ),
      h(
        'div',
        { className: 'ds-card', 'data-testid': 'feishu-p2p-box' },
        h('div', { className: 'ds-subtitle' }, '单聊模式（推荐）'),
        h(
          'div',
          { className: 'ds-muted' },
          '在飞书中给机器人发一句「你好」即可自动绑定单聊，无需手抄 ID。',
        ),
        h(
          'div',
          { className: 'ds-row' },
          h(
            'span',
            { className: 'ds-muted', 'data-testid': 'feishu-p2p-status' },
            p2pStatusText(),
          ),
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              'data-testid': 'feishu-refresh-bind',
              disabled: busy,
              onClick: refreshBind,
            },
            '刷新绑定状态',
          ),
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              'data-testid': 'feishu-use-p2p',
              disabled: busy,
              onClick: switchToP2p,
            },
            '切换为单聊自动绑定',
          ),
        ),
      ),
      h(
        'div',
        { className: 'ds-card', 'data-testid': 'feishu-group-box' },
        h('div', { className: 'ds-subtitle' }, '团队群聊模式（可选）'),
        h(
          'div',
          { className: 'ds-row' },
          h(
            'button',
            {
              type: 'button',
              className: 'btn mini',
              'data-testid': 'feishu-load-chats',
              disabled: busy,
              onClick: loadChats,
            },
            '拉取机器人所在群',
          ),
          feishuChats.length
            ? h(
                'select',
                {
                  'data-testid': 'feishu-chat-select',
                  value: selectedChatId,
                  disabled: busy,
                  onChange: (event) => setSelectedChatId(event.target.value),
                },
                feishuChats.map((chat) =>
                  h(
                    'option',
                    { key: String(chat.chat_id || ''), value: String(chat.chat_id || '') },
                    String(chat.name || '未命名群聊') +
                      (chat.chat_type === 'group' || chat.chat_mode === 'group' ? '（群聊）' : ''),
                  ),
                ),
              )
            : null,
        ),
        feishuChatsNote
          ? h('div', { className: 'ds-muted', 'data-testid': 'feishu-chats-note' }, feishuChatsNote)
          : null,
        h(
          'div',
          { className: 'ds-note' },
          '选中群聊并保存后，将把群聊设为当前接收会话；下方允许操作人白名单会一并保存。',
        ),
        h(
          'div',
          { className: 'ds-rowbtns' },
          h(
            'button',
            {
              type: 'button',
              className: 'btn',
              'data-testid': 'feishu-save-group',
              disabled: busy || !selectedChatId,
              onClick: saveFeishuGroup,
            },
            '保存群聊绑定',
          ),
        ),
      ),
      h(
        'div',
        { className: 'ds-card', 'data-testid': 'feishu-operators-box' },
        h('div', { className: 'ds-subtitle' }, '允许操作人白名单（可选 · 单聊/群聊通用）'),
        h(
          'div',
          { className: 'ds-muted' },
          '群聊中配置后仅白名单负责人可点击 A/B/C/D 改状态，留空表示不限制；单聊默认仅绑定人可操作，也可先保存白名单备用。每行一个 open_id，可随时单独保存，不会改动当前会话绑定。',
        ),
        h(
          'div',
          { className: 'ds-col' },
          h(
            'label',
            { className: 'ds-label' },
            '允许操作人白名单（allowed_operators，每行一个 open_id；留空表示不限制）',
          ),
          h('textarea', {
            value: allowedOperators,
            'data-testid': 'feishu-allowed-operators',
            placeholder: '每行一个操作人 open_id；留空表示不限制',
            disabled: busy,
            onChange: (event) => setAllowedOperators(event.target.value),
          }),
        ),
        h(
          'div',
          { className: 'ds-rowbtns' },
          h(
            'button',
            {
              type: 'button',
              className: 'btn',
              'data-testid': 'feishu-save-operators',
              disabled: busy,
              onClick: saveAllowedOperators,
            },
            '保存允许操作人白名单',
          ),
        ),
      ),
      h(
        'div',
        { className: 'ds-card', 'data-testid': 'feishu-test-box' },
        h('div', { className: 'ds-subtitle' }, '第 3 步：发送测试卡片'),
        h(
          'div',
          { className: 'ds-muted' },
          '仅发纯连通测试卡片，不含任何业务线索。',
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
              'data-testid': 'feishu-test-card',
              disabled: busy,
              onClick: testFeishuCard,
            },
            '发送飞书测试卡片',
          ),
        ),
        feishuTestResult
          ? h(
              'div',
              { className: feishuTestResult.ok ? 'ds-notice' : 'ds-error', 'data-testid': 'feishu-test-result' },
              feishuTestResult.ok
                ? '飞书测试卡片发送成功：仅发纯连通测试卡片，不含任何业务线索'
                : '飞书测试卡片发送失败：' + sinkFailureLabel(feishuTestResult),
            )
          : null,
      ),
    ),
    h(
      'div',
      { className: 'ds-card ds-sink-tier', 'data-testid': 'wecom-settings' },
      h('div', { className: 'ds-title' }, 'Tier 2 · 企业微信（保留口子 · 前置透明）'),
      h(
        'div',
        { className: 'ds-row' },
        h(
          'button',
          {
            type: 'button',
            className: wecomMode === 'webhook' ? 'btn primary' : 'btn',
            'aria-pressed': wecomMode === 'webhook' ? 'true' : 'false',
            'data-testid': 'wecom-mode-webhook',
            disabled: busy,
            onClick: () => setWecomMode('webhook'),
          },
          '群机器人 Webhook（零域名开箱）',
        ),
        h(
          'button',
          {
            type: 'button',
            className: wecomMode === 'app' ? 'btn primary' : 'btn',
            'aria-pressed': wecomMode === 'app' ? 'true' : 'false',
            'data-testid': 'wecom-mode-app',
            disabled: busy,
            onClick: () => setWecomMode('app'),
          },
          '自建应用（需企业可信 IP）',
        ),
      ),
      h(
        'div',
        { className: 'ds-muted', 'data-testid': 'wecom-credentials-state' },
        'Webhook ' +
          (creds.wecom.webhook_configured ? '已配置（' + String(creds.wecom.webhook_masked || '已脱敏') + '）' : '未配置') +
          ' · Secret ' +
          (creds.wecom.secret_configured ? '已配置（' + String(creds.wecom.secret_masked || '已脱敏') + '）' : '未配置'),
      ),
      wecomMode === 'webhook'
        ? h(
            'div',
            { className: 'ds-col', 'data-testid': 'wecom-webhook-box' },
            h(
              'div',
              { className: 'ds-row' },
              h('input', {
                type: 'password',
                value: wecomWebhook,
                'data-testid': 'wecom-webhook-input',
                placeholder: creds.wecom.webhook_configured ? '已配置（留空保存不覆盖）' : '企业微信群机器人 Webhook',
                disabled: busy,
                onChange: (event) => setWecomWebhook(event.target.value),
              }),
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn primary',
                  'data-primary': 'true',
                  'data-testid': 'wecom-save-webhook',
                  disabled: busy,
                  onClick: saveWecomWebhook,
                },
                '保存 Webhook',
              ),
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'wecom-test-webhook',
                  disabled: busy,
                  onClick: () => testWecom('wecom_webhook'),
                },
                '发送测试消息',
              ),
            ),
            h(
              'div',
              { className: 'ds-muted' },
              '零域名开箱：贴入群机器人 Webhook 即可推 Markdown 执行卡，回执在左侧「已推送」登记。仅发纯连通测试消息，不含任何业务线索。',
            ),
            wecomTestResult && wecomTestResult.target !== 'wecom_app'
              ? h(
                  'div',
                  { className: wecomTestResult.ok ? 'ds-notice' : 'ds-error', 'data-testid': 'wecom-test-result' },
                  wecomTestResult.ok
                    ? '企业微信群机器人测试消息发送成功：纯连通测试，不含任何业务线索；回执在左侧「已推送」登记'
                    : '企业微信群机器人测试消息发送失败：' + sinkFailureLabel(wecomTestResult),
                )
              : null,
          )
        : h(
            'div',
            { className: 'ds-col', 'data-testid': 'wecom-app-box' },
            h(
              'div',
              { className: 'ds-warn', 'data-testid': 'wecom-app-gate' },
              '前置门槛：需在企微后台配置企业可信 IP（否则易触发 60020）；按钮自动回传需公网 HTTPS 回调域名（归后续版本，当前可在侧栏登记回执）。',
            ),
            h(
              'div',
              { className: 'ds-row' },
              h('input', {
                value: wecomCorpId,
                'data-testid': 'wecom-corp-id',
                placeholder: 'CorpID',
                disabled: busy,
                onChange: (event) => setWecomCorpId(event.target.value),
              }),
              h('input', {
                value: wecomAgentId,
                'data-testid': 'wecom-agent-id',
                placeholder: 'AgentID',
                disabled: busy,
                onChange: (event) => setWecomAgentId(event.target.value),
              }),
              h('input', {
                type: 'password',
                value: wecomSecret,
                'data-testid': 'wecom-secret',
                placeholder: creds.wecom.secret_configured ? '已配置（留空保存不覆盖）' : 'Secret',
                disabled: busy,
                onChange: (event) => setWecomSecret(event.target.value),
              }),
              h('input', {
                value: wecomTouser,
                'data-testid': 'wecom-touser',
                placeholder: '接收人（touser），默认 @all',
                disabled: busy,
                onChange: (event) => setWecomTouser(event.target.value),
              }),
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
                  'data-testid': 'wecom-save-app',
                  disabled: busy,
                  onClick: saveWecomApp,
                },
                '保存自建应用配置',
              ),
              h(
                'button',
                {
                  type: 'button',
                  className: 'btn',
                  'data-testid': 'wecom-test-app',
                  disabled: busy,
                  onClick: () => testWecom('wecom_app'),
                },
                '发送测试消息',
              ),
            ),
            wecomTestResult && wecomTestResult.target === 'wecom_app'
              ? h(
                  'div',
                  { className: wecomTestResult.ok ? 'ds-notice' : 'ds-error', 'data-testid': 'wecom-test-result' },
                  wecomTestResult.ok
                    ? '企业微信自建应用测试消息发送成功：纯连通测试，不含任何业务线索；回执在左侧「已推送」登记'
                    : '企业微信自建应用测试消息发送失败：' + sinkFailureLabel(wecomTestResult),
                )
              : null,
          ),
    ),
    message
      ? h(
          'div',
          {
            className: messageTone === 'error' ? 'ds-error' : 'ds-notice',
            role: 'status',
            'data-testid': 'push-channels-message',
          },
          message,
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
      h(PushChannelsSettings, {
        scopeKey: props.scopeKey !== undefined ? String(props.scopeKey || '') : scopeKey,
        busy: Boolean(props.busy),
        switchingClient: Boolean(props.switchingClient),
        setNotice: props.setNotice,
      }),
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
        { className: 'sgroup', 'data-testid': 'settings-engine-card' },
        h('h3', null, '引擎'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '引擎'),
          h('div', { className: 'ds-setting-value' }, '本机 DeepSale 引擎 · 仅通过同源本机接口访问当前工作区（只读）'),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '仓库路径 / 数据库路径 / 代码版本'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h('span', { className: 'ds-muted' }, '开源版本不显示本机仓库路径、数据库路径与内部提交号。'),
          ),
        ),
      ),
      h(
        'div',
        { className: 'sgroup', 'data-testid': 'settings-packs-card' },
        h('h3', null, '包（行业配置）'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '已装行业包'),
          h(
            'div',
            { className: 'ds-setting-value', 'data-testid': 'settings-packs-list' },
            (data.packs && data.packs.length
              ? data.packs
              : [
                  { name: 'design', display_name: '设计' },
                  { name: 'travel', display_name: '旅游' },
                  { name: 'aivideo', display_name: 'AI 视频' },
                ])
              .map((item) => PACK_SHORT_LABELS[String(item.name || '')] || String(item.display_name || item.name || ''))
              .filter(Boolean)
              .join(' / '),
          ),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '关键词模板'),
          h('div', { className: 'ds-setting-value' }, h('span', { className: 'ds-muted' }, '不预置固定模板；计划词由行业包与目标需求实时生成，可在下方「关键词调词与拒因对账」预览')),
        ),
      ),
      h(
        'div',
        { className: 'sgroup', 'data-testid': 'settings-tencent-card' },
        h('h3', null, '腾讯表与同步'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '同步状态'),
          h('div', { className: 'ds-setting-value' }, h('span', { className: 'ds-chip ds-chip-warn' }, '暂未接入 · 当前仅在本机工作区运行')),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '立即回写'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h('span', { className: 'ds-muted' }, '当前版本不写入腾讯表，不提供回写按钮，也不显示伪造的额度或同步队列数字。'),
          ),
        ),
        h(
          'div',
          { className: 'ds-board-note' },
          '不接入腾讯表不影响跑批、审核、情报卡预览与人工确认推送；今日调用额度、同步队列与立即回写尚未接入。',
        ),
      ),
      h(
        'div',
        { className: 'sgroup', 'data-testid': 'settings-run-card' },
        h('h3', null, '跑批与审核'),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '批量操作'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h('span', { className: 'ds-muted' }, '每批最多加载 12 页；到「任务」页查看抓取来源连接状态和批次结果。'),
          ),
        ),
        h(
          'div',
          { className: 'srow' },
          h('span', { className: 'lbl' }, '交付与回执'),
          h(
            'div',
            { className: 'ds-setting-value' },
            h('span', { className: 'ds-muted' }, '本机只读跑批、人工审核、情报卡预览与人工二次确认后推送；飞书/企微为真实通道，本地模拟通道仅用于离线验收。'),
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
              '风控熔断（需人工恢复）：所有抓取源（含 BSK 免费只读线、TikHub 付费只读线与离线样例）暂时均无法启动；请确认后点击「人工解除熔断」。',
            )
          : null,
        risk.abnormal
          ? h(
              'div',
              { className: 'ds-error', 'data-testid': 'risk-abnormal-banner' },
              '风险状态异常：按不放行处理，不会自动清理。',
            )
          : risk.wall_reason
            ? riskResumeAllowed
              ? null
              : h('div', { className: 'ds-error', 'data-testid': 'risk-locked-banner' }, '当前处于熔断状态且暂不可人工解除；按不放行处理。')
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
                  className: 'btn primary',
                  'data-primary': 'true',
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
                  className: 'btn',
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
                className: 'btn primary',
                'data-primary': 'true',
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
                className: 'btn danger',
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
  const [reviewFocusPush, setReviewFocusPush] = React.useState(null)
  const [reviewBatchFocus, setReviewBatchFocus] = React.useState(null)
  const [tasksUi, setTasksUi] = React.useState({ taskId: '', runId: '' })
  const [tasksFoldNonce, setTasksFoldNonce] = React.useState(0)
  const focusPushSeqRef = React.useRef ? React.useRef(0) : { current: 0 }
  const mainRef = React.useRef ? React.useRef(null) : { current: null }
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
      requestJson(API + '/leads' + withQuery('', { state: 'approved', limit: 500 })).catch(() => ({ ok: false, leads: [] })),
      requestJson(API + '/workspace'),
      requestJson(API + '/readiness'),
    ])
      .then(([status, packs, runs, queue, deliveries, pending, approved, workspace, readiness]) => {
        if (seq !== refreshSeqRef.current) return
        if (requestScope !== activeScopeRef.current) return
        const nextPacks = packs.packs || []
        const nextRuns = runs.runs || []
        const nextScope = scopeKeyFromDocuments(workspace, status)
        const responses = [status, packs, runs, queue, deliveries, pending, approved, workspace, readiness]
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
          setReviewBatchFocus(null)
          setTasksUi({ taskId: '', runId: '' })
          setTasksFoldNonce((value) => value + 1)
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
          deliveries: enrichDeliveryDoc(deliveries || { items: [], targets: [] }, approved && approved.leads),
          leadsPending: pending.leads || [],
          leadsApproved: (approved && approved.leads) || [],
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

  // `.ds-main` 是跨视图复用的唯一滚动容器；切换到任何视图前同步归零，
  // 保证新视图从页头开始；同视图内的筛选/搜索/刷新/展开不触发（不依赖 view 之外的状态），
  // 且在渲染前完成，不会覆盖 focus 的 scrollIntoView（其 effect 在渲染后执行）。
  const resetMainScroll = () => {
    const node = mainRef.current
    if (node) node.scrollTop = 0
  }

  const goView = (next) => {
    resetMainScroll()
    setView(next)
  }

  const switchView = (next) => {
    setReviewTaskFilter('')
    setReviewFocusPush(null)
    setReviewBatchFocus(null)
    goView(next)
    refresh()
  }

  const openReviewForTask = (taskId) => {
    setReviewTaskFilter(String(taskId || ''))
    setReviewFocusPush(null)
    setReviewBatchFocus(null)
    goView('review')
    refresh()
  }

  const openBatchForTask = (taskIdValue, batchIdValue, runIdValue) => {
    const taskKey = String(taskIdValue || '')
    const batchKey = String(batchIdValue || '')
    if (!batchKey) {
      openReviewForTask(taskKey)
      return
    }
    setOpenLead(null)
    setReviewTaskFilter('')
    setReviewFocusPush(null)
    setTasksUi({ taskId: taskKey, runId: String(runIdValue || '') })
    setReviewBatchFocus({
      taskId: taskKey,
      batchId: batchKey,
      runId: String(runIdValue || ''),
      nonce: String(Date.now()) + ':' + batchKey,
    })
    goView('review')
    refresh()
  }

  const backToTasks = () => {
    setOpenLead(null)
    setReviewBatchFocus(null)
    setTasksFoldNonce((value) => value + 1)
    goView('tasks')
    refresh()
  }

  const showAllFromBatch = () => {
    setReviewBatchFocus(null)
    goView('review')
    refresh()
  }

  const selectTaskUi = (taskIdValue) => {
    const key = String(taskIdValue || '')
    setTasksUi((current) => ({ taskId: key, runId: current.taskId === key ? current.runId : '' }))
  }

  const selectRunUi = (runIdValue) => {
    setTasksUi((current) => ({ taskId: current.taskId, runId: String(runIdValue || '') }))
  }

  const gotoPushForLead = (lead) => {
    const leadCode = lead && lead.lead_code ? String(lead.lead_code) : ''
    focusPushSeqRef.current += 1
    setOpenLead(null)
    setReviewTaskFilter('')
    setReviewBatchFocus(null)
    setReviewFocusPush({
      nonce: String(Date.now()) + ':' + String(focusPushSeqRef.current),
      tab: 'push',
      pushSub: 'unpushed',
      leadCode,
    })
    goView('review')
    refresh()
  }

  const refreshAll = () => {
    setNotice((current) => (current && current.kind === 'info' ? null : current))
    refresh()
  }

  const gotoInsights = (lead) => {
    setReviewBatchFocus(null)
    const packKey =
      lead && lead.pack_name && lead.pack_version
        ? lead.pack_name + '@' + lead.pack_version
        : ''
    const available = ((data && data.packs) || []).some((entry) => packKeyOf(entry) === packKey)
    if (packKey && available) {
      setPackSelection((current) => ({ key: packKey, source: 'manual', scope: (current && current.scope) || '' }))
    }
    goView('insights')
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
        { ref: mainRef, className: 'ds-main', 'data-testid': 'ds-main' },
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
                    onOpenBatch: openBatchForTask,
                    onRefresh: refreshAll,
                    selectedTaskId: tasksUi.taskId,
                    selectedRunId: tasksUi.runId,
                    onSelectTask: selectTaskUi,
                    onSelectRun: selectRunUi,
                    foldNonce: tasksFoldNonce,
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
                      nonce,
                      taskFilter: reviewTaskFilter,
                      focusPush: reviewFocusPush,
                      focusBatch: reviewBatchFocus,
                      onBackToTasks: backToTasks,
                      onShowAllBatch: showAllFromBatch,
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
                          scopeKey: activeScopeKey,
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
            onGotoPush: gotoPushForLead,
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
  pushCardPreview,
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
  responseScopeMatches,
  errorText,
  runErrorLabel,
  defaultRunSource,
  budgetDraftFromSource,
  rejectCodeLabel,
  rejectReasonLabel,
  tuningActionLabel,
  applyModeLabel,
  riskWallActive,
  platformDisplayLabel,
  platformLabel,
  feedbackFollowBadge,
  deliveryTargetOptions,
  pushTargetReadiness,
  sinkFailureLabel,
  scheduleStatusLabel,
  PushChannelsSettings,
  SchedulePanel,
}
return module.exports}})
