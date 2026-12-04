import { useCallback, useEffect, useRef } from 'react'
import {
  Badge,
  Button,
  EmptyState,
  RowButton,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  StatusDot
} from '@hermes/plugin-sdk'

import { formatDuration, formatTimeClock, formatTokens, type RequestRow } from '../api'
import {
  COLLAPSED_PANE_STYLE,
  PANE_COLUMN_STYLE,
  PANE_HEADER_STYLE,
  PANE_SCROLL_BODY_STYLE
} from './styles'

interface RequestListProps {
  sessionId: string | null
  requests: RequestRow[]
  totalCount: number
  hasMore: boolean
  isLoading: boolean
  isLoadingMore: boolean
  loadMoreError: boolean
  selectedId: number | null
  statusFilter: 'all' | 'ok' | 'error'
  collapsed: boolean
  width?: number
  onToggleCollapse: () => void
  onStatusChange: (status: 'all' | 'ok' | 'error') => void
  onSelect: (id: number) => void
  onRefresh: () => void
  onLoadMore: (force?: boolean) => void
  onClearSession: () => void
  isClearing: boolean
}

export function RequestList({
  sessionId,
  requests,
  totalCount,
  hasMore,
  isLoading,
  isLoadingMore,
  loadMoreError,
  selectedId,
  statusFilter,
  collapsed,
  width = 280,
  onToggleCollapse,
  onStatusChange,
  onSelect,
  onRefresh,
  onLoadMore,
  onClearSession,
  isClearing
}: RequestListProps) {
  const scrollRef = useRef<HTMLDivElement>(null)
  const sentinelRef = useRef<HTMLDivElement>(null)

  const maybeLoadMore = useCallback(() => {
    if (!hasMore || isLoading || isLoadingMore || loadMoreError) return
    onLoadMore(false)
  }, [hasMore, isLoading, isLoadingMore, loadMoreError, onLoadMore])

  useEffect(() => {
    const root = scrollRef.current
    const target = sentinelRef.current
    if (!root || !target || !hasMore || loadMoreError) return

    if (typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      entries => {
        if (entries.some(entry => entry.isIntersecting)) {
          maybeLoadMore()
        }
      },
      { root, rootMargin: '120px' }
    )
    observer.observe(target)
    return () => observer.disconnect()
  }, [hasMore, loadMoreError, maybeLoadMore, requests.length])

  const handleScroll = () => {
    const el = scrollRef.current
    if (!el) return
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 120) {
      maybeLoadMore()
    }
  }

  const badgeCountLabel =
    statusFilter === 'all'
      ? String(totalCount || requests.length)
      : `${requests.length}${hasMore ? '+' : ''}/${totalCount || requests.length}`

  if (collapsed) {
    return (
      <div className="lli-nosel" style={COLLAPSED_PANE_STYLE}>
        <Button
          variant="ghost"
          size="xs"
          title="Expand Requests"
          onClick={onToggleCollapse}
          style={{ width: 26, height: 26, padding: 0 }}
        >
          »
        </Button>
        <div
          style={{
            writingMode: 'vertical-rl',
            transform: 'rotate(180deg)',
            fontSize: 11,
            fontWeight: 600,
            letterSpacing: '0.06em',
            color: 'var(--ui-text-tertiary)',
            userSelect: 'none'
          }}
        >
          REQUESTS ({badgeCountLabel})
        </div>
        <span style={{ height: 20 }} />
      </div>
    )
  }

  const containerStyle = {
    ...PANE_COLUMN_STYLE,
    width,
    flexShrink: 0
  }

  if (!sessionId) {
    return (
      <div style={containerStyle}>
        <div style={PANE_HEADER_STYLE}>
          <span
            style={{
              fontSize: 11,
              fontWeight: 600,
              letterSpacing: '0.05em',
              textTransform: 'uppercase',
              color: 'var(--ui-text-secondary)'
            }}
          >
            Requests
          </span>
          <Button
            variant="ghost"
            size="xs"
            title="Collapse Requests"
            onClick={onToggleCollapse}
            style={{ width: 22, padding: 0 }}
          >
            «
          </Button>
        </div>
        <div
          style={{
            flex: 1,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            padding: 16
          }}
        >
          <EmptyState
            title="Select a session"
            description="Pick a session from the left column to inspect its LLM requests."
          />
        </div>
      </div>
    )
  }

  return (
    <div style={containerStyle}>
      <div
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: 6,
          padding: '8px 10px',
          borderBottom: '1px solid var(--ui-stroke-secondary)',
          flexShrink: 0
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 6
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span
              style={{
                fontSize: 11,
                fontWeight: 600,
                letterSpacing: '0.05em',
                textTransform: 'uppercase',
                color: 'var(--ui-text-secondary)'
              }}
            >
              Requests
            </span>
            <Badge variant="muted" size="xs">
              {badgeCountLabel}
            </Badge>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <Button
              variant="ghost"
              size="xs"
              title="Collapse Requests"
              onClick={onToggleCollapse}
              style={{ width: 22, padding: 0 }}
            >
              «
            </Button>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
          <Select
            value={statusFilter}
            onValueChange={val => onStatusChange(val as 'all' | 'ok' | 'error')}
          >
            <SelectTrigger style={{ height: 26, width: 92, fontSize: 11 }}>
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All</SelectItem>
              <SelectItem value="ok">OK</SelectItem>
              <SelectItem value="error">Error</SelectItem>
            </SelectContent>
          </Select>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <Button variant="outline" size="xs" onClick={onRefresh}>
              Refresh
            </Button>
            <Button
              variant="ghost"
              size="xs"
              disabled={isClearing || requests.length === 0}
              onClick={onClearSession}
            >
              Clear
            </Button>
          </div>
        </div>
      </div>

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        className="lli-scroll"
        style={{ ...PANE_SCROLL_BODY_STYLE, padding: 8 }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isLoading &&
            Array.from({ length: 8 }).map((_, idx) => (
              <Skeleton key={idx} className="h-12 w-full rounded-md" />
            ))}
          {!isLoading && requests.length === 0 && (
            <div
              style={{
                padding: '32px 12px',
                textAlign: 'center',
                fontSize: 12,
                color: 'var(--ui-text-tertiary)'
              }}
            >
              No requests match the current filter.
            </div>
          )}
          {requests.map(req => {
            const active = selectedId === req.id
            const isError = req.status === 'error'
            const toolCallCount = req.assistant_tool_call_count ?? 0
            const seqNumber = req.session_seq ?? req.id
            const auxLabel = req.aux_task ?? 'aux'

            return (
              <RowButton
                key={req.id}
                onClick={() => onSelect(req.id)}
                className="lli-row"
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 5,
                  width: '100%',
                  minWidth: 0,
                  overflow: 'hidden',
                  borderRadius: 6,
                  border: active
                    ? '1px solid var(--ui-accent)'
                    : isError
                      ? '1px solid rgba(239, 68, 68, 0.45)'
                      : '1px solid var(--ui-stroke-secondary)',
                  backgroundColor: active
                    ? 'var(--ui-bg-quaternary)'
                    : isError
                      ? 'rgba(239, 68, 68, 0.06)'
                      : 'transparent',
                  padding: '8px 10px',
                  textAlign: 'left',
                  cursor: 'pointer'
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 6,
                    width: '100%',
                    minWidth: 0
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 6,
                      minWidth: 0,
                      overflow: 'hidden'
                    }}
                  >
                    <StatusDot tone={isError ? 'bad' : 'good'} />
                    <span
                      style={{
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        fontSize: 12,
                        fontWeight: 600,
                        fontVariantNumeric: 'tabular-nums',
                        color: 'var(--ui-text-primary)',
                        flexShrink: 0,
                        whiteSpace: 'nowrap'
                      }}
                    >
                      #{seqNumber}
                    </span>
                    <span
                      style={{
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        fontSize: 11,
                        fontVariantNumeric: 'tabular-nums',
                        color: 'var(--ui-text-tertiary)',
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap'
                      }}
                    >
                      {formatTimeClock(req.started_at ?? req.recorded_at)}
                    </span>
                  </div>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 4,
                      flexShrink: 0,
                      whiteSpace: 'nowrap'
                    }}
                  >
                    {isError && (
                      <Badge variant="destructive" size="xs">
                        {req.status_code ?? 'err'}
                      </Badge>
                    )}
                    <span
                      style={{
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        fontSize: 11,
                        fontVariantNumeric: 'tabular-nums',
                        color: 'var(--ui-text-tertiary)'
                      }}
                    >
                      {formatDuration(req.duration_ms)}
                    </span>
                  </div>
                </div>

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 6,
                    width: '100%',
                    minWidth: 0,
                    fontSize: 11,
                    fontVariantNumeric: 'tabular-nums',
                    color: 'var(--ui-text-tertiary)'
                  }}
                >
                  <span style={{ flexShrink: 0, whiteSpace: 'nowrap' }}>
                    ⬆{formatTokens(req.input_tokens)} ⬇{formatTokens(req.output_tokens)}
                  </span>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'flex-end',
                      gap: 4,
                      minWidth: 0,
                      overflow: 'hidden'
                    }}
                  >
                    {req.is_auxiliary === 1 && (
                      <Badge
                        variant="warn"
                        size="xs"
                        title={auxLabel}
                        style={{ maxWidth: '100%', minWidth: 0 }}
                      >
                        <span
                          style={{
                            display: 'block',
                            overflow: 'hidden',
                            textOverflow: 'ellipsis',
                            whiteSpace: 'nowrap'
                          }}
                        >
                          {auxLabel}
                        </span>
                      </Badge>
                    )}
                    {toolCallCount > 0 && (
                      <Badge
                        variant="warn"
                        size="xs"
                        style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
                      >
                        {toolCallCount} tool{toolCallCount > 1 ? 's' : ''}
                      </Badge>
                    )}
                    {req.finish_reason && toolCallCount === 0 && (
                      <span
                        title={req.finish_reason}
                        style={{
                          minWidth: 0,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap'
                        }}
                      >
                        {req.finish_reason}
                      </span>
                    )}
                  </div>
                </div>
              </RowButton>
            )
          })}

          {hasMore && (
            <div
              ref={sentinelRef}
              style={{
                padding: '8px 4px',
                textAlign: 'center',
                fontSize: 11,
                color: 'var(--ui-text-tertiary)'
              }}
            >
              {isLoadingMore ? (
                'Loading older requests...'
              ) : loadMoreError ? (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6 }}>
                  <span style={{ color: '#ef4444' }}>Failed to load more.</span>
                  <Button variant="outline" size="xs" onClick={() => onLoadMore(true)}>
                    Retry
                  </Button>
                </div>
              ) : (
                `Scroll to load more (${requests.length}/${totalCount})`
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
