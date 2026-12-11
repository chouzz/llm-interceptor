import type { ToolCallCount } from './api'

export type RequestFilter = 'all' | 'ok' | 'error' | `tool:${string}`

export const TOOL_FILTER_PREFIX = 'tool:'

export function toToolFilterValue(toolName: string): RequestFilter {
  return `${TOOL_FILTER_PREFIX}${toolName}`
}

export function parseRequestFilter(filter: RequestFilter): {
  status?: 'ok' | 'error'
  toolName?: string
} {
  if (filter === 'ok' || filter === 'error') {
    return { status: filter }
  }
  if (filter.startsWith(TOOL_FILTER_PREFIX)) {
    const toolName = filter.slice(TOOL_FILTER_PREFIX.length).trim()
    return toolName ? { toolName } : {}
  }
  return {}
}

export function reconcileRequestFilter(
  filter: RequestFilter,
  toolCounts: ToolCallCount[]
): RequestFilter {
  if (!filter.startsWith(TOOL_FILTER_PREFIX)) {
    return filter
  }
  const target = filter.slice(TOOL_FILTER_PREFIX.length)
  return toolCounts.some(item => item.name === target) ? filter : 'all'
}
