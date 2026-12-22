/**
 * Offline regression for the DSH main-slot scroll bug.
 *
 * The host renders plugins inside a height-constrained flex column under an
 * overflow-hidden grid column, so the plugin root must be the bounded vertical
 * scroller for every view's full content. No DOM or external package is used.
 */

import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = dirname(dirname(dirname(fileURLToPath(import.meta.url))))
const sourceCode = readFileSync(join(root, 'plugin', 'src', 'client', 'index.js'), 'utf8').replace(/\r\n?/g, '\n')
const builtCode = readFileSync(join(root, 'plugin', 'lib', 'client.js'), 'utf8').replace(/\r\n?/g, '\n')

function declarationsOf(css, selector) {
  const escaped = selector.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const match = css.match(new RegExp(escaped + '\\s*\\{([^}]*)\\}'))
  assert.ok(match, 'missing CSS rule: ' + selector)
  const declarations = {}
  for (const item of match[1].split(';')) {
    const index = item.indexOf(':')
    if (index < 0) continue
    declarations[item.slice(0, index).trim()] = item.slice(index + 1).trim()
  }
  return declarations
}

test('DeepSale root is a bounded vertical scroll container in the host main panel', () => {
  assert.ok(builtCode.includes(sourceCode.trim()), 'built client must be regenerated from source')
  for (const [label, code] of [['source', sourceCode], ['built', builtCode]]) {
    const style = declarationsOf(code, '#deepsale-oss-root')
    assert.equal(style.display, 'flex', label)
    assert.equal(style['flex-direction'], 'column', label)
    assert.equal(style.flex, '1 1 auto', label)
    assert.equal(style.height, '100%', label)
    assert.equal(style['max-height'], '100%', label)
    assert.equal(style['min-height'], '0', label)
    assert.equal(style['overflow-y'], 'auto', label)
    assert.equal(style['overflow-x'], 'hidden', label)
    assert.equal(style['overscroll-behavior'], 'contain', label)
    assert.notEqual(style.overflow, 'hidden', label)
    const childRule = declarationsOf(code, '#deepsale-oss-root > *')
    assert.equal(childRule['flex-shrink'], '0', label)
  }
})
