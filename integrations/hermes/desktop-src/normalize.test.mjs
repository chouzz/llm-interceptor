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

const {
  formatMessageForCopy,
  formatToolCallForCopy,
  formatToolOutput,
  normalizeConversation,
  recoverTruncatedJson
} = mod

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

test('preserves toolName on tool messages, merges Responses output tool calls, and formats copy output', () => {
  const req = {
    body: {
      messages: [
        { role: 'user', content: 'List files' },
        {
          role: 'assistant',
          content: null,
          tool_calls: [
            { id: 'call_1', type: 'function', function: { name: 'terminal', arguments: '{"cmd":"ls"}' } }
          ]
        },
        { role: 'tool', tool_call_id: 'call_1', name: 'terminal', content: 'README.md' }
      ]
    }
  }
  const resp = {
    output: [
      { type: 'reasoning', summary: [{ type: 'summary_text', text: 'Inspecting workspace layout' }] },
      { type: 'message', role: 'assistant', content: [{ type: 'output_text', text: 'Checking package' }] },
      { type: 'function_call', call_id: 'call_2', name: 'read_file', arguments: '{"path":"README.md"}' }
    ]
  }

  const conv = normalizeConversation(req, resp)
  assert.equal(conv.messages.length, 4)
  assert.equal(conv.messages[2].toolName, 'terminal')

  const assistantOnlyTool = conv.messages[1]
  assert.equal(assistantOnlyTool.text, '')
  assert.equal(assistantOnlyTool.toolCalls?.length, 1)
  const tcCopy = formatToolCallForCopy(assistantOnlyTool.toolCalls[0])
  assert.match(tcCopy, /\[Tool Call: terminal \(call_1\)\]/)
  assert.match(tcCopy, /"cmd": "ls"/)

  const bubbleCopy = formatMessageForCopy(assistantOnlyTool)
  assert.equal(bubbleCopy, tcCopy)

  const responseMsg = conv.messages[3]
  assert.equal(responseMsg.source, 'response')
  assert.equal(responseMsg.thinking, 'Inspecting workspace layout')
  assert.equal(responseMsg.text, 'Checking package')
  assert.equal(responseMsg.toolCalls?.[0].name, 'read_file')
  assert.match(formatMessageForCopy(responseMsg), /Checking package/)
  assert.match(formatMessageForCopy(responseMsg), /\[Tool Call: read_file \(call_2\)\]/)
})

test('marks responseTruncated and responsePreviewRecovered when response preview is partial', () => {
  const req = { body: { messages: [{ role: 'user', content: 'Summarize' }] } }
  const resp = {
    _truncated: true,
    original_type: 'dict',
    preview: '{"model": "m1", "assistant_message": {"role": "assistant", "content": "Partial reply cut mid-way'
  }

  const conv = normalizeConversation(req, resp)
  assert.equal(conv.truncated, true)
  assert.equal(conv.messagesTruncated, false)
  assert.equal(conv.responseTruncated, true)
  assert.equal(conv.responsePreviewRecovered, true)
  assert.equal(conv.messages.length, 2)
  assert.equal(conv.messages[1].source, 'response')
  assert.match(conv.messages[1].text, /Partial reply cut mid-way/)
})

test('formatToolOutput pretty-prints valid JSON object/array strings and preserves non-JSON text', () => {
  assert.equal(
    formatToolOutput('{"ok":true,"items":[1,2]}'),
    '{\n  "ok": true,\n  "items": [\n    1,\n    2\n  ]\n}'
  )
  assert.equal(formatToolOutput('  [{"id":"a"}]  '), '[\n  {\n    "id": "a"\n  }\n]')
  assert.equal(
    formatToolOutput('{"id":9007199254740993,"value":1e400,"empty":{},"arr":[]}'),
    '{\n  "id": 9007199254740993,\n  "value": 1e400,\n  "empty": {},\n  "arr": []\n}'
  )
  assert.equal(formatToolOutput('[2026-12-04] plain log line'), '[2026-12-04] plain log line')
  assert.equal(formatToolOutput('{"truncated": '), '{"truncated": ')
  assert.equal(formatToolOutput('123'), '123')

  const toolCopy = formatMessageForCopy({
    role: 'tool',
    text: '{"status":"ok"}',
    source: 'request'
  })
  assert.equal(toolCopy, '{\n  "status": "ok"\n}')

  const resultCopy = formatMessageForCopy({
    role: 'user',
    text: '',
    toolResults: [{ toolUseId: 'tu_1', content: '{"rows":[1]}' }],
    source: 'request'
  })
  assert.equal(resultCopy, '[Tool Result: tu_1]\n{\n  "rows": [\n    1\n  ]\n}')
})
