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

function extractBody(requestJson: unknown): {
  body: Record<string, unknown> | null
  truncated: boolean
} {
  if (!isRecord(requestJson)) return { body: null, truncated: false }
  if (requestJson._truncated === true) {
    return { body: null, truncated: true }
  }
  if (isRecord(requestJson.body)) {
    const truncated = requestJson.body._truncated === true
    return { body: requestJson.body, truncated }
  }
  return { body: requestJson, truncated: false }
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
    source
  }
}

function extractResponseMessage(responseJson: unknown): NormalizedMessage | null {
  if (!isRecord(responseJson)) return null
  if (isRecord(responseJson.assistant_message)) {
    return normalizeWireMessage({ role: 'assistant', ...responseJson.assistant_message }, 'response')
  }
  if (Array.isArray(responseJson.choices) && isRecord(responseJson.choices[0])) {
    const msg = responseJson.choices[0].message
    if (isRecord(msg)) return normalizeWireMessage(msg, 'response')
  }
  if (Array.isArray(responseJson.content)) {
    return normalizeWireMessage({ role: 'assistant', content: responseJson.content }, 'response')
  }
  return null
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
  const { body, truncated } = extractBody(requestJson)
  if (!body) {
    const respMsg = extractResponseMessage(responseJson)
    return {
      recognized: Boolean(respMsg),
      truncated,
      systemPrompt: null,
      messages: respMsg ? [respMsg] : [],
      tools: [],
      toolCount: 0
    }
  }

  let systemPrompt: string | null = null
  if (typeof body.system === 'string') {
    systemPrompt = body.system
  } else if (Array.isArray(body.system)) {
    systemPrompt = parseContentBlocks(body.system).text || null
  } else if (typeof body.instructions === 'string') {
    systemPrompt = body.instructions
  }

  const rawMessages = Array.isArray(body.messages)
    ? body.messages
    : Array.isArray(body.input)
      ? body.input
      : typeof body.input === 'string'
        ? [{ role: 'user', content: body.input }]
        : null

  const normalized: NormalizedMessage[] = []
  let recognized = false

  if (rawMessages) {
    recognized = true
    for (const item of rawMessages) {
      const msg = normalizeWireMessage(item, 'request')
      if (!msg) continue
      if (msg.role === 'system' && !systemPrompt && msg.text) {
        systemPrompt = msg.text
        continue
      }
      normalized.push(msg)
    }
  }

  const respMsg = extractResponseMessage(responseJson)
  if (respMsg) {
    recognized = true
    normalized.push(respMsg)
  }

  const tools = extractTools(body.tools)

  return {
    recognized,
    truncated,
    systemPrompt,
    messages: normalized,
    tools,
    toolCount: tools.length
  }
}
