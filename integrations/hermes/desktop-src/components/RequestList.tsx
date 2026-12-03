import {
  Badge,
  Button,
  EmptyState,
  RowButton,
  SearchField,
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
  hasMore: boolean
  isLoading: boolean
  isLoadingMore: boolean
  selectedId: number | null
  statusFilter: 'all' | 'ok' | 'error'
  searchQuery: string
  collapsed: boolean
  onToggleCollapse: () => void
  onStatusChange: (status: 'all' | 'ok' | 'error') => void
  onSearchChange: (q: string) => void
  onSelect: (id: number) => void
  onRefresh: () => void
  onLoadMore: () => void
  onClearSession: () => void
  isClearing: boolean
}

export function RequestList({
  sessionId,
  requests,
  hasMore,
  isLoading,
  isLoadingMore,
  selectedId,
  statusFilter,
  searchQuery,
  collapsed,
  onToggleCollapse,
  onStatusChange,
  onSearchChange,
  onSelect,
  onRefresh,
  onLoadMore,
  onClearSession,
  isClearing
}: RequestListProps) {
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
          REQUESTS ({requests.length})
        </div>
        <span style={{ height: 20 }} />
      </div>
    )
  }

  const containerStyle = {
    ...PANE_COLUMN_STYLE,
    width: 260,
    flexShrink: 0,
    borderRight: '1px solid var(--ui-stroke-secondary)'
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
              {requests.length}
              {hasMore ? '+' : ''}
            </Badge>
          </div>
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

        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <div style={{ flex: 1, minWidth: 0 }}>
            <SearchField
              placeholder="Filter model / id..."
              value={searchQuery}
              onChange={onSearchChange}
              onClear={() => onSearchChange('')}
              variant="box"
            />
          </div>
          <Select
            value={statusFilter}
            onValueChange={val => onStatusChange(val as 'all' | 'ok' | 'error')}
          >
            <SelectTrigger style={{ height: 28, width: 76, fontSize: 11 }}>
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All</SelectItem>
              <SelectItem value="ok">OK</SelectItem>
              <SelectItem value="error">Error</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>

      <div className="lli-scroll" style={{ ...PANE_SCROLL_BODY_STYLE, padding: 8 }}>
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
            return (
              <RowButton
                key={req.id}
                onClick={() => onSelect(req.id)}
                className="lli-row"
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                  width: '100%',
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
                    width: '100%'
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                    <StatusDot tone={isError ? 'bad' : 'good'} />
                    <span
                      style={{
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        fontSize: 11,
                        fontVariantNumeric: 'tabular-nums',
                        color: 'var(--ui-text-tertiary)',
                        flexShrink: 0
                      }}
                    >
                      #{req.id} {formatTimeClock(req.started_at ?? req.recorded_at)}
                    </span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                    {req.is_auxiliary === 1 && (
                      <Badge variant="warn" size="xs">
                        {req.aux_task ?? 'aux'}
                      </Badge>
                    )}
                    {isError && (
                      <Badge variant="destructive" size="xs">
                        {req.status_code ?? 'err'}
                      </Badge>
                    )}
                  </div>
                </div>

                <div
                  style={{
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    fontSize: 12,
                    fontWeight: 500,
                    color: 'var(--ui-text-primary)',
                    width: '100%'
                  }}
                >
                  {req.response_model ?? req.model ?? 'unknown'}
                </div>

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    width: '100%',
                    fontSize: 11,
                    fontVariantNumeric: 'tabular-nums',
                    color: 'var(--ui-text-tertiary)'
                  }}
                >
                  <span>
                    ⬆{formatTokens(req.input_tokens)} ⬇{formatTokens(req.output_tokens)}
                    {req.finish_reason ? ` · ${req.finish_reason}` : ''}
                  </span>
                  <span>{formatDuration(req.duration_ms)}</span>
                </div>
              </RowButton>
            )
          })}

          {hasMore && (
            <Button
              variant="outline"
              size="sm"
              style={{ marginTop: 4, width: '100%' }}
              disabled={isLoadingMore}
              onClick={onLoadMore}
            >
              {isLoadingMore ? 'Loading...' : 'Load older requests'}
            </Button>
          )}
        </div>
      </div>
    </div>
  )
}
