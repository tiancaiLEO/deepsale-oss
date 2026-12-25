/**
 * Offline regression for Fix 48: pending-review lead cards keep the
 * search-result xsec_token in the rendered openable Xiaohongshu link while
 * unsafe schemes stay unlinked.
 *
 * Loads the committed browser bundle through a minimal host module loader and
 * pure React stub (no DOM, network or external package).
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import vm from 'node:vm'

const root = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
const builtCode = readFileSync(join(root, 'plugin', 'lib', 'client.js'), 'utf8')
const NOTE_ID = 'a'.repeat(24)
const LINK_MARK = 'SYNTHETIC48_XSEC_Aa1_-='
const OPENABLE_URL =
  'https://www.xiaohongshu.com/explore/' +
  NOTE_ID +
  '?xsec_token=' +
  LINK_MARK +
  '&xsec_source=pc_search'

function reactStub() {
  return {
    createElement: (type, props, ...children) => ({
      type,
      props: props || {},
      children: children.flat(Infinity).filter(
        (child) => child !== null && child !== undefined && child !== false,
      ),
    }),
    useState: (initial) => [typeof initial === 'function' ? initial() : initial, () => {}],
    useEffect: () => {},
    useCallback: (fn) => fn,
    useRef: (initial) => ({ current: initial }),
  }
}

function loadClient() {
  const registrations = []
  const sandbox = {
    window: { __ModuleLoader__: { load: (entry) => registrations.push(entry) } },
    console,
    fetch: () => Promise.reject(new Error('test must not fetch')),
    setInterval: () => 0,
    clearInterval: () => {},
  }
  sandbox.globalThis = sandbox
  vm.createContext(sandbox)
  vm.runInContext(builtCode, sandbox)
  assert.equal(registrations.length, 1)
  return registrations[0].factory((name) => {
    if (name !== 'react') throw new Error('unexpected require ' + name)
    return reactStub()
  })
}

function linksIn(node, found = []) {
  if (node === null || node === undefined || typeof node !== 'object') return found
  if (node.type === 'a') found.push(node)
  for (const child of node.children || []) linksIn(child, found)
  return found
}

function textOf(node) {
  if (node === null || node === undefined) return ''
  if (typeof node === 'string' || typeof node === 'number') return String(node)
  if (typeof node !== 'object') return ''
  return (node.children || []).map(textOf).join('')
}

test('pending-review lead card renders the tokenized Xiaohongshu link', () => {
  const client = loadClient()
  const tree = client.LeadRow({
    lead: {
      lead_code: 'DS-000001',
      state: 'pending_review',
      platform: 'xiaohongshu',
      object_type: 'post',
      text: '求推荐靠谱设计团队',
      source_url: OPENABLE_URL,
    },
    busy: false,
    onReview: () => {},
  })
  const links = linksIn(tree)
  assert.equal(links.length, 1)
  assert.equal(links[0].props.href, OPENABLE_URL)
  assert.equal(links[0].props.target, '_blank')
  assert.equal(links[0].props.rel, 'noopener noreferrer')
  assert.equal(textOf(links[0]), '打开原帖')
  assert.ok(!textOf(links[0]).includes('xsec_token='))
  assert.ok(links[0].props.href.includes('xsec_token=' + LINK_MARK))
  assert.ok(links[0].props.href.endsWith('&xsec_source=pc_search'))
})

test('safeSourceUrl preserves query tokens and refuses unsafe schemes', () => {
  const client = loadClient()
  assert.equal(client.safeSourceUrl(OPENABLE_URL), OPENABLE_URL)
  assert.equal(client.safeSourceUrl('https://example.invalid/explore/' + NOTE_ID), 'https://example.invalid/explore/' + NOTE_ID)
  assert.equal(client.safeSourceUrl('javascript:alert(1)'), null)
  assert.equal(client.safeSourceUrl('data:text/html,<script>alert(1)</script>'), null)
  assert.equal(client.safeSourceUrl(''), null)
  assert.equal(client.safeSourceUrl(null), null)
})

const COMMENT_ID = 'c1'.repeat(12)
const COMMENT_STABLE = NOTE_ID + ':' + COMMENT_ID
const COMMENT_AUTHOR = 'SYNTHETIC49_AUTHOR'

function commentLead(overrides) {
  return Object.assign(
    {
      lead_id: 109,
      lead_code: 'DS-000109',
      state: 'pending_review',
      task_id: 'task-fix49',
      platform: 'xiaohongshu',
      object_type: 'comment',
      stable_source_id: COMMENT_STABLE,
      parent_stable_source_id: NOTE_ID,
      author_display: COMMENT_AUTHOR,
      text: '同求，我们也需要包装设计外包',
      source_url: '',
      parent_source_url: OPENABLE_URL,
      comment_locator: {
        parent_stable_source_id: NOTE_ID,
        comment_id: COMMENT_ID,
        stable_source_id: COMMENT_STABLE,
      },
      published_at: '2026-12-12T10:30:00+08:00',
    },
    overrides || {},
  )
}

test('comment lead renders parent post context and comment locator, never 打开原帖', () => {
  const client = loadClient()
  const lead = commentLead()
  const row = client.LeadRow({ lead, packs: [], busy: false, onReview: () => {} })
  const links = linksIn(row)
  assert.equal(links.length, 1)
  assert.equal(links[0].props.href, OPENABLE_URL)
  assert.equal(links[0].props.target, '_blank')
  assert.equal(links[0].props.rel, 'noopener noreferrer')
  assert.equal(textOf(links[0]), '打开父帖')
  assert.equal(links[0].props.title, '在新标签页打开评论所属父帖')
  assert.ok(!links[0].props.href.includes('comment_id='))
  const visible = textOf(row)
  assert.equal(visible.includes('打开原帖'), false)
  assert.equal(visible.includes('打开评论链接'), false)
  assert.ok(visible.includes('评论定位'))
  assert.ok(visible.includes(NOTE_ID))
  assert.ok(visible.includes(COMMENT_ID))
  assert.ok(visible.includes('评论作者：' + COMMENT_AUTHOR))
  assert.ok(visible.includes('无独立评论链接'))
  assert.ok(visible.includes('评论'))
  assert.equal(visible.includes(LINK_MARK), false)
  assert.equal(visible.includes('xsec_token='), false)

  const drawer = client.LeadDrawer({
    lead,
    packs: [],
    busy: false,
    onClose: () => {},
    onReview: () => {},
  })
  const drawerLinks = linksIn(drawer)
  assert.equal(drawerLinks.length, 1)
  assert.equal(textOf(drawerLinks[0]), '打开父帖')
  assert.equal(drawerLinks[0].props.href, OPENABLE_URL)
  assert.ok(textOf(drawer).includes('评论定位'))
  assert.ok(textOf(drawer).includes('评论作者：' + COMMENT_AUTHOR))
  assert.equal(textOf(drawer).includes('打开原帖'), false)
})

test('review flow and leads table mark comments with parent id instead of 原帖', () => {
  const client = loadClient()
  const lead = commentLead()
  const review = client.ReviewView({
    data: {
      packs: [],
      queue: { queue: [], count: 0 },
      leadsPending: [lead],
      deliveries: { items: [], targets: [] },
      status: { status: { funnel: { pending_review: 1 } } },
    },
    busy: false,
    loading: false,
    act: () => {},
    onOpenLead: () => {},
    scopeKey: 'scope-fix49',
  })
  const reviewText = textOf(review)
  assert.ok(reviewText.includes('评论'))
  assert.ok(reviewText.includes('父帖 ' + NOTE_ID))
  assert.ok(reviewText.includes('作者 ' + COMMENT_AUTHOR))
  assert.equal(reviewText.includes('打开原帖'), false)

  // Compact live library list (6 columns) never renders comments, raw links or 「原帖」 wording;
  // comments stay context-only in the review flow / drawer.
  const leadsView = client.LeadsView({
    data: { packs: [], runs: [], leads: [lead] },
    busy: false,
    loading: false,
    act: () => {},
    onOpenLead: () => {},
    nonce: 0,
    scopeKey: 'scope-fix49',
  })
  const tableText = textOf(leadsView)
  assert.ok(tableText.includes('暂无线索'))
  assert.equal(tableText.includes('打开原帖'), false)
  assert.equal(tableText.includes('评论定位'), false)
  assert.equal(tableText.includes(NOTE_ID), false)
  assert.equal(tableText.includes(COMMENT_ID), false)
  assert.equal(tableText.includes(COMMENT_AUTHOR), false)
  assert.equal(tableText.includes(LINK_MARK), false)
  assert.equal(tableText.includes('xsec_token='), false)
  assert.equal(linksIn(leadsView).length, 0)
  // The library request only asks for the read-only library page, never raw comment payloads.
  const leadRowSource = String(client.LeadsView)
  assert.ok(leadRowSource.includes('leads-include-pending'))
})

test('comment own link, unsafe parent link and fabricated params stay honest', () => {
  const client = loadClient()
  const ownUrl = 'https://example.invalid/comment/SYNTHETIC49-COMMENT-1'
  const own = commentLead({
    lead_code: 'DS-000110',
    source_url: ownUrl,
    parent_source_url: '',
  })
  const ownRow = client.LeadRow({ lead: own, packs: [], busy: false, onReview: () => {} })
  const ownLinks = linksIn(ownRow)
  assert.equal(ownLinks.length, 1)
  assert.equal(textOf(ownLinks[0]), '打开评论链接')
  assert.equal(ownLinks[0].props.href, ownUrl)
  assert.ok(textOf(ownRow).includes('评论定位'))
  assert.ok(!textOf(ownRow).includes('无独立评论链接'))
  assert.ok(!textOf(ownRow).includes('打开原帖'))

  const unsafeParent = commentLead({
    lead_code: 'DS-000111',
    parent_source_url: 'javascript:alert(1)',
  })
  const unsafeRow = client.LeadRow({
    lead: unsafeParent,
    packs: [],
    busy: false,
    onReview: () => {},
  })
  assert.equal(linksIn(unsafeRow).length, 0)
  assert.ok(textOf(unsafeRow).includes('父帖链接不可用'))
  assert.ok(textOf(unsafeRow).includes('无独立评论链接'))
  assert.ok(!textOf(unsafeRow).includes('打开原帖'))

  const both = commentLead({
    lead_code: 'DS-000112',
    source_url: ownUrl,
    parent_source_url: OPENABLE_URL,
  })
  const bothLinks = linksIn(
    client.LeadRow({ lead: both, packs: [], busy: false, onReview: () => {} }),
  )
  assert.equal(bothLinks.length, 2)
  assert.equal(textOf(bothLinks[0]), '打开评论链接')
  assert.equal(bothLinks[0].props.href, ownUrl)
  assert.equal(textOf(bothLinks[1]), '打开父帖')
  assert.equal(bothLinks[1].props.href, OPENABLE_URL)
  for (const link of bothLinks) assert.ok(!link.props.href.includes('comment_id='))
})
