export interface NormalizedToolCall {
  id?: string
  name: string
  args: unknown
}

export interface NormalizedToolResult {
  toolUseId?: string
  content: string
  isError?: boolean
}

export interface NormalizedMessage {
  role: 'system' | 'developer' | 'user' | 'assistant' | 'tool'
  text: string
  thinking?: string
  toolCalls?: NormalizedToolCall[]
  toolResults?: NormalizedToolResult[]
  toolCallId?: string
  toolName?: string
  source: 'request' | 'response'
}

export interface NormalizedTool {
  name: string
  description?: string
  parameters?: unknown
}

export interface NormalizedConversation {
  recognized: boolean
  truncated: boolean
  previewRecovered: boolean
  systemTruncated: boolean
  messagesTruncated: boolean
  responseTruncated: boolean
  responsePreviewRecovered: boolean
  toolsTruncated: boolean
  systemPrompt: string | null
  messages: NormalizedMessage[]
  tools: NormalizedTool[]
  toolCount: number
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function stringifyContent(value: unknown): string {
  if (typeof value === 'string') return value
  if (value == null) return ''
  try {
    return JSON.stringify(value, null, 2)
  } catch {
    return String(value)
  }
}

function safeParseJson(raw: unknown): unknown {
  if (typeof raw !== 'string') return raw
  try {
    return JSON.parse(raw)
  } catch {
    return raw
  }
}

function stripTrailingBrokenEscape(strPrefix: string): string {
  // Remove trailing odd number of backslashes (incomplete escape sequence at EOF)
  let backslashes = 0
  for (let i = strPrefix.length - 1; i >= 0 && strPrefix[i] === '\\'; i--) {
    backslashes++
  }
  let out = backslashes % 2 === 1 ? strPrefix.slice(0, -1) : strPrefix
  // Remove incomplete \uXXXX at EOF (e.g. \u, \u4, \u4e, \u4e2) when unescaped
  const uMatch = out.match(/\\u[0-9a-fA-F]{0,3}$/)
  if (uMatch && uMatch.index !== undefined) {
    let prevBs = 0
    for (let i = uMatch.index - 1; i >= 0 && out[i] === '\\'; i--) {
      prevBs++
    }
    if (prevBs % 2 === 0) {
      out = out.slice(0, uMatch.index)
    }
  }
  return out
}

interface JsonFrame {
  kind: '{' | '['
  stage: 'key_or_end' | 'key' | 'colon' | 'value_or_end' | 'value' | 'comma_or_end'
  lastContainerEdge: number
}

export function recoverTruncatedJson(preview: string): unknown | null {
  const trimmedStart = preview.trimStart()
  if (!trimmedStart || (trimmedStart[0] !== '{' && trimmedStart[0] !== '[')) {
    return null
  }
  try {
    return JSON.parse(trimmedStart)
  } catch {
    // Continue to truncated-JSON repair below
  }

  const stack: JsonFrame[] = []
  let i = 0
  const n = trimmedStart.length
  let inString = false
  let escaped = false
  let strStart = -1

  const markValueDone = (posAfter: number) => {
    const top = stack[stack.length - 1]
    if (top) {
      top.stage = 'comma_or_end'
      top.lastContainerEdge = posAfter
    }
  }

  while (i < n) {
    const ch = trimmedStart[i]
    if (inString) {
      if (escaped) {
        escaped = false
        i++
        continue
      }
      if (ch === '\\') {
        escaped = true
        i++
        continue
      }
      if (ch === '"') {
        inString = false
        const top = stack[stack.length - 1]
        if (top && (top.stage === 'key_or_end' || top.stage === 'key')) {
          top.stage = 'colon'
        } else {
          markValueDone(i + 1)
        }
      }
      i++
      continue
    }

    if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') {
      i++
      continue
    }

    if (ch === '"') {
      inString = true
      strStart = i
      i++
      continue
    }

    if (ch === '{') {
      stack.push({ kind: '{', stage: 'key_or_end', lastContainerEdge: i + 1 })
      i++
      continue
    }

    if (ch === '[') {
      stack.push({ kind: '[', stage: 'value_or_end', lastContainerEdge: i + 1 })
      i++
      continue
    }

    if (ch === '}' || ch === ']') {
      stack.pop()
      markValueDone(i + 1)
      i++
      continue
    }

    if (ch === ':') {
      const top = stack[stack.length - 1]
      if (top && top.kind === '{') {
        top.stage = 'value'
      }
      i++
      continue
    }

    if (ch === ',') {
      const top = stack[stack.length - 1]
      if (top) {
        top.stage = top.kind === '{' ? 'key' : 'value'
        top.lastContainerEdge = i
      }
      i++
      continue
    }

    // Primitive token (number, true, false, null)
    const primStart = i
    while (i < n && !' \t\n\r,]}:{}'.includes(trimmedStart[i])) {
      i++
    }
    if (i < n) {
      markValueDone(i)
    } else {
      // Ended mid-primitive at EOF
      const rawPrim = trimmedStart.slice(primStart)
      const isCompleteNumber = /^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$/.test(rawPrim)
      const isCompleteKeyword = rawPrim === 'true' || rawPrim === 'false' || rawPrim === 'null'
      const prefix = trimmedStart.slice(0, primStart)
      let repaired = isCompleteNumber || isCompleteKeyword ? trimmedStart : `${prefix}null`
      for (let sIdx = stack.length - 1; sIdx >= 0; sIdx--) {
        repaired += stack[sIdx].kind === '{' ? '}' : ']'
      }
      try {
        return JSON.parse(repaired)
      } catch {
        return null
      }
    }
  }

