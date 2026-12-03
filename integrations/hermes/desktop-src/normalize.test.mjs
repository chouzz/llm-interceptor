import assert from 'node:assert/strict'
import { test } from 'node:test'
import esbuild from 'esbuild'

const compiled = esbuild.buildSync({
  entryPoints: ['./normalize.ts'],
  bundle: true,
  format: 'esm',
  platform: 'neutral',
  write: false
})

const mod = await import(
  `data:text/javascript;base64,${Buffer.from(compiled.outputFiles[0].text).toString('base64')}`
)

const { normalizeConversation, recoverTruncatedJson } = mod

test('recoverTruncatedJson repairs string values, unicode escapes, keys, colons, primitives, and arrays', () => {
  const cases = [
    // Cut mid-string value inside system prompt
    '{"method": "POST", "body": {"model": "GLM-5.3", "messages": [{"role": "system", "content": "# Hermes Agent Persona\\n\\n你是一',
    // Cut mid-unicode escape \u4e
    '{"method": "POST", "body": {"messages": [{"role": "user", "content": "hi\\u4e',
    // Cut mid-backslash at EOF
    '{"method": "POST", "body": {"messages": [{"role": "user", "content": "path\\\\',
    // Cut mid-object key
    '{"method": "POST", "body": {"messages": [{"role": "system", "content": "sys"}], "too',
    // Cut right after colon / mid-boolean / mid-number
    '{"method": "POST", "body": {"messages": [{"role": "system", "content": "sys"}], "stream": tr',
    '{"method": "POST", "body": {"messages": [{"role": "system", "content": "sys"}], "temperature": 0.',
    '{"method": "POST", "body": {"messages": [{"role": "system", "content": "sys"}], "tools": ',
    // Cut inside tools array after first tool
    '{"method": "POST", "body": {"messages": [{"role": "system", "content": "sys"}], "tools": [{"type": "function", "function": {"name": "read_file", "description": "Read"}}], "extra": ['
  ]

  for (const input of cases) {
    const recovered = recoverTruncatedJson(input)
    assert.ok(recovered && typeof recovered === 'object', `failed to recover: ${input}`)
    assert.ok(recovered.body && Array.isArray(recovered.body.messages), `missing messages: ${input}`)
  }

  const midTools = recoverTruncatedJson(cases[cases.length - 1])
  assert.equal(midTools.body.tools.length, 1)
  assert.equal(midTools.body.tools[0].function.name, 'read_file')
})

test('normalizeConversation recovers partial preview when _truncated is true', () => {
  const req = {
    _truncated: true,
    original_type: 'dict',
    preview:
      '{"method": "POST", "body": {"model": "GLM-5.3", "messages": [{"role": "system", "content": "# Hermes Agent Persona\\n\\n你是一'
  }
  const conv = normalizeConversation(req, null)
  assert.equal(conv.truncated, true)
  assert.equal(conv.previewRecovered, true)
  assert.equal(conv.systemTruncated, true)
  assert.match(conv.systemPrompt ?? '', /Hermes Agent Persona/)
})

test('normalizeConversation prefers _hermes_observer untruncated passthroughs over truncated preview', () => {
  const fullSystem = 'Full untruncated system prompt ' + 'X'.repeat(2000)
  const req = {
    _truncated: true,
    original_type: 'dict',
    preview: '{"method": "POST", "body": {"messages": [{"role": "system", "content": "cut..."}]}',
    _hermes_observer: {
      system_prompt: fullSystem,
      messages: [
        { role: 'system', content: fullSystem },
        { role: 'user', content: 'Actual full user prompt' }
      ]
    }
  }
  const resp = {
    _truncated: true,
    _hermes_observer_assistant: {
      role: 'assistant',
      content: 'Actual full assistant answer'
    }
  }

  const conv = normalizeConversation(req, resp)
  assert.equal(conv.truncated, true)
  assert.equal(conv.systemTruncated, false)
  assert.equal(conv.messagesTruncated, false)
  assert.equal(conv.toolsTruncated, true)
  assert.equal(conv.systemPrompt, fullSystem)
  assert.equal(conv.messages.length, 2)
  assert.equal(conv.messages[0].text, 'Actual full user prompt')
  assert.equal(conv.messages[1].text, 'Actual full assistant answer')
})
