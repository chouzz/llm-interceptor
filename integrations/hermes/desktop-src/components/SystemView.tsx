import { Badge, CopyButton, EmptyState } from '@hermes/plugin-sdk'

import { CARD_BOX_STYLE } from './styles'

interface SystemViewProps {
  systemPrompt: string | null
  truncated: boolean
}

export function SystemView({ systemPrompt, truncated }: SystemViewProps) {
  if (!systemPrompt) {
    return (
      <div style={{ padding: 24 }}>
        <EmptyState
          title="No system prompt"
          description={
            truncated
              ? 'Request payload was truncated upstream by Hermes before the system prompt could be preserved.'
              : 'This request did not include a top-level system or instructions field.'
          }
        />
      </div>
    )
  }

  const lineCount = systemPrompt.split('\n').length

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {truncated && (
        <div
          style={{
            borderRadius: 6,
            border: '1px solid rgba(245, 158, 11, 0.45)',
            backgroundColor: 'rgba(245, 158, 11, 0.1)',
            padding: '8px 10px',
            fontSize: 12,
            color: 'var(--ui-text-primary)'
          }}
        >
          Payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). The text below
          may be incomplete.
        </div>
      )}

      <div
        style={{
          ...CARD_BOX_STYLE,
          backgroundColor: 'var(--ui-bg-secondary)'
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 8,
            marginBottom: 10,
            paddingBottom: 8,
            borderBottom: '1px solid var(--ui-stroke-secondary)'
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <Badge variant="muted" size="xs">
              system
            </Badge>
            <span
              style={{
                fontSize: 11,
                fontVariantNumeric: 'tabular-nums',
                color: 'var(--ui-text-tertiary)'
              }}
            >
              {systemPrompt.length.toLocaleString()} chars · {lineCount.toLocaleString()} lines
            </span>
          </div>
          <CopyButton text={systemPrompt} label="Copy System Prompt" showLabel appearance="inline" />
        </div>

        <pre
          style={{
            margin: 0,
            whiteSpace: 'pre-wrap',
            overflowWrap: 'anywhere',
            fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
            fontSize: 12,
            lineHeight: 1.55,
            color: 'var(--ui-text-primary)'
          }}
        >
          {systemPrompt}
        </pre>
      </div>
    </div>
  )
}