  let out = trimmedStart
  const top = stack[stack.length - 1]

  if (inString) {
    if (top && (top.stage === 'key_or_end' || top.stage === 'key')) {
      // Cut inside an object key: drop the partial key (and comma before it if present)
      out = trimmedStart.slice(0, Math.min(strStart, top.lastContainerEdge))
      if (out.endsWith(',')) out = out.slice(0, -1)
    } else {
      out = stripTrailingBrokenEscape(trimmedStart) + '"'
    }
  } else if (top) {
    if (top.stage === 'colon') {
      out += ': null'
    } else if (top.stage === 'value') {
      if (top.kind === '{') {
        out += 'null'
      } else {
        out = trimmedStart.slice(0, top.lastContainerEdge)
      }
    } else if (top.stage === 'key') {
      out = trimmedStart.slice(0, top.lastContainerEdge)
    }
  }

  for (let sIdx = stack.length - 1; sIdx >= 0; sIdx--) {
    out += stack[sIdx].kind === '{' ? '}' : ']'
  }

  try {
    return JSON.parse(out)
  } catch {
    return null
  }
}

function extractBody(requestJson: unknown): {
  body: Record<string, unknown> | null
  truncated: boolean
  previewRecovered: boolean
} {
  if (!isRecord(requestJson)) return { body: null, truncated: false, previewRecovered: false }

  const unwrapTruncated = (
    node: Record<string, unknown>
  ): { body: Record<string, unknown> | null; previewRecovered: boolean } => {
    if (typeof node.preview === 'string') {
      const recovered = recoverTruncatedJson(node.preview)
      if (isRecord(recovered)) {
        if (isRecord(recovered.body)) {
          return { body: recovered.body, previewRecovered: true }
        }
        return { body: recovered, previewRecovered: true }
      }
    }
    return { body: null, previewRecovered: false }
  }

  if (requestJson._truncated === true) {
    return { truncated: true, ...unwrapTruncated(requestJson) }
  }
  if (isRecord(requestJson.body)) {
    if (requestJson.body._truncated === true) {
      return { truncated: true, ...unwrapTruncated(requestJson.body) }
    }
    return { body: requestJson.body, truncated: false, previewRecovered: false }
  }
  return { body: requestJson, truncated: false, previewRecovered: false }
}

