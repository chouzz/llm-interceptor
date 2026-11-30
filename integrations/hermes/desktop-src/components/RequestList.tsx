import {
  Badge,
  Button,
  EmptyState,
  RowButton,
  ScrollArea,
  SearchField,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
  Skeleton,
  StatusDot,
  cn
} from '@hermes/plugin-sdk'

import { formatDuration, formatTimeClock, formatTokens, type RequestRow } from '../api'

interface RequestListProps {
  sessionId: string | null
  requests: RequestRow[]
  hasMore: boolean
  isLoading: boolean
  isLoadingMore: boolean
  selectedId: number | null
  statusFilter: 'all' | 'ok' | 'error'
  searchQuery: string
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
  onStatusChange,
  onSearchChange,
  onSelect,
  onRefresh,
  onLoadMore,
  onClearSession,
  isClearing
}: RequestListProps) {
  if (!sessionId) {
    return (
      <div className="flex h-full items-center justify-center border-r border-(--ui-stroke-secondary) p-4">
        <EmptyState
          title="Select a session"
          description="Pick a session from the left column to inspect its LLM requests."
        />
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col border-r border-(--ui-stroke-secondary)">
      <div className="flex flex-wrap items-center gap-2 border-b border-(--ui-stroke-secondary) px-3 py-2">
        <div className="min-w-36 flex-1">
          <SearchField
            placeholder="Filter model / request id..."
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
          <SelectTrigger className="h-7 w-24 text-xs">
            <SelectValue placeholder="Status" />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="all">All</SelectItem>
            <SelectItem value="ok">OK</SelectItem>
            <SelectItem value="error">Error</SelectItem>
          </SelectContent>
        </Select>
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

      <ScrollArea className="flex-1">
        <div className="flex flex-col gap-1 p-2">
          {isLoading &&
            Array.from({ length: 8 }).map((_, idx) => (
              <Skeleton key={idx} className="h-12 w-full rounded-md" />
            ))}
          {!isLoading && requests.length === 0 && (
            <div className="px-3 py-8 text-center text-xs text-(--ui-text-tertiary)">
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
                className={cn(
                  'flex w-full flex-col gap-1 rounded-md border border-(--ui-stroke-secondary) px-2.5 py-2 text-left transition-colors',
                  'hover:bg-(--chrome-action-hover)',
                  isError && 'border-destructive/40 bg-destructive/5',
                  active && 'bg-(--ui-bg-quaternary) ring-1 ring-(--ui-accent)'
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <StatusDot tone={isError ? 'bad' : 'good'} />
                    <span className="font-mono text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)">
                      #{req.id} {formatTimeClock(req.started_at ?? req.recorded_at)}
                    </span>
                    <span className="truncate text-xs font-medium text-(--ui-text-primary)">
                      {req.response_model ?? req.model ?? 'unknown'}
                    </span>
                  </div>
                  <div className="flex shrink-0 items-center gap-1">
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

                <div className="flex items-center justify-between text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)">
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
              className="mt-1 w-full"
              disabled={isLoadingMore}
              onClick={onLoadMore}
            >
              {isLoadingMore ? 'Loading...' : 'Load older requests'}
            </Button>
          )}
        </div>
      </ScrollArea>
    </div>
  )
}
