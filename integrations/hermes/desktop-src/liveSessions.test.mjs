import assert from 'node:assert/strict'
import { test } from 'node:test'
import esbuild from 'esbuild'

const compiled = esbuild.buildSync({
  entryPoints: ['./liveSessions.ts'],
  bundle: true,
  format: 'esm',
  platform: 'neutral',
  write: false
})

const mod = await import(
  `data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString('base64')}`
)

const { mergeLiveSessions, normalizeActiveSessionList, resolveLiveStatusMap } = mod

test('normalizeActiveSessionList parses valid entries and ignores invalid payloads', () => {
  assert.deepEqual(normalizeActiveSessionList(null), [])
  assert.deepEqual(normalizeActiveSessionList({ sessions: 'bad' }), [])

  const parsed = normalizeActiveSessionList({
    sessions: [
      null,
      {},
      {
        id: 'rt-1',
        session_key: 'sess-1',
        status: 'working',
        title: 'Debug CI',
        model: 'claude-sonnet-4-6',
        last_active: 1700000100,
        started_at: 1700000000
      },
      {
        id: 'rt-2',
        session_key: 'sess-2',
        status: 'unknown_status'
      }
    ]
  })
  assert.equal(parsed.length, 2)
  assert.deepEqual(parsed[0], {
    id: 'rt-1',
    sessionKey: 'sess-1',
    status: 'working',
    title: 'Debug CI',
    model: 'claude-sonnet-4-6',
    lastActive: 1700000100,
    startedAt: 1700000000
  })
  assert.equal(parsed[1].status, 'idle')
})

test('resolveLiveStatusMap merges busyBySession while preserving waiting priority', () => {
  const live = normalizeActiveSessionList({
    sessions: [
      { id: 'rt-1', session_key: 'sess-1', status: 'idle' },
      { id: 'rt-2', session_key: 'sess-2', status: 'waiting' },
      { id: 'rt-3', session_key: 'sess-3', status: 'starting' }
    ]
  })
  const map = resolveLiveStatusMap(live, { 'rt-1': true, 'rt-2': true, 'rt-3': false })
  assert.deepEqual(map, {
    'sess-1': 'working',
    'sess-2': 'waiting',
    'sess-3': 'starting'
  })
})

test('mergeLiveSessions prepends active non-idle sessions not yet flushed to SQLite', () => {
  const dbSessions = [
    {
      session_id: 'sess-existing',
      title: 'Existing session',
      platform: 'desktop',
      models: ['m1'],
      request_count: 3,
      error_count: 0,
      input_tokens: 100,
      output_tokens: 50,
      first_at: 100,
      last_at: 200
    }
  ]
  const live = normalizeActiveSessionList({
    sessions: [
      { id: 'rt-existing', session_key: 'sess-existing', status: 'working', last_active: 250 },
      {
        id: 'rt-new',
        session_key: 'sess-new',
        status: 'working',
        title: 'Brand new prompt',
        model: 'gpt-5',
        last_active: 300,
        started_at: 295
      },
      { id: 'rt-idle-draft', session_key: 'sess-idle-draft', status: 'idle', last_active: 400 }
    ]
  })
  const statusMap = resolveLiveStatusMap(live, {})
  const merged = mergeLiveSessions(dbSessions, live, statusMap)

  assert.equal(merged.length, 2)
  assert.equal(merged[0].session_id, 'sess-new')
  assert.equal(merged[0].title, 'Brand new prompt')
  assert.equal(merged[0].request_count, null)
  assert.equal(merged[0].input_tokens, null)
  assert.equal(merged[0].output_tokens, null)
  assert.deepEqual(merged[0].models, ['gpt-5'])
  assert.equal(merged[1].session_id, 'sess-existing')
})