function parseContentBlocks(rawContent: unknown): {
  text: string
  thinking: string
  toolCalls: NormalizedToolCall[]
  toolResults: NormalizedToolResult[]
} {
  if (typeof rawContent === 'string') {
    return { text: rawContent, thinking: '', toolCalls: [], toolResults: [] }
  }
  if (!Array.isArray(rawContent)) {
    return { text: stringifyContent(rawContent), thinking: '', toolCalls: [], toolResults: [] }
  }

  const textParts: string[] = []
  const thinkingParts: string[] = []
  const toolCalls: NormalizedToolCall[] = []
  const toolResults: NormalizedToolResult[] = []

  for (const part of rawContent) {
    if (typeof part === 'string') {
      textParts.push(part)
      continue
    }
    if (!isRecord(part)) continue
    const type = typeof part.type === 'string' ? part.type : ''
    if (type === 'text' || type === 'input_text' || type === 'output_text') {
      if (typeof part.text === 'string') textParts.push(part.text)
    } else if (type === 'thinking' && typeof part.thinking === 'string') {
      thinkingParts.push(part.thinking)
    } else if (type === 'tool_use') {
      toolCalls.push({
        id: typeof part.id === 'string' ? part.id : undefined,
        name: typeof part.name === 'string' ? part.name : 'tool',
        args: part.input ?? {}
      })
    } else if (type === 'tool_result') {
      toolResults.push({
        toolUseId: typeof part.tool_use_id === 'string' ? part.tool_use_id : undefined,
        content: stringifyContent(part.content),
        isError: Boolean(part.is_error)
      })
    } else if (type === 'image_url' || type === 'image') {
      textParts.push('[image]')
    } else if (typeof part.text === 'string') {
      textParts.push(part.text)
    } else {
      textParts.push(stringifyContent(part))
    }
  }

  return {
    text: textParts.join('\n').trim(),
    thinking: thinkingParts.join('\n\n').trim(),
    toolCalls,
    toolResults
  }
}

function parseOpenAiToolCalls(rawToolCalls: unknown): NormalizedToolCall[] {
  if (!Array.isArray(rawToolCalls)) return []
  const out: NormalizedToolCall[] = []
  for (const tc of rawToolCalls) {
    if (!isRecord(tc)) continue
    const fn = isRecord(tc.function) ? tc.function : null
    const name =
      (fn && typeof fn.name === 'string' && fn.name) ||
      (typeof tc.name === 'string' ? tc.name : 'tool')
    const rawArgs = fn ? fn.arguments : tc.arguments ?? tc.input
    out.push({
      id: typeof tc.id === 'string' ? tc.id : undefined,
      name,
      args: safeParseJson(rawArgs)
    })
  }
  return out
}

