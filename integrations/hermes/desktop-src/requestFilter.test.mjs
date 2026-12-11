import assert from 'node:assert/strict'
import { test } from 'node:test'
import esbuild from 'esbuild'

const compiled = esbuild.buildSync({
  entryPoints: ['./requestFilter.ts'],
  bundle: true,
  format: 'esm',
  platform: 'neutral',
  write: false
})

const mod = await import(
  `data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString('base64')}`
)

const { parseRequestFilter, reconcileRequestFilter, toToolFilterValue } = mod

test('toToolFilterValue and parseRequestFilter round-trip tool and status filters', () => {
  assert.deepEqual(parseRequestFilter('all'), {})
  assert.deepEqual(parseRequestFilter('ok'), { status: 'ok' })
  assert.deepEqual(parseRequestFilter('error'), { status: 'error' })

  const toolFilter = toToolFilterValue('read_file')
  assert.equal(toolFilter, 'tool:read_file')
  assert.deepEqual(parseRequestFilter(toolFilter), { toolName: 'read_file' })

  // Even a tool literally named "error" or "all" does not collide with status values
  assert.deepEqual(parseRequestFilter(toToolFilterValue('error')), { toolName: 'error' })
  assert.deepEqual(parseRequestFilter(toToolFilterValue('all')), { toolName: 'all' })
})

test('reconcileRequestFilter keeps valid filters and resets missing tools to all', () => {
  const counts = [
    { name: 'read_file', count: 3 },
    { name: 'terminal', count: 1 }
  ]
  assert.equal(reconcileRequestFilter('all', counts), 'all')
  assert.equal(reconcileRequestFilter('ok', counts), 'ok')
  assert.equal(reconcileRequestFilter('error', counts), 'error')
  assert.equal(reconcileRequestFilter('tool:read_file', counts), 'tool:read_file')
  assert.equal(reconcileRequestFilter('tool:missing_tool', counts), 'all')
})
