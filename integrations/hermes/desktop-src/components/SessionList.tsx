import { useMemo, useState } from 'react'
import {
  Badge,
  Button,
  GlyphSpinner,
  RowButton,
  SearchField,
  Skeleton,
  StatusDot,
  relativeTime
} from '@hermes/plugin-sdk'

import { formatTokens, type SessionSummary } from '../api'
import type { LiveSessionStatus } from '../liveSessions'
import {
  COLLAPSED_PANE_STYLE,
  PANE_COLUMN_STYLE,
  PANE_HEADER_STYLE,
  PANE_SCROLL_BODY_STYLE
} from './styles'

interface SessionListProps {
  sessions: SessionSummary[]
  liveStatusBySession?: Record<string, LiveSessionStatus>
  selectedId: string | null
  isLoading: boolean
  collapsed: boolean
  width?: number
  showDiagnostics: boolean
  onToggleCollapse: () => void
  onToggleDiagnostics: () => void
  onSelect: (sessionId: string) => void
}

export function SessionList({
  sessions,
  liveStatusBySession = {},
  selectedId,
  isLoading,
  collapsed,
  width = 240,
  showDiagnostics,
  onToggleCollapse,
  onToggleDiagnostics,
  onSelect
}: SessionListProps) {
  const [searchQuery, setSearchQuery] = useState('')

  const filteredSessions = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return sessions
    return sessions.filter(s => {
      const idMatch = (s.session_id || '').toLowerCase().includes(q)
      const titleMatch = (s.title || '').toLowerCase().includes(q)
      return idMatch || titleMatch
    })
  }, [sessions, searchQuery])

  if (collapsed) {
    return (
      <div className="lli-nosel" style={COLLAPSED_PANE_STYLE}>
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

  const isFiltered = searchQuery.trim().length > 0

  return (
    <div
      style={{
        ...PANE_COLUMN_STYLE,
        width,
        flexShrink: 0
      }}
    >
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
            ...PANE_HEADER_STYLE,
            padding: 0,
            borderBottom: 'none'
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
            <span
              className="lli-nosel"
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
              {isFiltered ? `${filteredSessions.length}/${sessions.length}` : sessions.length}
            </Badge>
          </div>
          <div className="lli-nosel" style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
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

        <SearchField
          placeholder="Search title / session ID..."
          value={searchQuery}
          onChange={setSearchQuery}
          onClear={() => setSearchQuery('')}
          variant="box"
        />
      </div>

      <div className="lli-scroll" style={{ ...PANE_SCROLL_BODY_STYLE, padding: 8 }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          {isLoading &&
            Array.from({ length: 6 }).map((_, idx) => (
              <Skeleton key={idx} className="h-14 w-full rounded-md" />
            ))}
          {!isLoading && filteredSessions.length === 0 && (
            <div
              style={{
                padding: '24px 8px',
                textAlign: 'center',
                fontSize: 12,
                color: 'var(--ui-text-tertiary)'
              }}
            >
              {isFiltered
                ? 'No sessions match your search.'
                : 'No captured sessions yet. Send a message in Hermes to record requests.'}
            </div>
          )}
          {filteredSessions.map(session => {
            const active = selectedId === session.session_id
            const shortId = session.session_id ? session.session_id.slice(0, 14) : '(no session)'
            const displayTitle = session.title?.trim() || shortId
            const hasDistinctTitle = Boolean(session.title?.trim())
            const liveStatus = liveStatusBySession[session.session_id]
            const isRunning = liveStatus === 'working' || liveStatus === 'starting'
            const isWaiting = liveStatus === 'waiting'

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
                  minWidth: 0,
                  overflow: 'hidden',
                  borderRadius: 6,
                  border: active
                    ? '1px solid var(--ui-accent)'
                    : isRunning
                      ? '1px solid rgba(59, 130, 246, 0.45)'
                      : isWaiting
                        ? '1px solid rgba(245, 158, 11, 0.45)'
                        : '1px solid var(--ui-stroke-secondary)',
                  backgroundColor: active
                    ? 'var(--ui-bg-quaternary)'
                    : isRunning
                      ? 'rgba(59, 130, 246, 0.05)'
                      : isWaiting
                        ? 'rgba(245, 158, 11, 0.05)'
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
                    {isRunning ? (
                      <span
                        title={
                          liveStatus === 'starting' ? 'Session starting' : 'Session running'
                        }
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          justifyContent: 'center',
                          width: 12,
                          height: 12,
                          color: '#3b82f6',
                          flexShrink: 0
                        }}
                      >
                        <GlyphSpinner />
                      </span>
                    ) : isWaiting ? (
                      <StatusDot tone="warn" />
                    ) : (
                      <StatusDot tone={session.error_count > 0 ? 'bad' : 'good'} />
                    )}
                    <span
                      title={hasDistinctTitle ? `${session.title} (${session.session_id})` : session.session_id}
                      style={{
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                        fontSize: 12,
                        fontWeight: 600,
                        color: 'var(--ui-text-primary)',
                        fontFamily: hasDistinctTitle
                          ? undefined
                          : 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)'
                      }}
                    >
                      {displayTitle}
                    </span>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                    {liveStatus === 'working' && (
                      <Badge
                        variant="default"
                        size="xs"
                        style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
                      >
                        running
                      </Badge>
                    )}
                    {liveStatus === 'starting' && (
                      <Badge
                        variant="muted"
                        size="xs"
                        style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
                      >
                        starting
                      </Badge>
                    )}
                    {liveStatus === 'waiting' && (
                      <Badge
                        variant="warn"
                        size="xs"
                        style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
                      >
                        waiting
                      </Badge>
                    )}
                    {session.platform && (
                      <Badge
                        variant="outline"
                        size="xs"
                        style={{ flexShrink: 0, whiteSpace: 'nowrap' }}
                      >
                        {session.platform}
                      </Badge>
                    )}
                  </div>
                </div>

                {hasDistinctTitle && (
                  <div
                    title={session.session_id}
                    style={{
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      fontFamily:
                        'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                      fontSize: 10,
                      color: 'var(--ui-text-tertiary)'
                    }}
                  >
                    {shortId}
                  </div>
                )}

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
                    gap: 6,
                    width: '100%',
                    minWidth: 0,
                    fontSize: 11,
                    fontVariantNumeric: 'tabular-nums',
                    color: 'var(--ui-text-tertiary)'
                  }}
                >
                  <span style={{ flexShrink: 0, whiteSpace: 'nowrap' }}>
                    {session.request_count === 0 && (isRunning || isWaiting)
                      ? isWaiting
                        ? 'awaiting input'
                        : 'in progress'
                      : `${session.request_count} req${session.error_count > 0 ? ` · ${session.error_count} err` : ''}`}
                  </span>
                  <span
                    style={{
                      minWidth: 0,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap'
                    }}
                  >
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
