/**
 * Copy the Node half from src/node to lib, byte for byte.
 *
 * There is no bundler and no dependency: a reviewable copy keeps "what runs" the
 * same as "what is in the repository", and the script fails loudly when the two
 * ever drift.
 */

import { mkdir, readFile, readdir, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const root = dirname(here)
const sourceDir = join(root, 'src', 'node')
const targetDir = join(root, 'lib')

async function main() {
  const entries = await readdir(sourceDir, { withFileTypes: true })
  const files = entries.filter((entry) => entry.isFile() && entry.name.endsWith('.js')).map((entry) => entry.name)
  if (!files.length) throw new Error('build: no node sources found')
  await mkdir(targetDir, { recursive: true })
  for (const file of files.sort()) {
    const source = await readFile(join(sourceDir, file), 'utf8')
    if (!source.trim()) throw new Error('build: empty source ' + file)
    await writeFile(join(targetDir, file), source, 'utf8')
  }
  // Read every copy back and compare, so a partial write cannot pass silently.
  for (const file of files) {
    const source = await readFile(join(sourceDir, file), 'utf8')
    const copy = await readFile(join(targetDir, file), 'utf8')
    if (source !== copy) throw new Error('build: copy mismatch for ' + file)
  }
  const expected = ['index.js', 'agent.js', 'ops.js']
  for (const file of expected) {
    if (!files.includes(file)) throw new Error('build: missing node source ' + file)
  }
  process.stdout.write('build: node half in sync (' + expected.join(', ') + ')\n')
}

main().catch((error) => {
  process.stderr.write(String((error && error.message) || error) + '\n')
  process.exitCode = 1
})
