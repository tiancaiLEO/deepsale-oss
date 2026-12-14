/* Built by plugin/scripts/build-client.mjs from plugin/src/client/index.js.
 * Do not edit: run npm run build (or node plugin/scripts/build-client.mjs). */
window.__ModuleLoader__.load({id:"@deepsale/dsh-plugin",factory:require=>{var module={exports:{}};var exports=module.exports;
Object.defineProperty(exports,Symbol.toStringTag,{value:"Module"});
/**
 * DeepSale OSS sidebar panel.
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

const STYLE = `
#deepsale-oss-root { display: flex; flex-direction: column; gap: 12px; padding: 12px; font-size: 12px; color: var(--dsw-alias-text-primary, #1f2933); }
#deepsale-oss-root .ds-card { border: 1px solid rgba(127, 127, 127, 0.28); border-radius: 8px; padding: 10px 12px; background: var(--dsw-alias-bg-secondary, transparent); display: flex; flex-direction: column; gap: 8px; }
#deepsale-oss-root .ds-row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
#deepsale-oss-root .ds-muted { opacity: 0.7; }
#deepsale-oss-root .ds-title { font-weight: 600; font-size: 13px; }
#deepsale-oss-root .ds-chip { border: 1px solid rgba(127, 127, 127, 0.32); border-radius: 999px; padding: 1px 8px; font-size: 11px; }
#deepsale-oss-root .ds-ok { color: #1a7f37; }
#deepsale-oss-root .ds-bad { color: #b42318; font-weight: 600; }
#deepsale-oss-root .ds-error { border: 1px solid #b42318; border-radius: 8px; padding: 8px 10px; color: #b42318; background: rgba(180, 35, 24, 0.06); white-space: pre-wrap; }
#deepsale-oss-root .ds-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(92px, 1fr)); gap: 8px; }
#deepsale-oss-root .ds-metric { border: 1px solid rgba(127, 127, 127, 0.24); border-radius: 8px; padding: 6px 8px; display: flex; flex-direction: column; gap: 2px; }
#deepsale-oss-root .ds-metric b { font-size: 16px; }
#deepsale-oss-root input { flex: 1 1 140px; min-width: 120px; padding: 5px 8px; border-radius: 6px; border: 1px solid rgba(127, 127, 127, 0.4); background: transparent; color: inherit; font: inherit; }
#deepsale-oss-root button { padding: 5px 10px; border-radius: 6px; border: 1px solid rgba(127, 127, 127, 0.4); background: transparent; color: inherit; font: inherit; cursor: pointer; }
#deepsale-oss-root button[data-primary="true"] { border-color: #1f6feb; color: #1f6feb; }
#deepsale-oss-root button:disabled { opacity: 0.5; cursor: default; }
#deepsale-oss-root ul { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
#deepsale-oss-root li.ds-lead { border: 1px solid rgba(127, 127, 127, 0.24); border-radius: 8px; padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; }
#deepsale-oss-root .ds-lead-head { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
#deepsale-oss-root .ds-text { white-space: pre-wrap; line-height: 1.5; }
#deepsale-oss-root .ds-evidence { background: rgba(127, 127, 127, 0.10); border-radius: 6px; padding: 6px 8px; white-space: pre-wrap; }
#deepsale-oss-root a { color: #1f6feb; word-break: break-all; }
#deepsale-oss-root .ds-split { display: flex; gap: 6px; }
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

function formatAge(stamp) {
  if (!stamp) return ''
  return String(stamp).replace('T', ' ').replace(/\.\d+/, '').replace(/([+-]\d\d:\d\d|Z)$/, '')
}

function safeSourceUrl(value) {
  if (typeof value !== 'string') return null
  const text = value.trim()
  return /^https?:\/\//i.test(text) ? text : null
}

function Metric(props) {
  return h('div', { className: 'ds-metric' }, h('span', { className: 'ds-muted' }, props.label), h('b', null, props.value))
}

function LeadRow(props) {
  const lead = props.lead
  const extended = lead.extended && typeof lead.extended === 'object' ? lead.extended : null
  const claims = (lead.claims && lead.claims.claims) || []
  const unknowns = (lead.claims && lead.claims.unknowns) || []
  const evidence = claims.map((claim) => claim.kind + '：' + claim.value + '（原文「' + claim.quote + '」）')
  const sourceText = lead.source_url === undefined || lead.source_url === null ? '' : String(lead.source_url)
  const sourceHref = safeSourceUrl(sourceText)
  return h(
    'li',
    { className: 'ds-lead' },
    h(
      'div',
      { className: 'ds-lead-head' },
      h('strong', null, lead.lead_code),
      h('span', { className: 'ds-chip' }, lead.platform + '/' + lead.object_type),
      h('span', { className: 'ds-chip' }, lead.state || ''),
      lead.decision_actor ? h('span', { className: 'ds-chip' }, '人工 ' + (lead.decision_scope || '')) : null,
      lead.feedback_code ? h('span', { className: 'ds-chip' }, '反馈 ' + lead.feedback_code) : null,
      lead.delivery_count ? h('span', { className: 'ds-chip' }, '已发卡 ' + lead.delivery_count) : null,
    ),
    h('div', { className: 'ds-text' }, lead.text),
    h(
      'div',
      { className: 'ds-row ds-muted' },
      lead.city ? h('span', null, '城市 ' + lead.city) : null,
      h('span', null, '版本 ' + (lead.content_revision || '')),
      h('span', null, '发布时间 ' + formatAge(lead.published_at)),
      h('span', null, '批次 ' + (lead.batches || []).join(', ')),
    ),
    sourceHref
      ? h('a', { href: sourceHref, target: '_blank', rel: 'noopener noreferrer' }, sourceText)
      : sourceText
        ? h('span', { className: 'ds-muted' }, sourceText)
        : null,
    extended && Object.keys(extended).length
      ? h('div', { className: 'ds-evidence' }, '扩展字段：' + JSON.stringify(extended))
      : null,
    evidence.length ? h('div', { className: 'ds-evidence' }, evidence.join('\n')) : null,
    unknowns.length ? h('div', { className: 'ds-muted' }, '未知项：' + unknowns.join(', ')) : null,
    lead.reject_reason
      ? h(
          'div',
          { className: 'ds-evidence' },
          '判定依据：' + (lead.reject_reason.code || '') + ' ' + (lead.reject_reason.text || ''),
        )
      : null,
    lead.failure_reason
      ? h('div', { className: 'ds-evidence' }, '技术失败：' + lead.failure_reason + '（待重判，不计质量拒绝）')
      : null,
    lead.state === 'pending_review'
      ? h(
          'div',
          { className: 'ds-split' },
          h(
            'button',
            {
              type: 'button',
              'data-primary': 'true',
              disabled: props.busy,
              onClick: () => props.onReview(lead, 'pass'),
            },
            '通过（仅审核）',
          ),
          h(
            'button',
            {
              type: 'button',
              disabled: props.busy,
              onClick: () => props.onReview(lead, 'reject'),
            },
            '拒绝',
          ),
        )
      : null,
  )
}

function DeepSalePanel() {
  const [view, setView] = React.useState({ state: 'loading', data: null, error: null })
  const [marker, setMarker] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const [notice, setNotice] = React.useState(null)

  const load = React.useCallback(() => {
    setView((previous) => ({ state: previous.data ? 'refreshing' : 'loading', data: previous.data, error: null }))
    return requestJson(API + '/status')
      .then((document) => setView({ state: 'ready', data: document, error: null }))
      .catch((error) =>
        setView({ state: 'error', data: null, error: String((error && error.message) || error) }),
      )
  }, [])

  React.useEffect(() => {
    load()
  }, [load])

  const review = React.useCallback(
    (lead, decision) => {
      setBusy(true)
      setNotice(null)
      requestJson(API + '/leads/' + encodeURIComponent(lead.lead_code) + '/review', {
        method: 'POST',
        body: { actor: 'human', scope: 'review_only', decision },
      })
        .then(() => {
          setNotice((decision === 'pass' ? '已通过（仅审核，未创建外发任务）：' : '已拒绝：') + lead.lead_code)
          return load()
        })
        .catch((error) => setNotice('操作失败：' + String((error && error.message) || error)))
        .then(() => setBusy(false))
    },
    [load],
  )

  const runBatch = React.useCallback(() => {
    setBusy(true)
    setNotice(null)
    const payload = {}
    if (marker.trim()) payload.marker = marker.trim()
    requestJson(API + '/batches/run', { method: 'POST', body: payload })
      .then((document) => {
        setNotice('已起批 ' + document.batch_id + '，共 ' + document.leads.length + ' 条线索（合成样例）')
        return load()
      })
      .catch((error) => setNotice('起批失败：' + String((error && error.message) || error)))
      .then(() => setBusy(false))
  }, [load, marker])

  const data = view.data
  const identity = data ? (data.status ? data.status : data) : null
  const funnel = identity && identity.funnel ? identity.funnel : null
  const leads = identity && identity.recent_leads ? identity.recent_leads : []
  const batches = identity && identity.batches ? identity.batches : []
  const latest = batches.length ? batches[batches.length - 1] : null
  const connected = view.state === 'ready' || view.state === 'refreshing'
  const feedback = (funnel && funnel.feedback) || {}

  return h(
    'div',
    { id: STYLE_ID },
    h('style', null, STYLE),
    h(
      'div',
      { className: 'ds-card' },
      h(
        'div',
        { className: 'ds-row' },
        h('span', { className: 'ds-title' }, 'DeepSale OSS'),
        identity ? h('span', { className: 'ds-chip' }, identity.mode + '/' + identity.client) : null,
        h(
          'span',
          { className: connected ? 'ds-ok' : 'ds-bad' },
          view.state === 'loading' ? '连接中…' : connected ? '● 已连接本实例引擎' : '● 引擎不可用',
        ),
      ),
      identity
        ? h(
            'div',
            { className: 'ds-row ds-muted' },
            h('span', null, '工作区 ' + identity.workspace),
            h('span', null, '实例 ' + String(data.instance_id || '')),
            h('span', null, '最新批次 ' + (latest ? latest.batch_id : '无')),
          )
        : h('div', { className: 'ds-muted' }, '尚未取得本实例身份。'),
      h(
        'div',
        { className: 'ds-row' },
        h('button', { type: 'button', onClick: () => load(), disabled: busy || view.state === 'loading' }, '刷新'),
      ),
    ),
    view.error
      ? h('div', { className: 'ds-error' }, 'DeepSale 引擎查询失败：' + view.error + '\n不会显示旧缓存，也不会假装成功。')
      : null,
    notice ? h('div', { className: 'ds-evidence' }, notice) : null,
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '起批'),
      h(
        'div',
        { className: 'ds-row' },
        h('input', {
          value: marker,
          placeholder: '本轮独有标记（写入首条合成帖子）',
          onChange: (event) => setMarker(event.target.value),
        }),
        h('button', { type: 'button', 'data-primary': 'true', onClick: runBatch, disabled: busy }, '起批（样例任务）'),
      ),
      h('div', { className: 'ds-muted' }, '合成样例经同一条入库与判定主链运行；审核默认仅记录人工决定，不创建外发任务。'),
    ),
    funnel
      ? h(
          'div',
          { className: 'ds-card' },
          h('div', { className: 'ds-title' }, '漏斗概览'),
          h(
            'div',
            { className: 'ds-grid' },
            h(Metric, { label: '待审核', value: funnel.pending_review }),
            h(Metric, { label: '已通过待推送', value: funnel.pending_push }),
            h(Metric, { label: '外发任务', value: funnel.pending_delivery_tasks }),
            h(Metric, { label: '已发卡', value: funnel.delivered_cards }),
            h(Metric, { label: '待重判', value: funnel.needs_rejudge }),
            h(Metric, { label: '已联系(A)', value: feedback.contacted || 0 }),
            h(Metric, { label: '已成单(D)', value: feedback.deal || 0 }),
          ),
          h(
            'div',
            { className: 'ds-row ds-muted' },
            h('span', null, '线索 ' + funnel.total_leads),
            h('span', null, '已通过 ' + funnel.approved),
            h('span', null, '自动拒绝 ' + funnel.rejected_auto),
            h('span', null, '人工拒绝 ' + funnel.rejected_human),
            h('span', null, '待反馈 ' + (feedback.pending_feedback || 0)),
            h('span', null, '已同步表行 ' + funnel.table_rows_synced),
          ),
        )
      : null,
    h(
      'div',
      { className: 'ds-card' },
      h('div', { className: 'ds-title' }, '证据与人工审核'),
      leads.length
        ? h(
            'ul',
            null,
            leads.map((lead) =>
              h(LeadRow, { key: lead.lead_id, lead, busy, onReview: review }),
            ),
          )
        : h('div', { className: 'ds-muted' }, view.state === 'loading' ? '载入中…' : '暂无线索。'),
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
  PANEL_ID,
}
return module.exports}})
