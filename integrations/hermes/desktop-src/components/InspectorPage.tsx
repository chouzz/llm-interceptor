import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'
import { EmptyState, host, useQueryClient } from '@hermes/plugin-sdk'

import { fetchRequests, getContext, type RequestRow } from '../api'
import { mergeLiveSessions, resolveLiveStatusMap } from '../liveSessions'
import {
  parseRequestFilter,
  reconcileRequestFilter,
  type RequestFilter
} from '../requestFilter'
import {
  invalidateInspectorQueries,
  queryKeys,
  useClearData,
  useHealth,
  useLiveSessions,
  useRequests,
  useSessions
} from '../queries'
import { DiagnosticsView } from './DiagnosticsView'
import { parseDetailTab, RequestDetail, type DetailTab } from './RequestDetail'
import { RequestList } from './RequestList'
import { SessionList } from './SessionList'
import { ensureInspectorStyles } from './styles'

const MAX_REMEMBERED_SESSIONS = 100
const DEFAULT_SESSIONS_WIDTH = 240
const MIN_SESSIONS_WIDTH = 180
const MAX_SESSIONS_WIDTH = 480
const DEFAULT_REQUESTS_WIDTH = 280
const MIN_REQUESTS_WIDTH = 220
const MAX_REQUESTS_WIDTH = 520
const MIN_DETAIL_WIDTH = 260
const COLLAPSED_PANE_WIDTH = 36

function loadPaneWidth(key: string, fallback: number, min: number, max: number): number {
  try {
    const raw = getContext().storage.get<unknown>(key, fallback)
    if (typeof raw === 'number' && Number.isFinite(raw)) {
      return Math.max(min, Math.min(max, Math.round(raw)))
    }
  } catch {
    // ignore storage failures
  }
  return fallback
}

function persistPaneWidth(key: string, value: number): void {
  try {
    getContext().storage.set(key, value)
  } catch {
    // ignore storage failures
  }
}

function PaneResizer({
  label,
  width,
  minWidth,
  maxWidth,
  dragging,
  onStartDrag,
  onStep,
  onReset
}: {
  label: string
  width: number
  minWidth: number
  maxWidth: number
  dragging: boolean
  onStartDrag: (e: ReactPointerEvent<HTMLDivElement>) => void
  onStep: (delta: number) => void
  onReset: () => void
}) {
  const handleKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.shiftKey ? 40 : 16
    if (e.key === 'ArrowLeft') {
      e.preventDefault()
      onStep(-step)
    } else if (e.key === 'ArrowRight') {
      e.preventDefault()
      onStep(step)
    } else if (e.key === 'Home') {
      e.preventDefault()
      onReset()
    }
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      aria-valuenow={width}
      aria-valuemin={minWidth}
      aria-valuemax={maxWidth}
      tabIndex={0}
      className="lli-resizer"
      data-dragging={dragging ? 'true' : undefined}
      onKeyDown={handleKeyDown}
    >
      <div
        className="lli-resizer-hit"
        title="Drag to resize · Double-click to reset"
        onPointerDown={onStartDrag}
        onDoubleClick={onReset}
      />
    </div>
  )
}

interface PagingState {
  scopeKey: string
  requests: RequestRow[]
  hasMore: boolean | null
  error: boolean
}

function loadRememberedRequests(): Record<string, number> {
  try {
    const raw = getContext().storage.get<Record<string, number>>('selectedRequestBySession', {})
    return raw && typeof raw === 'object' && !Array.isArray(raw) ? raw : {}
  } catch {
    return {}
  }
}