function normalizeWireMessage(raw: unknown, source: 'request' | 'response'): NormalizedMessage | null {
  if (!isRecord(raw)) return null
  const itemType = typeof raw.type === 'string' ? raw.type : ''

  // Responses API items inside input/output arrays
  if (itemType === 'function_call') {
    return {
      role: 'assistant',
      text: '',
      toolCalls: [
        {
          id: typeof raw.call_id === 'string' ? raw.call_id : undefined,
          name: typeof raw.name === 'string' ? raw.name : 'tool',
          args: safeParseJson(raw.arguments)
        }
      ],
      source
    }
  }
  if (itemType === 'function_call_output') {
    return {
      role: 'tool',
      text: stringifyContent(raw.output),
      toolCallId: typeof raw.call_id === 'string' ? raw.call_id : undefined,
      toolName: typeof raw.name === 'string' && raw.name ? raw.name : undefined,
      source
    }
  }
  if (itemType === 'reasoning') {
    const summaryParts: string[] = []
    if (Array.isArray(raw.summary)) {
      for (const entry of raw.summary) {
        if (typeof entry === 'string' && entry.trim()) {
          summaryParts.push(entry.trim())
        } else if (isRecord(entry) && typeof entry.text === 'string' && entry.text.trim()) {
          summaryParts.push(entry.text.trim())
        }
      }
    } else if (typeof raw.summary === 'string' && raw.summary.trim()) {
      summaryParts.push(raw.summary.trim())
    }
    const contentBlocks = parseContentBlocks(raw.content)
    const thinking =
      summaryParts.join('\n\n').trim() ||
      contentBlocks.thinking ||
      contentBlocks.text ||
      (typeof raw.text === 'string' ? raw.text.trim() : '')
    if (!thinking) return null
    return {
      role: 'assistant',
      text: '',
      thinking,
      source
    }
  }

  const rawRole = typeof raw.role === 'string' ? raw.role : itemType === 'message' ? 'assistant' : ''
  if (!rawRole) return null
  const role = (
    rawRole === 'system' ||
    rawRole === 'developer' ||
    rawRole === 'user' ||
    rawRole === 'assistant' ||
    rawRole === 'tool'
      ? rawRole
      : 'assistant'
  ) as NormalizedMessage['role']

  const blocks = parseContentBlocks(raw.content)
  const openAiCalls = parseOpenAiToolCalls(raw.tool_calls)
  const toolCalls = [...blocks.toolCalls, ...openAiCalls]
  const thinking =
    blocks.thinking ||
    (typeof raw.reasoning_content === 'string' ? raw.reasoning_content : '') ||
    (typeof raw.reasoning === 'string' ? raw.reasoning : '')

  return {
    role,
    text: blocks.text,
    thinking: thinking || undefined,
    toolCalls: toolCalls.length > 0 ? toolCalls : undefined,
    toolResults: blocks.toolResults.length > 0 ? blocks.toolResults : undefined,
    toolCallId: typeof raw.tool_call_id === 'string' ? raw.tool_call_id : undefined,
    toolName: typeof raw.name === 'string' && raw.name ? raw.name : undefined,
    source
  }
}

export function formatToolCallArgs(args: unknown): string {
  if (typeof args === 'string') return args
  try {
    return JSON.stringify(args ?? {}, null, 2)
  } catch {
    return String(args)
  }
}

/** Format already-validated JSON with 2-space indentation while preserving exact number tokens. */
function prettyPrintValidJson(trimmed: string): string {
  let out = ''
  let indent = 0
  let i = 0
  const n = trimmed.length

  while (i < n) {
    const ch = trimmed[i]
    if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') {
      i++
      continue
    }
    if (ch === '"') {
      const start = i++
      while (i < n) {
        if (trimmed[i] === '\\') {
          i += 2
        } else if (trimmed[i] === '"') {
          i++
          break
        } else {
          i++
        }
      }
      out += trimmed.slice(start, i)
      continue
    }
    if (ch === '{' || ch === '[') {
      let j = i + 1
      while (
        j < n &&
        (trimmed[j] === ' ' || trimmed[j] === '\t' || trimmed[j] === '\n' || trimmed[j] === '\r')
      ) {
        j++
      }
      const closer = ch === '{' ? '}' : ']'
      if (j < n && trimmed[j] === closer) {
        out += ch + closer
        i = j + 1
      } else {
        indent++
        out += `${ch}\n${'  '.repeat(indent)}`
        i++
      }
      continue
    }
    if (ch === '}' || ch === ']') {
      indent = Math.max(0, indent - 1)
      out += `\n${'  '.repeat(indent)}${ch}`
      i++
      continue
    }
    if (ch === ':') {
      out += ': '
      i++
      continue
    }
    if (ch === ',') {
      out += `,\n${'  '.repeat(indent)}`
      i++
      continue
    }
    const start = i
    while (i < n && !' \t\n\r{}[],:"'.includes(trimmed[i])) {
      i++
    }
    out += trimmed.slice(start, i)
  }

  return out
}

/** Pretty-print tool output when it is a valid JSON object/array string; leave plain text untouched. */
export function formatToolOutput(content: string): string {
  const trimmed = content.trim()
  if (!trimmed || (trimmed[0] !== '{' && trimmed[0] !== '[')) {
    return content
  }
  try {
    const parsed = JSON.parse(trimmed)
    if (parsed !== null && typeof parsed === 'object') {
      return prettyPrintValidJson(trimmed)
    }
  } catch {
    // Non-JSON text (e.g. timestamped logs or truncated preview) -> return verbatim
  }
  return content
}

