import { Badge, RowButton, ScrollArea, Skeleton, StatusDot, cn, relativeTime } from '@hermes/plugin-sdk'

import { formatTokens, type SessionSummary } from '../api'

interface SessionListProps {
  sessions: SessionSummary[]
  selectedId: string | null
  isLoading: boolean
  onSelect: (sessionId: string) => void
}

export function SessionList({ sessions, selectedId, isLoading, onSelect }: SessionListProps) {
  return (
    <div className="flex h-full flex-col border-r border-(--ui-stroke-secondary)">
      <div className="flex items-center justify-between border-b border-(--ui-stroke-secondary) px-3 py-2">
        <span className="text-xs font-semibold tracking-wide text-(--ui-text-secondary) uppercase">
          Sessions
        </span>
        <Badge variant="muted" size="xs">
          {sessions.length}
        </Badge>
      </div>
      <ScrollArea className="flex-1">
        <div className="flex flex-col gap-1 p-2">
          {isLoading &&
            Array.from({ length: 6 }).map((_, idx) => (
              <Skeleton key={idx} className="h-14 w-full rounded-md" />
            ))}
          {!isLoading && sessions.length === 0 && (
            <div className="px-2 py-6 text-center text-xs text-(--ui-text-tertiary)">
              No captured sessions yet. Send a message in Hermes to record requests.
            </div>
          )}
          {sessions.map(session => {
            const active = selectedId === session.session_id
            const label = session.session_id ? session.session_id.slice(0, 14) : '(no session)'
            return (
              <RowButton
                key={session.session_id}
                onClick={() => onSelect(session.session_id)}
                className={cn(
                  'flex w-full flex-col gap-1 rounded-md border border-(--ui-stroke-secondary) px-2.5 py-2 text-left transition-colors',
                  'hover:bg-(--chrome-action-hover)',
                  active && 'bg-(--ui-bg-quaternary) ring-1 ring-(--ui-accent)'
                )}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <StatusDot tone={session.error_count > 0 ? 'bad' : 'good'} />
                    <span className="truncate font-mono text-xs font-medium text-(--ui-text-primary)">
                      {label}
                    </span>
                  </div>
                  {session.platform && (
                    <Badge variant="outline" size="xs">
                      {session.platform}
                    </Badge>
                  )}
                </div>

                {session.models.length > 0 && (
                  <div className="flex flex-wrap gap-1">
                    {session.models.slice(0, 2).map(model => (
                      <Badge key={model} variant="muted" size="xs" className="max-w-36 truncate">
                        {model}
                      </Badge>
                    ))}
                    {session.models.length > 2 && (
                      <Badge variant="muted" size="xs">
                        +{session.models.length - 2}
                      </Badge>
                    )}
                  </div>
                )}

                <div className="flex items-center justify-between text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)">
                  <span>
                    {session.request_count} req
                    {session.error_count > 0 ? ` · ${session.error_count} err` : ''}
                  </span>
                  <span>
                    ⬆{formatTokens(session.input_tokens)} ⬇{formatTokens(session.output_tokens)} ·{' '}
                    {session.last_at ? relativeTime(session.last_at * 1000) : '—'}
                  </span>
                </div>
              </RowButton>
            )
          })}
        </div>
      </ScrollArea>
    </div>
  )
}
