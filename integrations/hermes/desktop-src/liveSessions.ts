import type { SessionSummary } from './api'

export type LiveSessionStatus = 'working' | 'waiting' | 'starting' | 'idle'

export interface LiveSessionInfo {
  id: string
  sessionKey: string
  status: LiveSessionStatus
  title?: string
  model?: string
  lastActive?: number
  startedAt?: number
}

const VALID_STATUSES = new Set<LiveSessionStatus>(['working', 'waiting', 'starting', 'idle'])

const STATUS_PRIORITY: Record<LiveSessionStatus, number> = {
  waiting: 4,
  working: 3,
  starting: 2,
  idle: 1
}

function parseLiveStatus(raw: unknown): LiveSessionStatus {
  return typeof raw === 'string' && VALID_STATUSES.has(raw as LiveSessionStatus)
    ? (raw as LiveSessionStatus)
    : 'idle'
}

/** Normalize raw `session.active_list` response payload into typed live session records. */
export function normalizeActiveSessionList(raw: unknown): LiveSessionInfo[] {
  if (!raw || typeof raw !== 'object') return []
  const list = (raw as { sessions?: unknown }).sessions
  if (!Array.isArray(list)) return []

  const out: LiveSessionInfo[] = []
  for (const item of list) {
    if (!item || typeof item !== 'object') continue
    const rec = item as Record<string, unknown>
    const id = typeof rec.id === 'string' ? rec.id.trim() : ''
    const sessionKey =
      typeof rec.session_key === 'string' && rec.session_key.trim()
        ? rec.session_key.trim()
        : id
    if (!id && !sessionKey) continue
    out.push({
      id: id || sessionKey,
      sessionKey: sessionKey || id,
      status: parseLiveStatus(rec.status),
      title: typeof rec.title === 'string' && rec.title.trim() ? rec.title.trim() : undefined,
      model: typeof rec.model === 'string' && rec.model.trim() ? rec.model.trim() : undefined,
      lastActive:
        typeof rec.last_active === 'number' && Number.isFinite(rec.last_active)
          ? rec.last_active
          : undefined,
      startedAt:
        typeof rec.started_at === 'number' && Number.isFinite(rec.started_at)
          ? rec.started_at
          : undefined
    })
  }
  return out
}

/** Resolve durable `session_id -> LiveSessionStatus` combining gateway RPC status and `busyBySession`. */
export function resolveLiveStatusMap(
  liveSessions: readonly LiveSessionInfo[],
  busyBySession: Record<string, boolean> = {}
): Record<string, LiveSessionStatus> {
  const statusMap: Record<string, LiveSessionStatus> = {}

  for (const live of liveSessions) {
    let effective: LiveSessionStatus = live.status
    if (effective !== 'waiting' && busyBySession[live.id] === true) {
      effective = 'working'
    }
    const existing = statusMap[live.sessionKey]
    if (!existing || STATUS_PRIORITY[effective] > STATUS_PRIORITY[existing]) {
      statusMap[live.sessionKey] = effective
    }
  }

  return statusMap
}

/** Prepend active non-idle live sessions that have not yet flushed their first recorded request. */
export function mergeLiveSessions(
  dbSessions: readonly SessionSummary[],
  liveSessions: readonly LiveSessionInfo[],
  statusMap: Record<string, LiveSessionStatus>
): SessionSummary[] {
  if (liveSessions.length === 0) return dbSessions as SessionSummary[]

  const knownIds = new Set(dbSessions.map(s => s.session_id))
  const seenSynthetic = new Set<string>()
  const pendingLive: SessionSummary[] = []

  for (const live of liveSessions) {
    const key = live.sessionKey
    if (!key || knownIds.has(key) || seenSynthetic.has(key)) continue
    const status = statusMap[key] ?? live.status
    if (status === 'idle') continue
    seenSynthetic.add(key)
    const nowSec = live.lastActive ?? live.startedAt ?? Date.now() / 1000
    pendingLive.push({
      session_id: key,
      title: live.title ?? null,
      platform: 'desktop',
      models: live.model ? [live.model] : [],
      request_count: null,
      error_count: 0,
      input_tokens: null,
      output_tokens: null,
      first_at: live.startedAt ?? nowSec,
      last_at: nowSec
    })
  }

  if (pendingLive.length === 0) return dbSessions as SessionSummary[]
  pendingLive.sort((a, b) => (b.last_at || 0) - (a.last_at || 0))
  return [...pendingLive, ...dbSessions]
}
