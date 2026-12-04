import { Badge, Button, EmptyState, Skeleton, StatusDot } from '@hermes/plugin-sdk'

import { useDiagnostics } from '../queries'
import { HoverCopyButton } from './HoverCopyButton'
import { CARD_BOX_STYLE, PANE_COLUMN_STYLE, PANE_HEADER_STYLE, PANE_SCROLL_BODY_STYLE } from './styles'

interface DiagnosticsViewProps {
  onClose?: () => void
}

function formatBytes(bytes: number | undefined): string {
  if (bytes == null || Number.isNaN(bytes)) return '—'
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${bytes} B`
}

export function DiagnosticsView({ onClose }: DiagnosticsViewProps) {
  const { data, isLoading, isFetching, error, refetch } = useDiagnostics(true, 100)

  const reportText = data ? JSON.stringify(data, null, 2) : ''
  const health = data?.health
  const hookEntries = health?.hook_counts ? Object.entries(health.hook_counts) : []

  return (
    <div style={PANE_COLUMN_STYLE}>
      <div style={PANE_HEADER_STYLE}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <StatusDot tone={health?.ok ? (health.last_error ? 'warn' : 'good') : 'bad'} />
          <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ui-text-primary)' }}>
            Plugin Diagnostics
          </span>
          {health?.version && (
            <Badge variant="muted" size="xs">
              v{health.version}
            </Badge>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {data && (
            <HoverCopyButton text={reportText} label="Copy diagnostic report" alwaysVisible />
          )}
          <Button variant="outline" size="xs" disabled={isFetching} onClick={() => void refetch()}>
            {isFetching ? 'Refreshing...' : 'Refresh'}
          </Button>
          {onClose && (
            <Button variant="ghost" size="xs" onClick={onClose}>
              Back to Request
            </Button>
          )}
        </div>
      </div>

      <div className="lli-scroll" style={{ ...PANE_SCROLL_BODY_STYLE, padding: 12 }}>
        {isLoading && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <Skeleton className="h-16 w-full" />
            <Skeleton className="h-24 w-full" />
            <Skeleton className="h-48 w-full" />
          </div>
        )}

        {!isLoading && (error || !data || !health) && (
          <EmptyState
            title="Diagnostics unavailable"
            description="Could not load /diagnostics from the Hermes plugin API."
          />
        )}

        {!isLoading && health && data && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 12, fontSize: 12 }}>
            {health.last_error && (
              <div
                style={{
                  borderRadius: 6,
                  border: '1px solid rgba(239, 68, 68, 0.45)',
                  backgroundColor: 'rgba(239, 68, 68, 0.08)',
                  padding: '8px 10px'
                }}
              >
                <div style={{ fontWeight: 600, color: '#ef4444', marginBottom: 4 }}>
                  Last Recorded Error
                </div>
                <div
                  style={{
                    fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                    fontSize: 11,
                    overflowWrap: 'anywhere',
                    color: 'var(--ui-text-primary)'
                  }}
                >
                  {health.last_error}
                </div>
              </div>
            )}

            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
                gap: 8
              }}
            >
              <div style={CARD_BOX_STYLE}>
                <div style={{ fontSize: 11, color: 'var(--ui-text-tertiary)' }}>Rows</div>
                <div style={{ marginTop: 2, fontSize: 14, fontWeight: 600 }}>{health.rows}</div>
              </div>
              <div style={CARD_BOX_STYLE}>
                <div style={{ fontSize: 11, color: 'var(--ui-text-tertiary)' }}>DB Size</div>
                <div style={{ marginTop: 2, fontSize: 14, fontWeight: 600 }}>
                  {formatBytes(health.db_bytes)}
                </div>
              </div>
              <div style={CARD_BOX_STYLE}>
                <div style={{ fontSize: 11, color: 'var(--ui-text-tertiary)' }}>Dropped</div>
                <div style={{ marginTop: 2, fontSize: 14, fontWeight: 600 }}>
                  {health.dropped_pending} / {health.dropped_rows}
                </div>
              </div>
              <div style={CARD_BOX_STYLE}>
                <div style={{ fontSize: 11, color: 'var(--ui-text-tertiary)' }}>API PID</div>
                <div style={{ marginTop: 2, fontSize: 14, fontWeight: 600 }}>
                  {health.pid ?? '—'}
                </div>
              </div>
            </div>

            <div style={CARD_BOX_STYLE}>
              <div style={{ fontWeight: 600, marginBottom: 8, color: 'var(--ui-text-primary)' }}>
                Runtime Paths
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 11 }}>
                {[
                  ['Data Dir', health.data_dir],
                  ['SQLite DB', health.db_path],
                  ['Log File', health.log_path],
                  ['Payload Cap', health.payload_max_chars ?? '50000 (default)']
                ].map(([label, value]) => (
                  <div
                    key={String(label)}
                    className="lli-copy-scope"
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 8
                    }}
                  >
                    <span style={{ color: 'var(--ui-text-tertiary)', width: 76, flexShrink: 0 }}>
                      {label}
                    </span>
                    <span
                      style={{
                        flex: 1,
                        minWidth: 0,
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        overflowWrap: 'anywhere',
                        color: 'var(--ui-text-primary)'
                      }}
                    >
                      {value ?? '—'}
                    </span>
                    {value && <HoverCopyButton text={value} label={`Copy ${String(label)}`} />}
                  </div>
                ))}
              </div>
            </div>

            {hookEntries.length > 0 && (
              <div style={CARD_BOX_STYLE}>
                <div style={{ fontWeight: 600, marginBottom: 8, color: 'var(--ui-text-primary)' }}>
                  Hook Counters (persisted across processes)
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {hookEntries.map(([name, count]) => (
                    <Badge key={name} variant={count > 0 ? 'default' : 'muted'} size="xs">
                      {name}: {count}
                    </Badge>
                  ))}
                </div>
              </div>
            )}

            <div className="lli-copy-scope" style={CARD_BOX_STYLE}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  marginBottom: 8
                }}
              >
                <span style={{ fontWeight: 600, color: 'var(--ui-text-primary)' }}>
                  plugin.log (last {data.log_tail.length} lines)
                </span>
                {data.log_tail.length > 0 && (
                  <HoverCopyButton text={data.log_tail.join('\n')} label="Copy log" />
                )}
              </div>
              {data.log_tail.length === 0 ? (
                <div style={{ fontSize: 11, color: 'var(--ui-text-tertiary)' }}>
                  Log file is empty or has not been created yet.
                </div>
              ) : (
                <pre
                  className="lli-scroll"
                  style={{
                    margin: 0,
                    maxHeight: 280,
                    overflowY: 'auto',
                    overflowX: 'auto',
                    padding: 8,
                    borderRadius: 4,
                    border: '1px solid var(--ui-stroke-secondary)',
                    backgroundColor: 'var(--ui-bg-quaternary, rgba(128,128,128,0.08))',
                    fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                    fontSize: 11,
                    lineHeight: 1.45,
                    color: 'var(--ui-text-secondary)'
                  }}
                >
                  {data.log_tail.join('\n')}
                </pre>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