export function formatToolCallForCopy(tc: NormalizedToolCall): string {
  const header = tc.id ? `[Tool Call: ${tc.name} (${tc.id})]` : `[Tool Call: ${tc.name}]`
  return `${header}\n${formatToolCallArgs(tc.args)}`
}

export function formatMessageForCopy(msg: NormalizedMessage): string {
  const sections: string[] = []
  if (msg.text.trim()) {
    sections.push(msg.role === 'tool' ? formatToolOutput(msg.text) : msg.text)
  }
  if (msg.toolCalls && msg.toolCalls.length > 0) {
    sections.push(msg.toolCalls.map(formatToolCallForCopy).join('\n\n'))
  }
  if (msg.toolResults && msg.toolResults.length > 0) {
    sections.push(
      msg.toolResults
        .map(tr => {
          const label = tr.toolUseId ? `[Tool Result: ${tr.toolUseId}]` : '[Tool Result]'
          return `${label}\n${formatToolOutput(tr.content)}`
        })
        .join('\n\n')
    )
  }
  if (sections.length === 0 && msg.thinking?.trim()) {
    sections.push(msg.thinking)
  }
  return sections.join('\n\n')
}

function extractResponseInfo(responseJson: unknown): {
  message: NormalizedMessage | null
  responseTruncated: boolean
  responsePreviewRecovered: boolean
} {
  if (!isRecord(responseJson)) {
    return { message: null, responseTruncated: false, responsePreviewRecovered: false }
  }
  if (isRecord(responseJson._hermes_observer_assistant)) {
    return {
      message: normalizeWireMessage(
        { role: 'assistant', ...responseJson._hermes_observer_assistant },
        'response'
      ),
      responseTruncated: false,
      responsePreviewRecovered: false
    }
  }
  if (responseJson._truncated === true) {
    if (typeof responseJson.preview === 'string') {
      const recovered = recoverTruncatedJson(responseJson.preview)
      if (isRecord(recovered)) {
        const inner = extractResponseInfo(recovered)
        return {
          message: inner.message,
          responseTruncated: true,
          responsePreviewRecovered: inner.message !== null
        }
      }
    }
    return { message: null, responseTruncated: true, responsePreviewRecovered: false }
  }
  if (isRecord(responseJson.assistant_message)) {
    return {
      message: normalizeWireMessage(
        { role: 'assistant', ...responseJson.assistant_message },
        'response'
      ),
      responseTruncated: false,
      responsePreviewRecovered: false
    }
  }
  if (Array.isArray(responseJson.choices) && isRecord(responseJson.choices[0])) {
    const msg = responseJson.choices[0].message
    if (isRecord(msg)) {
      return {
        message: normalizeWireMessage(msg, 'response'),
        responseTruncated: false,
        responsePreviewRecovered: false
      }
    }
  }
  if (Array.isArray(responseJson.content)) {
    return {
      message: normalizeWireMessage({ role: 'assistant', content: responseJson.content }, 'response'),
      responseTruncated: false,
      responsePreviewRecovered: false
    }
  }
  if (Array.isArray(responseJson.output)) {
    const texts: string[] = []
    const thinkingParts: string[] = []
    const toolCalls: NormalizedToolCall[] = []
    let recognized = false
    for (const item of responseJson.output) {
      const msg = normalizeWireMessage(item, 'response')
      if (!msg) continue
      recognized = true
      if (msg.text) texts.push(msg.text)
      if (msg.thinking) thinkingParts.push(msg.thinking)
      if (msg.toolCalls) toolCalls.push(...msg.toolCalls)
    }
    if (recognized) {
      return {
        message: {
          role: 'assistant',
          text: texts.join('\n').trim(),
          thinking: thinkingParts.join('\n\n').trim() || undefined,
          toolCalls: toolCalls.length > 0 ? toolCalls : undefined,
          source: 'response'
        },
        responseTruncated: false,
        responsePreviewRecovered: false
      }
    }
  }
  return { message: null, responseTruncated: false, responsePreviewRecovered: false }
}

