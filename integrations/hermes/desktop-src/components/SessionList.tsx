import { Badge, Button, RowButton, Skeleton, StatusDot, relativeTime } from '@hermes/plugin-sdk'

import { formatTokens, type SessionSummary } from '../api'
import {
  COLLAPSED_PANE_STYLE,
  PANE_COLUMN_STYLE,
  PANE_HEADER_STYLE,
  PANE_SCROLL_BODY_STYLE
} from './styles'

interface SessionListProps {
  sessions: SessionSummary[]
  selectedId: string | null
  isLoading: boolean
  collapsed: boolean
  showDiagnostics: boolean
  onToggleCollapse: () => void
  onToggleDiagnostics: () => void
  onSelect: (sessionId: string) => void
}

export function SessionList({
  sessions,
  selectedId,
  isLoading,
  collapsed,
  showDiagnostics,
  onToggleCollapse,
  onToggleDiagnostics,
  onSelect
}: SessionListProps) {
  if (collapsed) {
    return (
      <div style={COLLAPSED_PANE_STYLE}>
        <Button
          variant="ghost"
          size="xs"
          title="Expand Sessions"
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
          SESSIONS ({sessions.length})
        </div>
        <Button
          variant={showDiagnostics ? 'secondary' : 'ghost'}
          size="xs"
          title="Diagnostics"
          onClick={onToggleDiagnostics}
          style={{ width: 28, height: 24, padding: 0, fontSize: 10 }}
        >
          Diag
        </Button>
      </div>
    )
  }

  return (
    <div
      style={{
        ...PANE_COLUMN_STYLE,
        width: 220,
        flexShrink: 0,
        borderRight: '1px solid var(--ui-stroke-secondary)'
      }}
    >
      <div style={PANE_HEADER_STYLE}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
          <span
            style={{
              fontSize: 11,
              fontWeight: 600,
              letterSpacing: '0.05em',
              textTransform: 'uppercase',
              color: 'var(--ui-text-secondary)'
            }}
          >
            Sessions
          </span>
          <Badge variant="muted" size="xs">
            {sessions.length}
          </Badge>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
          <Button
            variant={showDiagnostics ? 'secondary' : 'ghost'}
            size="xs"
            title="Plugin Diagnostics & Logs"
            onClick={onToggleDiagnostics}
          >
            Diag
          </Button>
          <Button
            variant="ghost"
            size="xs"
            title="Collapse Sessions"
            onClick={onToggleCollapse}
            style={{ width: 22, padding: 0 }}
          >
            «
          </Button>
        </div>
      </div>

      <div className="lli-scroll" style={{ ...PANE_SCROLL_BODY_STYLE, padding: 8 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isLoading &&
            Array.from({ length: 6 }).map((_, idx) => (
              <Skeleton key={idx} className="h-14 w-full rounded-md" />
            ))}
          {!isLoading && sessions.length === 0 && (
            <div
              style={{
                padding: '24px 8px',
                textAlign: 'center',
                fontSize: 12,
                color: 'var(--ui-text-tertiary)'
              }}
            >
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
                className="lli-row"
                style={{
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 4,
                  width: '100%',
                  borderRadius: 6,
                  border: active
                    ? '1px solid var(--ui-accent)'
                    : '1px solid var(--ui-stroke-secondary)',
                  backgroundColor: active ? 'var(--ui-bg-quaternary)' : 'transparent',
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
                    <StatusDot tone={session.error_count > 0 ? 'bad' : 'good'} />
                    <span
                      title={session.session_id}
                      style={{
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        fontSize: 12,
                        fontWeight: 500,
                        color: 'var(--ui-text-primary)'
                      }}
                    >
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
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                    {session.models.slice(0, 2).map(model => (
                      <Badge
                        key={model}
                        variant="muted"
                        size="xs"
                        style={{
                          maxWidth: 140,
                          overflow: 'hidden',
                          textOverflow: 'ellipsis',
                          whiteSpace: 'nowrap'
                        }}
                      >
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
      </div>
    </div>
  )
}
