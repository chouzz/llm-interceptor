import { useEffect, useMemo, useState } from 'react'
import { EmptyState, GlyphSpinner, host, useQueryClient } from '@hermes/plugin-sdk'

import { fetchRequests, getContext, type RequestRow } from '../api'
import { invalidateInspectorQueries, useClearData, useHealth, useRequests, useSessions } from '../queries'
import { DiagnosticsView } from './DiagnosticsView'
import { parseDetailTab, RequestDetail, type DetailTab } from './RequestDetail'
import { RequestList } from './RequestList'
import { SessionList } from './SessionList'
import { ensureInspectorStyles } from './styles'

export function InspectorPage() {
  const queryClient = useQueryClient()
  const { data: health, isLoading: healthLoading } = useHealth()

  useEffect(() => {
    ensureInspectorStyles()
  }, [])

  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(() => {
    try {
      return getContext().storage.get<string | null>('lastSessionId', null)
    } catch {
      return null
    }
  })
  const [selectedRequestId, setSelectedRequestId] = useState<number | null>(null)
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
  const [searchQuery, setSearchQuery] = useState('')
  const [extraRequests, setExtraRequests] = useState<RequestRow[]>([])
  const [extraHasMore, setExtraHasMore] = useState<boolean | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)

  const backendReady = Boolean(health?.ok)
  const sessionsQuery = useSessions(backendReady)
  const sessions = sessionsQuery.data?.sessions ?? []

  useEffect(() => {
    if (!selectedSessionId && sessions.length > 0) {
      setSelectedSessionId(sessions[0].session_id)
    }
  }, [selectedSessionId, sessions])

  const filters = useMemo(
    () => ({
      status: statusFilter === 'all' ? undefined : statusFilter,
      q: searchQuery.trim() || undefined,
      limit: 100
    }),
    [statusFilter, searchQuery]
  )

  useEffect(() => {
    setExtraRequests([])
    setExtraHasMore(null)
  }, [selectedSessionId, statusFilter, searchQuery])

  const requestsQuery = useRequests(selectedSessionId, filters, backendReady)
  const clearMutation = useClearData()

  const mergedRequests = useMemo(() => {
    const head = requestsQuery.data?.requests ?? []
    if (extraRequests.length === 0) return head
    const seen = new Set(head.map(r => r.id))
    return [...head, ...extraRequests.filter(r => !seen.has(r.id))]
  }, [requestsQuery.data?.requests, extraRequests])

  const hasMore = extraHasMore ?? Boolean(requestsQuery.data?.has_more)

  // Auto-select newest request on session switch or initial load
  useEffect(() => {
    if (mergedRequests.length === 0) {
      setSelectedRequestId(null)
      return
    }
    const stillVisible =
      selectedRequestId != null && mergedRequests.some(req => req.id === selectedRequestId)
    if (!stillVisible) {
      setSelectedRequestId(mergedRequests[0].id)
    }
  }, [mergedRequests, selectedRequestId])

  if (healthLoading) {
    return (
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          width: '100%',
          height: '100%'
        }}
      >
        <GlyphSpinner />
      </div>
    )
  }

  if (!backendReady) {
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
    setSelectedRequestId(null)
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
  }

  const handleLoadMore = async () => {
    if (!selectedSessionId || mergedRequests.length === 0 || loadingMore) return
    const oldest = mergedRequests[mergedRequests.length - 1]
    setLoadingMore(true)
    try {
      const page = await fetchRequests(selectedSessionId, { ...filters, beforeId: oldest.id })
      setExtraRequests(prev => [...prev, ...page.requests])
      setExtraHasMore(page.has_more)
    } catch (err) {
      host.notifyError(err, 'Failed to load older requests')
    } finally {
      setLoadingMore(false)
    }
  }

  const handleClearSession = () => {
    if (!selectedSessionId) return
    clearMutation.mutate(selectedSessionId, {
      onSuccess: () => {
        setSelectedRequestId(null)
        setExtraRequests([])
        setExtraHasMore(null)
      },
      onError: err => host.notifyError(err, 'Failed to clear session logs')
    })
  }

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
        hasMore={hasMore}
        isLoading={requestsQuery.isLoading}
        isLoadingMore={loadingMore}
        selectedId={selectedRequestId}
        statusFilter={statusFilter}
        searchQuery={searchQuery}
        collapsed={requestsCollapsed}
        onToggleCollapse={() => setRequestsCollapsed(prev => !prev)}
        onStatusChange={setStatusFilter}
        onSearchChange={setSearchQuery}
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
          <RequestDetail requestId={selectedRequestId} tab={detailTab} onTabChange={setDetailTab} />
        )}
      </div>
    </div>
  )
}
