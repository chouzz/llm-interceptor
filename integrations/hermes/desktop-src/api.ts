import { host, type PluginContext } from '@hermes/plugin-sdk'
import { normalizeActiveSessionList, type LiveSessionInfo } from './liveSessions'

export interface HealthResponse {
  ok: boolean
  version: string
  pid?: number
  data_dir?: string
  db_path?: string
  log_path?: string
  payload_max_chars?: string
  rows: number
  db_bytes: number
  dropped_pending: number
  dropped_rows: number
  hook_counts?: Record<string, number>
  last_error?: string | null
  last_recorded_at: number | null
  statusbar_chip: boolean
}

export interface DiagnosticsResponse {
  health: HealthResponse
  log_tail: string[]
}

export interface SessionSummary {
  session_id: string
  title?: string | null
  platform: string | null
  models: string[]
  request_count: number | null
  error_count: number
  input_tokens: number | null
  output_tokens: number | null
  first_at: number
  last_at: number
}

export interface RequestRow {
  id: number
  session_seq?: number
  api_request_id: string
  session_id: string
  turn_id: string | null
  task_id: string | null
  platform: string | null
  provider: string | null
  model: string | null
  response_model: string | null
  api_mode: string | null
  status: 'ok' | 'error' | string
  started_at: number | null
  ended_at: number | null
  first_chunk_at: number | null
  duration_ms: number | null
  finish_reason: string | null
  status_code: number | null
  retry_count: number | null
  input_tokens: number | null
  output_tokens: number | null
  approx_input_tokens: number | null
  message_count: number | null
  tool_count: number | null
  api_call_count: number | null
  assistant_tool_call_count: number | null
  assistant_content_chars: number | null
  assistant_tool_name?: string | null
  assistant_tool_args?: string | null
  is_auxiliary: number
  aux_task: string | null
  recorded_at: number
}

export interface RequestDetail extends RequestRow {
  base_url: string | null
  error_json: unknown
  usage_json: Record<string, unknown> | null
  request_json: unknown
  response_json: unknown
}

export interface ToolCallCount {
  name: string
  count: number
}

export interface RequestsPage {
  requests: RequestRow[]
  has_more: boolean
  total_count?: number
  tool_counts?: ToolCallCount[]
}

export interface StatsAggregate {
  requests: number
  errors: number
  input_tokens: number
  output_tokens: number
  avg_duration_ms: number | null
}

export interface ModelStats extends StatsAggregate {
  model: string
}

export interface StatsResponse {
  window: '24h' | '7d' | '30d'
  since: number
  totals: StatsAggregate
  by_model: ModelStats[]
}

export interface RequestFilters {
  status?: 'ok' | 'error'
  toolName?: string
  q?: string
  beforeId?: number
  limit?: number
}

let activeCtx: PluginContext | null = null

export function bindContext(ctx: PluginContext): () => void {
  activeCtx = ctx
  return () => {
    if (activeCtx === ctx) {
      activeCtx = null
    }
  }
}

export function getContext(): PluginContext {
  if (!activeCtx) {
    throw new Error('llm-interceptor plugin context is not bound')
  }
  return activeCtx
}

export async function fetchHealth(): Promise<HealthResponse> {
  return getContext().rest<HealthResponse>('/health')
}

export async function fetchDiagnostics(lines = 80): Promise<DiagnosticsResponse> {
  return getContext().rest<DiagnosticsResponse>(`/diagnostics?lines=${lines}`)
}

export async function fetchSessions(limit = 200): Promise<{ sessions: SessionSummary[] }> {
  return getContext().rest<{ sessions: SessionSummary[] }>(`/sessions?limit=${limit}`)
}

/** Query live Hermes Desktop/TUI gateway sessions; fails open to `[]` outside Desktop or on disconnect. */
export async function fetchLiveSessions(): Promise<LiveSessionInfo[]> {
  if (typeof host.request !== 'function') return []
  try {
    const payload = await host.request<unknown>('session.active_list')
    return normalizeActiveSessionList(payload)
  } catch {
    return []
  }
}

export async function fetchRequests(
  sessionId: string,
  filters: RequestFilters = {}
): Promise<RequestsPage> {
  const params = new URLSearchParams({ session_id: sessionId })
  if (filters.limit) params.set('limit', String(filters.limit))
  if (filters.beforeId) params.set('before_id', String(filters.beforeId))
  if (filters.status) params.set('status', filters.status)
  if (filters.toolName) params.set('tool_name', filters.toolName)
  if (filters.q?.trim()) params.set('q', filters.q.trim())
  return getContext().rest<RequestsPage>(`/requests?${params.toString()}`)
}

export async function fetchRequestDetail(id: number): Promise<RequestDetail> {
  return getContext().rest<RequestDetail>(`/requests/${id}`)
}

export async function fetchStats(window: '24h' | '7d' | '30d' = '24h'): Promise<StatsResponse> {
  return getContext().rest<StatsResponse>(`/stats?window=${window}`)
}

export async function clearData(sessionId?: string): Promise<{ deleted: number }> {
  const suffix = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ''
  return getContext().rest<{ deleted: number }>(`/data${suffix}`, { method: 'DELETE' })
}

export function formatTokens(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return '—'
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`
  return String(n)
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms == null || Number.isNaN(ms)) return '—'
  if (ms >= 1000) return `${(ms / 1000).toFixed(2)}s`
  return `${Math.round(ms)}ms`
}

export function formatTimeClock(epochSec: number | null | undefined): string {
  if (epochSec == null || Number.isNaN(epochSec)) return '—'
  return new Date(epochSec * 1000).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit'
  })
}