function extractTools(rawTools: unknown): NormalizedTool[] {
  if (!Array.isArray(rawTools)) return []
  const out: NormalizedTool[] = []
  for (const item of rawTools) {
    if (!isRecord(item)) continue
    if (isRecord(item.function)) {
      const fn = item.function
      out.push({
        name: typeof fn.name === 'string' && fn.name ? fn.name : 'tool',
        description: typeof fn.description === 'string' ? fn.description : undefined,
        parameters: fn.parameters
      })
      continue
    }
    const name = typeof item.name === 'string' && item.name ? item.name : typeof item.type === 'string' ? item.type : 'tool'
    const description = typeof item.description === 'string' ? item.description : undefined
    const parameters = item.input_schema ?? item.parameters
    out.push({ name, description, parameters })
  }
  return out
}

export function normalizeConversation(
  requestJson: unknown,
  responseJson: unknown
): NormalizedConversation {
  const { body, truncated, previewRecovered } = extractBody(requestJson)
  const observer =
    isRecord(requestJson) && isRecord(requestJson._hermes_observer)
      ? requestJson._hermes_observer
      : null

  let observerSystem: string | null = null
  if (observer) {
    if (typeof observer.system_prompt === 'string') {
      observerSystem = observer.system_prompt
    } else if (Array.isArray(observer.system_prompt)) {
      observerSystem = parseContentBlocks(observer.system_prompt).text || null
    }
  }
  const observerMessages = observer && Array.isArray(observer.messages) ? observer.messages : null

  const respInfo = extractResponseInfo(responseJson)

  if (!body && !observerSystem && !observerMessages) {
    return {
      recognized: Boolean(respInfo.message),
      truncated: truncated || respInfo.responseTruncated,
      previewRecovered: previewRecovered || respInfo.responsePreviewRecovered,
      systemTruncated: truncated,
      messagesTruncated: truncated,
      responseTruncated: respInfo.responseTruncated,
      responsePreviewRecovered: respInfo.responsePreviewRecovered,
      toolsTruncated: truncated,
      systemPrompt: null,
      messages: respInfo.message ? [respInfo.message] : [],
      tools: [],
      toolCount: 0
    }
  }

  let systemPrompt: string | null = observerSystem
  if (!systemPrompt && body) {
    if (typeof body.system === 'string') {
      systemPrompt = body.system
    } else if (Array.isArray(body.system)) {
      systemPrompt = parseContentBlocks(body.system).text || null
    } else if (typeof body.instructions === 'string') {
      systemPrompt = body.instructions
    }
  }

  const rawMessages = observerMessages
    ? observerMessages
    : body
      ? Array.isArray(body.messages)
        ? body.messages
        : Array.isArray(body.input)
          ? body.input
          : typeof body.input === 'string'
            ? [{ role: 'user', content: body.input }]
            : null
      : null

  const normalized: NormalizedMessage[] = []
  let recognized = false

  if (rawMessages) {
    recognized = true
    for (const item of rawMessages) {
      const msg = normalizeWireMessage(item, 'request')
      if (!msg) continue
      if (msg.role === 'system' && msg.text) {
        if (!systemPrompt) systemPrompt = msg.text
        continue
      }
      normalized.push(msg)
    }
  }

  if (respInfo.message) {
    recognized = true
    normalized.push(respInfo.message)
  }

  const tools = body ? extractTools(body.tools) : []

  return {
    recognized,
    truncated: truncated || respInfo.responseTruncated,
    previewRecovered: previewRecovered || respInfo.responsePreviewRecovered,
    systemTruncated: Boolean(truncated && !observerSystem),
    messagesTruncated: Boolean(truncated && !observerMessages),
    responseTruncated: respInfo.responseTruncated,
    responsePreviewRecovered: respInfo.responsePreviewRecovered,
    toolsTruncated: truncated,
    systemPrompt,
    messages: normalized,
    tools,
    toolCount: tools.length
  }
}
