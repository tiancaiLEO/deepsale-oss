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
