/**
 * Wrap the browser plugin body in the host's module-loader shell.
 *
 * The host serves `lib/client.js` for `@deepsale/dsh-plugin/client`. Its loader
 * expects one registration: the package id, and a factory that returns the
 * module exports. The body stays dependency-free and the shell supplies only
 * the host's own `require`, so the panel uses the host React instead of
 * shipping a second copy.
 */

import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = dirname(here)

async function packageId() {
  const manifest = JSON.parse(await readFile(join(root, 'package.json'), 'utf8'))
  if (!manifest.name || typeof manifest.name !== 'string') throw new Error('build-client: package name missing')
  return manifest.name
}

function wrap(id, body) {
  return (
    '/* Built by plugin/scripts/build-client.mjs from plugin/src/client/index.js.\n' +
    ' * Do not edit: run npm run build (or node plugin/scripts/build-client.mjs). */\n' +
    'window.__ModuleLoader__.load({id:' +
    JSON.stringify(id) +
    ',factory:require=>{var module={exports:{}};var exports=module.exports;\n' +
    'Object.defineProperty(exports,Symbol.toStringTag,{value:"Module"});\n' +
    body.trimEnd() +
    '\nreturn module.exports}})\n'
  )
}

async function main() {
  const id = await packageId()
  const body = await readFile(join(root, 'src', 'client', 'index.js'), 'utf8')
  if (!body.trim()) throw new Error('build-client: empty client source')
  for (const banned of ['import ', 'export const', 'export {', 'export default', '<script', 'cdn.', 'unpkg', 'jsdelivr', 'esm.sh']) {
    if (body.includes(banned)) throw new Error('build-client: client source must stay a plain module body: ' + banned.trim())
  }
  if (!body.includes('module.exports')) throw new Error('build-client: client source must assign module.exports')
  const output = wrap(id, body)
  if ((output.match(/__ModuleLoader__\.load\(/g) || []).length !== 1) {
    throw new Error('build-client: expected exactly one module registration')
  }
  await mkdir(join(root, 'lib'), { recursive: true })
  await writeFile(join(root, 'lib', 'client.js'), output, 'utf8')
  process.stdout.write('build-client: ' + id + ' -> lib/client.js\n')
}

main().catch((error) => {
  process.stderr.write(String((error && error.message) || error) + '\n')
  process.exitCode = 1
})