export function InspectorPage() {
  const queryClient = useQueryClient()
  const { data: health, isLoading: healthLoading } = useHealth()

  useEffect(() => {
    ensureInspectorStyles()
  }, [])

  const selectedBySessionRef = useRef<Record<string, number>>(loadRememberedRequests())

  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(() => {
    try {
      return getContext().storage.get<string | null>('lastSessionId', null)
    } catch {
      return null
    }
  })
  const [selectedRequestId, setSelectedRequestId] = useState<number | null>(() => {
    if (!selectedSessionId) return null
    return selectedBySessionRef.current[selectedSessionId] ?? null
  })
  const [detailTab, setDetailTab] = useState<DetailTab>(() => {
    try {
      return parseDetailTab(getContext().storage.get<string>('lastDetailTab', 'chat'))
    } catch {
      return 'chat'
    }
  })
  const [sessionsCollapsed, setSessionsCollapsed] = useState(false)
  const [requestsCollapsed, setRequestsCollapsed] = useState(false)
  const [sessionsWidth, setSessionsWidth] = useState(() =>
    loadPaneWidth('sessionsPaneWidth', DEFAULT_SESSIONS_WIDTH, MIN_SESSIONS_WIDTH, MAX_SESSIONS_WIDTH)
  )
  const [requestsWidth, setRequestsWidth] = useState(() =>
    loadPaneWidth('requestsPaneWidth', DEFAULT_REQUESTS_WIDTH, MIN_REQUESTS_WIDTH, MAX_REQUESTS_WIDTH)
  )
  const [draggingPane, setDraggingPane] = useState<'sessions' | 'requests' | null>(null)
  const [containerWidth, setContainerWidth] = useState(0)
  const containerRef = useRef<HTMLDivElement>(null)
  const dragCleanupRef = useRef<(() => void) | null>(null)
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const [requestFilter, setRequestFilter] = useState<RequestFilter>('all')

  useEffect(() => () => dragCleanupRef.current?.(), [])

  const scopeKey = `${selectedSessionId ?? ''}:${requestFilter}`
  const [pagingState, setPagingState] = useState<PagingState>({
    scopeKey,
    requests: [],
    hasMore: null,
    error: false
  })
  const [loadingMore, setLoadingMore] = useState(false)

  const rememberRequestForSession = useCallback((sessionId: string, requestId: number) => {
    const next: Record<string, number> = { ...selectedBySessionRef.current }
    delete next[sessionId]
    next[sessionId] = requestId
    const keys = Object.keys(next)
    if (keys.length > MAX_REMEMBERED_SESSIONS) {
      for (const staleKey of keys.slice(0, keys.length - MAX_REMEMBERED_SESSIONS)) {
        delete next[staleKey]
      }
    }
    selectedBySessionRef.current = next
    try {
      getContext().storage.set('selectedRequestBySession', next)
    } catch {
      // ignore storage failures
    }
  }, [])

  const clearRememberedForSession = useCallback((sessionId: string) => {
    const next = { ...selectedBySessionRef.current }
    delete next[sessionId]
    selectedBySessionRef.current = next
    try {
      getContext().storage.set('selectedRequestBySession', next)
    } catch {
      // ignore storage failures
    }
  }, [])

  const backendDisabled = !healthLoading && health !== undefined && !health.ok
  const sessionsQuery = useSessions(!backendDisabled)
  const liveSessionsQuery = useLiveSessions(!backendDisabled)
  const [busyBySession, setBusyBySession] = useState<Record<string, boolean>>(() => {
    try {
      return host.state?.busyBySession?.get?.() ?? {}
    } catch {
      return {}
    }
  })
  const liveRefreshTimerRef = useRef<number | null>(null)

  const scheduleLiveRefresh = useCallback(() => {
    if (liveRefreshTimerRef.current != null) return
    liveRefreshTimerRef.current = window.setTimeout(() => {
      liveRefreshTimerRef.current = null
      void queryClient.invalidateQueries({ queryKey: queryKeys.liveSessions() })
    }, 120)
  }, [queryClient])

  useEffect(() => {
    const busyAtom = host.state?.busyBySession
    if (!busyAtom) return
    try {
      setBusyBySession(busyAtom.get() ?? {})
    } catch {
      // ignore initial atom read errors
    }
    if (typeof busyAtom.subscribe !== 'function') return
    return busyAtom.subscribe(next => {
      setBusyBySession(next ?? {})
      scheduleLiveRefresh()
    })
  }, [scheduleLiveRefresh])

  useEffect(() => {
    if (typeof host.onEvent !== 'function') return
    const LIVE_TRIGGER_EVENTS = new Set([
      'message.start',
      'message.complete',
      'tool.start',
      'tool.complete',
      'session.info',
      'notification.show',
      'error'
    ])
    return host.onEvent('*', event => {
      const eventType = typeof event?.type === 'string' ? event.type : ''
      if (LIVE_TRIGGER_EVENTS.has(eventType)) {
        scheduleLiveRefresh()
      }
    })
  }, [scheduleLiveRefresh])

  useEffect(() => {
    return () => {
      if (liveRefreshTimerRef.current != null) {
        window.clearTimeout(liveRefreshTimerRef.current)
        liveRefreshTimerRef.current = null
      }
    }
  }, [])

  const dbSessions = sessionsQuery.data?.sessions ?? []
  const liveSessions = liveSessionsQuery.data ?? []
  const liveStatusBySession = useMemo(
    () => resolveLiveStatusMap(liveSessions, busyBySession),
    [liveSessions, busyBySession]
  )
  const sessions = useMemo(
    () => mergeLiveSessions(dbSessions, liveSessions, liveStatusBySession),
    [dbSessions, liveSessions, liveStatusBySession]
  )
  const backendUnavailable =
    backendDisabled || (!healthLoading && !health?.ok && sessionsQuery.error != null)

  useEffect(() => {
    const el = containerRef.current
    if (!el || backendUnavailable) return
    setContainerWidth(el.clientWidth)
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(entries => {
      for (const entry of entries) {
        setContainerWidth(Math.round(entry.contentRect.width))
      }
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [backendUnavailable])

  useEffect(() => {
    if (!selectedSessionId && sessions.length > 0) {
      const firstSid = sessions[0].session_id
      setSelectedSessionId(firstSid)
      setSelectedRequestId(selectedBySessionRef.current[firstSid] ?? null)
    }
  }, [selectedSessionId, sessions])

  const filters = useMemo(() => {
    const parsed = parseRequestFilter(requestFilter)
    return {
      status: parsed.status,
      toolName: parsed.toolName,
      limit: 100
    }
  }, [requestFilter])

  const requestsQuery = useRequests(selectedSessionId, filters, !backendDisabled)
  const clearMutation = useClearData()

  // Only read paging state belonging to the active (sessionId, statusFilter) scope
  const activePaging = pagingState.scopeKey === scopeKey ? pagingState : null
  const extraRequests = activePaging?.requests ?? []
  const loadMoreError = Boolean(activePaging?.error)

  // Automatically clear load-more error after 5s so IntersectionObserver/scroll retries
  useEffect(() => {
    if (!loadMoreError) return
    const timer = window.setTimeout(() => {
      setPagingState(prev => (prev.scopeKey === scopeKey ? { ...prev, error: false } : prev))
    }, 5000)
    return () => window.clearTimeout(timer)
  }, [loadMoreError, scopeKey])

  const mergedRequests = useMemo(() => {
    const head = requestsQuery.data?.requests ?? []
    if (extraRequests.length === 0) return head
    const seen = new Set(head.map(r => r.id))
    return [...head, ...extraRequests.filter(r => !seen.has(r.id))]
  }, [requestsQuery.data?.requests, extraRequests])

  const hasMore = activePaging?.hasMore ?? Boolean(requestsQuery.data?.has_more)
  const totalCount = requestsQuery.data?.total_count ?? mergedRequests.length
  const toolCounts = requestsQuery.data?.tool_counts ?? []

  useEffect(() => {
    if (!requestsQuery.data) return
    setRequestFilter(prev => {
      const next = reconcileRequestFilter(prev, requestsQuery.data?.tool_counts ?? [])
      return next === prev ? prev : next
    })
  }, [requestsQuery.data])

  // Auto-select newest request when no selection is remembered for the session
  useEffect(() => {
    if (!selectedSessionId || requestsQuery.isLoading || !requestsQuery.data) return

    if (mergedRequests.length === 0) {
      if (requestFilter === 'all') {
        setSelectedRequestId(null)
      }
      return
    }

    if (selectedRequestId == null) {
      const newestId = mergedRequests[0].id
      setSelectedRequestId(newestId)
      rememberRequestForSession(selectedSessionId, newestId)
      return
    }

    // If all rows of the session are loaded and the remembered ID no longer exists, recover gracefully
    if (!hasMore && requestFilter === 'all' && !mergedRequests.some(req => req.id === selectedRequestId)) {
      const fallbackId = mergedRequests[0].id
      setSelectedRequestId(fallbackId)
      rememberRequestForSession(selectedSessionId, fallbackId)
    }
  }, [
    selectedSessionId,
    requestsQuery.isLoading,
    requestsQuery.data,
    mergedRequests,
    selectedRequestId,
    hasMore,
    requestFilter,
    rememberRequestForSession
  ])

  const effectiveWidths = useMemo(() => {
    if (containerWidth <= 0) {
      return { sessions: sessionsWidth, requests: requestsWidth }
    }
    const sFixed = sessionsCollapsed ? COLLAPSED_PANE_WIDTH : 0
    const rFixed = requestsCollapsed ? COLLAPSED_PANE_WIDTH : 0
    const budget = Math.max(0, containerWidth - MIN_DETAIL_WIDTH - sFixed - rFixed)
    if (!sessionsCollapsed && !requestsCollapsed) {
      const total = sessionsWidth + requestsWidth
      if (total <= budget || total === 0) {
        return { sessions: sessionsWidth, requests: requestsWidth }
      }
      const sTarget = Math.max(
        Math.min(MIN_SESSIONS_WIDTH, budget),
        Math.round((budget * sessionsWidth) / total)
      )
      const rTarget = Math.max(0, budget - sTarget)
      return {
        sessions: Math.max(120, Math.min(sessionsWidth, sTarget)),
        requests: Math.max(140, Math.min(requestsWidth, rTarget))
      }
    }
    if (!sessionsCollapsed) {
      return {
        sessions: Math.min(sessionsWidth, Math.max(MIN_SESSIONS_WIDTH, budget)),
        requests: requestsWidth
      }
    }
    if (!requestsCollapsed) {
      return {
        sessions: sessionsWidth,
        requests: Math.min(requestsWidth, Math.max(MIN_REQUESTS_WIDTH, budget))
      }
    }
    return { sessions: sessionsWidth, requests: requestsWidth }
  }, [containerWidth, sessionsCollapsed, requestsCollapsed, sessionsWidth, requestsWidth])

  if (backendUnavailable) {
    return (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: '100%',
          height: '100%',
          padding: 24
        }}
      >
        <EmptyState
          title="LLM Interceptor backend not enabled"
          description="Run 'hermes plugins enable llm-interceptor' and restart the Hermes backend to start capturing requests."
        />
      </div>
    )
  }

  const handleSelectSession = (sessionId: string) => {
    setSelectedSessionId(sessionId)
    setSelectedRequestId(selectedBySessionRef.current[sessionId] ?? null)
    setRequestFilter(prev => (prev.startsWith('tool:') ? 'all' : prev))
    setShowDiagnostics(false)
    try {
      getContext().storage.set('lastSessionId', sessionId)
    } catch {
      // ignore storage failures
    }
  }

  const handleSelectRequest = (id: number) => {
    setSelectedRequestId(id)
    setShowDiagnostics(false)
    if (selectedSessionId) {
      rememberRequestForSession(selectedSessionId, id)
    }
  }

  const handleLoadMore = async (force = false) => {
    if (!selectedSessionId || mergedRequests.length === 0 || loadingMore || !hasMore) return
    if (loadMoreError && !force) return
    const targetScope = scopeKey
    const oldest = mergedRequests[mergedRequests.length - 1]
    setLoadingMore(true)
    if (force) {
      setPagingState(prev =>
        prev.scopeKey === targetScope
          ? { ...prev, error: false }
          : { scopeKey: targetScope, requests: [], hasMore: null, error: false }
      )
    }
    try {
      const page = await fetchRequests(selectedSessionId, { ...filters, beforeId: oldest.id })
      setPagingState(prev => {
        const base = prev.scopeKey === targetScope ? prev.requests : []
        return {
          scopeKey: targetScope,
          requests: [...base, ...page.requests],
          hasMore: page.has_more,
          error: false
        }
      })
    } catch (err) {
      setPagingState(prev => ({
        scopeKey: targetScope,
        requests: prev.scopeKey === targetScope ? prev.requests : [],
        hasMore: prev.scopeKey === targetScope ? prev.hasMore : null,
        error: true
      }))
      host.notifyError(err, 'Failed to load older requests')
    } finally {
      setLoadingMore(false)
    }
  }

  const handleClearSession = () => {
    if (!selectedSessionId) return
    const clearedSid = selectedSessionId
    clearMutation.mutate(clearedSid, {
      onSuccess: () => {
        clearRememberedForSession(clearedSid)
        setSelectedRequestId(null)
        setPagingState({ scopeKey, requests: [], hasMore: null, error: false })
      },
      onError: err => host.notifyError(err, 'Failed to clear session logs')
    })
  }

  const selectedRequestSeq =
    selectedRequestId != null
      ? mergedRequests.find(req => req.id === selectedRequestId)?.session_seq ?? null
      : null

  const getSessionsBounds = (widthForRequests: number) => {
    const otherWidth = requestsCollapsed ? COLLAPSED_PANE_WIDTH : widthForRequests
    const available =
      containerWidth > 0
        ? Math.max(MIN_SESSIONS_WIDTH, containerWidth - otherWidth - MIN_DETAIL_WIDTH)
        : MAX_SESSIONS_WIDTH
    return { min: MIN_SESSIONS_WIDTH, max: Math.min(MAX_SESSIONS_WIDTH, available) }
  }

  const getRequestsBounds = (widthForSessions: number) => {
    const otherWidth = sessionsCollapsed ? COLLAPSED_PANE_WIDTH : widthForSessions
    const available =
      containerWidth > 0
        ? Math.max(MIN_REQUESTS_WIDTH, containerWidth - otherWidth - MIN_DETAIL_WIDTH)
        : MAX_REQUESTS_WIDTH
    return { min: MIN_REQUESTS_WIDTH, max: Math.min(MAX_REQUESTS_WIDTH, available) }
  }

  const reconcileOtherPane = (activePane: 'sessions' | 'requests') => {
    if (activePane === 'sessions' && !requestsCollapsed && effectiveWidths.requests !== requestsWidth) {
      setRequestsWidth(effectiveWidths.requests)
      persistPaneWidth('requestsPaneWidth', effectiveWidths.requests)
    } else if (
      activePane === 'requests' &&
      !sessionsCollapsed &&
      effectiveWidths.sessions !== sessionsWidth
    ) {
      setSessionsWidth(effectiveWidths.sessions)
      persistPaneWidth('sessionsPaneWidth', effectiveWidths.sessions)
    }
  }

  const startPaneDrag = (pane: 'sessions' | 'requests') => (e: ReactPointerEvent<HTMLDivElement>) => {
    e.preventDefault()
    dragCleanupRef.current?.()

    const startX = e.clientX
    const startWidth = pane === 'sessions' ? effectiveWidths.sessions : effectiveWidths.requests
    const otherCollapsed = pane === 'sessions' ? requestsCollapsed : sessionsCollapsed
    const otherDisplayed =
      pane === 'sessions' ? effectiveWidths.requests : effectiveWidths.sessions
    const otherStored = pane === 'sessions' ? requestsWidth : sessionsWidth
    const bounds =
      pane === 'sessions'
        ? getSessionsBounds(effectiveWidths.requests)
        : getRequestsBounds(effectiveWidths.sessions)
    let latestWidth = startWidth
    let reconciledOther: number | null = null
    if (!otherCollapsed && otherDisplayed !== otherStored) {
      reconciledOther = otherDisplayed
      if (pane === 'sessions') {
        setRequestsWidth(otherDisplayed)
      } else {
        setSessionsWidth(otherDisplayed)
      }
    }
    const prevCursor = document.body.style.cursor
    const prevUserSelect = document.body.style.userSelect

    setDraggingPane(pane)
    document.body.style.cursor = 'col-resize'
    document.body.style.userSelect = 'none'

    const handleMove = (moveEvent: globalThis.PointerEvent) => {
      const next = Math.max(bounds.min, Math.min(bounds.max, Math.round(startWidth + (moveEvent.clientX - startX))))
      latestWidth = next
      if (pane === 'sessions') {
        setSessionsWidth(next)
      } else {
        setRequestsWidth(next)
      }
    }

    const cleanup = () => {
      window.removeEventListener('pointermove', handleMove)
      window.removeEventListener('pointerup', finish)
      window.removeEventListener('pointercancel', finish)
      window.removeEventListener('blur', finish)
      document.body.style.cursor = prevCursor
      document.body.style.userSelect = prevUserSelect
      dragCleanupRef.current = null
    }

    const finish = () => {
      cleanup()
      setDraggingPane(null)
      persistPaneWidth(pane === 'sessions' ? 'sessionsPaneWidth' : 'requestsPaneWidth', latestWidth)
      if (reconciledOther !== null) {
        persistPaneWidth(
          pane === 'sessions' ? 'requestsPaneWidth' : 'sessionsPaneWidth',
          reconciledOther
        )
      }
    }

    dragCleanupRef.current = cleanup
    window.addEventListener('pointermove', handleMove)
    window.addEventListener('pointerup', finish)
    window.addEventListener('pointercancel', finish)
    window.addEventListener('blur', finish)
  }

  const sessionsBounds = getSessionsBounds(effectiveWidths.requests)
  const requestsBounds = getRequestsBounds(effectiveWidths.sessions)

  const stepSessionsWidth = (delta: number) => {
    reconcileOtherPane('sessions')
    const next = Math.max(sessionsBounds.min, Math.min(sessionsBounds.max, effectiveWidths.sessions + delta))
    setSessionsWidth(next)
    persistPaneWidth('sessionsPaneWidth', next)
  }

  const stepRequestsWidth = (delta: number) => {
    reconcileOtherPane('requests')
    const next = Math.max(requestsBounds.min, Math.min(requestsBounds.max, effectiveWidths.requests + delta))
    setRequestsWidth(next)
    persistPaneWidth('requestsPaneWidth', next)
  }

  const resetSessionsWidth = () => {
    reconcileOtherPane('sessions')
    const next = Math.max(sessionsBounds.min, Math.min(sessionsBounds.max, DEFAULT_SESSIONS_WIDTH))
    setSessionsWidth(next)
    persistPaneWidth('sessionsPaneWidth', next)
  }

  const resetRequestsWidth = () => {
    reconcileOtherPane('requests')
    const next = Math.max(requestsBounds.min, Math.min(requestsBounds.max, DEFAULT_REQUESTS_WIDTH))
    setRequestsWidth(next)
    persistPaneWidth('requestsPaneWidth', next)
  }

  return (
    <div
      ref={containerRef}
      className="lli-selectable"
      style={{
        display: 'flex',
        flexDirection: 'row',
        width: '100%',
        height: '100%',
        minHeight: 0,
        minWidth: 0,
        overflow: 'hidden'
      }}
    >
      <SessionList
        sessions={sessions}
        liveStatusBySession={liveStatusBySession}
        selectedId={selectedSessionId}
        isLoading={sessionsQuery.isLoading}
        collapsed={sessionsCollapsed}
        width={effectiveWidths.sessions}
        showDiagnostics={showDiagnostics}
        onToggleCollapse={() => setSessionsCollapsed(prev => !prev)}
        onToggleDiagnostics={() => setShowDiagnostics(prev => !prev)}
        onSelect={handleSelectSession}
      />
      {!sessionsCollapsed && (
        <PaneResizer
          label="Resize sessions pane"
          width={effectiveWidths.sessions}
          minWidth={sessionsBounds.min}
          maxWidth={sessionsBounds.max}
          dragging={draggingPane === 'sessions'}
          onStartDrag={startPaneDrag('sessions')}
          onStep={stepSessionsWidth}
          onReset={resetSessionsWidth}
        />
      )}
      <RequestList
        sessionId={selectedSessionId}
        requests={mergedRequests}
        totalCount={totalCount}
        hasMore={hasMore}
        isLoading={requestsQuery.isLoading}
        isLoadingMore={loadingMore}
        loadMoreError={loadMoreError}
        selectedId={selectedRequestId}
        filter={requestFilter}
        toolCounts={toolCounts}
        collapsed={requestsCollapsed}
        width={effectiveWidths.requests}
        onToggleCollapse={() => setRequestsCollapsed(prev => !prev)}
        onFilterChange={setRequestFilter}
        onSelect={handleSelectRequest}
        onRefresh={() => invalidateInspectorQueries(queryClient)}
        onLoadMore={force => void handleLoadMore(force)}
        onClearSession={handleClearSession}
        isClearing={clearMutation.isPending}
      />
      {!requestsCollapsed && (
        <PaneResizer
          label="Resize requests pane"
          width={effectiveWidths.requests}
          minWidth={requestsBounds.min}
          maxWidth={requestsBounds.max}
          dragging={draggingPane === 'requests'}
          onStartDrag={startPaneDrag('requests')}
          onStep={stepRequestsWidth}
          onReset={resetRequestsWidth}
        />
      )}
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minWidth: 0,
          minHeight: 0,
          overflow: 'hidden'
        }}
      >
        {showDiagnostics ? (
          <DiagnosticsView onClose={() => setShowDiagnostics(false)} />
        ) : (
          <RequestDetail
            requestId={selectedRequestId}
            requestSeq={selectedRequestSeq}
            tab={detailTab}
            onTabChange={setDetailTab}
          />
        )}
      </div>
    </div>
  )
}
