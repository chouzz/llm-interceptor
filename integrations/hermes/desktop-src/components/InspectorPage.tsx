import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { EmptyState, host, useQueryClient } from '@hermes/plugin-sdk'

import { fetchRequests, getContext, type RequestRow } from '../api'
import { invalidateInspectorQueries, useClearData, useHealth, useRequests, useSessions } from '../queries'
import { DiagnosticsView } from './DiagnosticsView'
import { parseDetailTab, RequestDetail, type DetailTab } from './RequestDetail'
import { RequestList } from './RequestList'
import { SessionList } from './SessionList'
import { ensureInspectorStyles } from './styles'

const MAX_REMEMBERED_SESSIONS = 100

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
  const loadMoreCooldownUntilRef = useRef<number>(0)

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
  const [showDiagnostics, setShowDiagnostics] = useState(false)
  const [statusFilter, setStatusFilter] = useState<'all' | 'ok' | 'error'>('all')
  const [extraRequests, setExtraRequests] = useState<RequestRow[]>([])
  const [extraHasMore, setExtraHasMore] = useState<boolean | null>(null)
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
  const sessions = sessionsQuery.data?.sessions ?? []

  useEffect(() => {
    if (!selectedSessionId && sessions.length > 0) {
      const firstSid = sessions[0].session_id
      setSelectedSessionId(firstSid)
      setSelectedRequestId(selectedBySessionRef.current[firstSid] ?? null)
    }
  }, [selectedSessionId, sessions])

  const filters = useMemo(
    () => ({
      status: statusFilter === 'all' ? undefined : statusFilter,
      limit: 100
    }),
    [statusFilter]
  )

  useEffect(() => {
    setExtraRequests([])
    setExtraHasMore(null)
  }, [selectedSessionId, statusFilter])

  const requestsQuery = useRequests(selectedSessionId, filters, !backendDisabled)
  const clearMutation = useClearData()

  const mergedRequests = useMemo(() => {
    const head = requestsQuery.data?.requests ?? []
    if (extraRequests.length === 0) return head
    const seen = new Set(head.map(r => r.id))
    return [...head, ...extraRequests.filter(r => !seen.has(r.id))]
  }, [requestsQuery.data?.requests, extraRequests])

  const hasMore = extraHasMore ?? Boolean(requestsQuery.data?.has_more)
  const totalCount = requestsQuery.data?.total_count ?? mergedRequests.length

  // Auto-select newest request when no selection is remembered for the session
  useEffect(() => {
    if (!selectedSessionId || requestsQuery.isLoading || !requestsQuery.data) return

    if (mergedRequests.length === 0) {
      if (statusFilter === 'all') {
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
    if (!hasMore && statusFilter === 'all' && !mergedRequests.some(req => req.id === selectedRequestId)) {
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
    statusFilter,
    rememberRequestForSession
  ])

  if (backendDisabled || (!healthLoading && !health?.ok && sessionsQuery.error != null)) {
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

  const handleLoadMore = async () => {
    if (!selectedSessionId || mergedRequests.length === 0 || loadingMore || !hasMore) return
    if (Date.now() < loadMoreCooldownUntilRef.current) return
    const oldest = mergedRequests[mergedRequests.length - 1]
    setLoadingMore(true)
    try {
      const page = await fetchRequests(selectedSessionId, { ...filters, beforeId: oldest.id })
      setExtraRequests(prev => [...prev, ...page.requests])
      setExtraHasMore(page.has_more)
      loadMoreCooldownUntilRef.current = 0
    } catch (err) {
      loadMoreCooldownUntilRef.current = Date.now() + 5000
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
        setExtraRequests([])
        setExtraHasMore(null)
      },
      onError: err => host.notifyError(err, 'Failed to clear session logs')
    })
  }

  const selectedRequestSeq =
    selectedRequestId != null
      ? mergedRequests.find(req => req.id === selectedRequestId)?.session_seq ?? null
      : null

  return (
    <div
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
        selectedId={selectedSessionId}
        isLoading={sessionsQuery.isLoading}
        collapsed={sessionsCollapsed}
        showDiagnostics={showDiagnostics}
        onToggleCollapse={() => setSessionsCollapsed(prev => !prev)}
        onToggleDiagnostics={() => setShowDiagnostics(prev => !prev)}
        onSelect={handleSelectSession}
      />
      <RequestList
        sessionId={selectedSessionId}
        requests={mergedRequests}
        totalCount={totalCount}
        hasMore={hasMore}
        isLoading={requestsQuery.isLoading}
        isLoadingMore={loadingMore}
        selectedId={selectedRequestId}
        statusFilter={statusFilter}
        collapsed={requestsCollapsed}
        onToggleCollapse={() => setRequestsCollapsed(prev => !prev)}
        onStatusChange={setStatusFilter}
        onSelect={handleSelectRequest}
        onRefresh={() => invalidateInspectorQueries(queryClient)}
        onLoadMore={() => void handleLoadMore()}
        onClearSession={handleClearSession}
        isClearing={clearMutation.isPending}
      />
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
