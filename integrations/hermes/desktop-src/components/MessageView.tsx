import { useState, type CSSProperties } from 'react'
import { Badge, Button, EmptyState } from '@hermes/plugin-sdk'

import type { NormalizedConversation, NormalizedMessage } from '../normalize'

const COLLAPSE_THRESHOLD = 2000

interface MessageViewProps {
  conversation: NormalizedConversation
  requestJson: unknown
  responseJson: unknown
}

function CollapsibleText({ text, mono, style }: { text: string; mono?: boolean; style?: CSSProperties }) {
  const [expanded, setExpanded] = useState(false)
  const needsFold = text.length > COLLAPSE_THRESHOLD
  const shown = needsFold && !expanded ? `${text.slice(0, COLLAPSE_THRESHOLD)}...` : text

  return (
    <div>
      <div
        style={{
          fontSize: mono ? 11 : 12,
          lineHeight: 1.55,
          overflowWrap: 'anywhere',
          whiteSpace: 'pre-wrap',
          fontFamily: mono
            ? 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)'
            : undefined,
          color: 'var(--ui-text-primary)',
          ...style
        }}
      >
        {shown}
      </div>
      {needsFold && (
        <Button
          variant="ghost"
          size="xs"
          style={{ marginTop: 4, height: 22, padding: '0 6px', fontSize: 11 }}
          onClick={() => setExpanded(prev => !prev)}
        >
          {expanded ? 'Collapse' : `Show all (${text.length.toLocaleString()} chars)`}
        </Button>
      )}
    </div>
  )
}

function MessageCard({ msg }: { msg: NormalizedMessage }) {
  const [openToolArgs, setOpenToolArgs] = useState<Record<number, boolean>>({})
  const [openThinking, setOpenThinking] = useState(false)

  const cardStyle: CSSProperties =
    msg.role === 'user'
      ? {
          marginLeft: 24,
          borderRadius: 6,
          border: '1px solid var(--ui-accent)',
          backgroundColor: 'var(--ui-bg-quaternary, rgba(59, 130, 246, 0.08))',
          padding: 10
        }
      : msg.role === 'tool'
        ? {
            borderRadius: 6,
            border: '1px solid var(--ui-stroke-secondary)',
            backgroundColor: 'var(--ui-bg-quaternary, rgba(128, 128, 128, 0.06))',
            padding: 10
          }
        : {
            marginRight: 24,
            borderRadius: 6,
            border: '1px solid var(--ui-stroke-secondary)',
            backgroundColor: 'var(--ui-bg-secondary)',
            padding: 10
          }

  return (
    <div style={cardStyle}>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginBottom: 6
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <Badge variant={msg.role === 'user' ? 'default' : 'muted'} size="xs">
            {msg.role}
          </Badge>
          {msg.toolCallId && (
            <span
              style={{
                fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                fontSize: 10,
                color: 'var(--ui-text-tertiary)'
              }}
            >
              {msg.toolCallId}
            </span>
          )}
        </div>
        {msg.source === 'response' && (
          <Badge variant="success" size="xs">
            response
          </Badge>
        )}
      </div>

      {msg.thinking && (
        <div
          style={{
            marginBottom: 8,
            borderRadius: 4,
            border: '1px solid var(--ui-stroke-secondary)',
            backgroundColor: 'var(--ui-bg-quaternary, rgba(128, 128, 128, 0.06))',
            padding: '6px 8px'
          }}
        >
          <button
            type="button"
            onClick={() => setOpenThinking(prev => !prev)}
            style={{
              background: 'none',
              border: 'none',
              padding: 0,
              cursor: 'pointer',
              fontSize: 11,
              fontWeight: 500,
              color: 'var(--ui-text-tertiary)'
            }}
          >
            {openThinking
              ? '▾ Thinking'
              : `▸ Thinking (${msg.thinking.length.toLocaleString()} chars)`}
          </button>
          {openThinking && (
            <CollapsibleText
              text={msg.thinking}
              style={{ marginTop: 6, color: 'var(--ui-text-secondary)' }}
            />
          )}
        </div>
      )}

      {msg.text && <CollapsibleText text={msg.text} />}

      {msg.toolCalls && msg.toolCalls.length > 0 && (
        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {msg.toolCalls.map((tc, idx) => {
            const isOpen = Boolean(openToolArgs[idx])
            return (
              <div
                key={`${tc.name}-${idx}`}
                style={{
                  borderRadius: 4,
                  border: '1px solid var(--ui-stroke-secondary)',
                  backgroundColor: 'var(--ui-bg-quaternary, rgba(128, 128, 128, 0.06))',
                  padding: '6px 8px'
                }}
              >
                <button
                  type="button"
                  onClick={() => setOpenToolArgs(prev => ({ ...prev, [idx]: !prev[idx] }))}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    width: '100%',
                    background: 'none',
                    border: 'none',
                    padding: 0,
                    cursor: 'pointer',
                    textAlign: 'left',
                    fontSize: 12,
                    fontWeight: 500,
                    color: 'var(--ui-text-primary)'
                  }}
                >
                  <span
                    style={{
                      fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)'
                    }}
                  >
                    {isOpen ? '▾' : '▸'} {tc.name}
                  </span>
                  {tc.id && (
                    <span
                      style={{
                        fontFamily:
                          'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                        fontSize: 10,
                        color: 'var(--ui-text-tertiary)'
                      }}
                    >
                      {tc.id}
                    </span>
                  )}
                </button>
                {isOpen && (
                  <pre
                    className="lli-scroll"
                    style={{
                      margin: '6px 0 0 0',
                      overflowX: 'auto',
                      fontFamily:
                        'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                      fontSize: 11,
                      color: 'var(--ui-text-secondary)'
                    }}
                  >
                    {typeof tc.args === 'string' ? tc.args : JSON.stringify(tc.args, null, 2)}
                  </pre>
                )}
              </div>
            )
          })}
        </div>
      )}

      {msg.toolResults && msg.toolResults.length > 0 && (
        <div style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 6 }}>
          {msg.toolResults.map((tr, idx) => (
            <div
              key={`${tr.toolUseId ?? 'res'}-${idx}`}
              style={{
                borderRadius: 4,
                border: '1px solid var(--ui-stroke-secondary)',
                backgroundColor: 'var(--ui-bg-quaternary, rgba(128, 128, 128, 0.05))',
                padding: '6px 8px'
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                  marginBottom: 4,
                  fontSize: 11,
                  color: 'var(--ui-text-tertiary)'
                }}
              >
                <Badge variant={tr.isError ? 'destructive' : 'outline'} size="xs">
                  tool_result
                </Badge>
                {tr.toolUseId && (
                  <span
                    style={{
                      fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)'
                    }}
                  >
                    {tr.toolUseId}
                  </span>
                )}
              </div>
              <CollapsibleText text={tr.content} mono />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export function MessageView({ conversation, requestJson, responseJson }: MessageViewProps) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {conversation.messagesTruncated && (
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
          {conversation.previewRecovered
            ? 'Recovered partial messages from Hermes truncated preview (strings capped at 1,000 chars, total at HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes for full payloads.'
            : 'Payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw JSON tab for the truncated preview or set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env.'}
        </div>
      )}

      {!conversation.recognized && (
        <div
          style={{
            borderRadius: 6,
            border: '1px solid var(--ui-stroke-secondary)',
            padding: 12,
            fontSize: 12,
            color: 'var(--ui-text-secondary)'
          }}
        >
          <div style={{ marginBottom: 8, fontWeight: 500 }}>
            Unrecognized message payload shape — inspect the Raw JSON tab for full payload.
          </div>
          <pre
            className="lli-scroll"
            style={{
              margin: 0,
              overflowX: 'auto',
              fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
              fontSize: 11,
              color: 'var(--ui-text-tertiary)'
            }}
          >
            {JSON.stringify({ request: requestJson, response: responseJson }, null, 2)}
          </pre>
        </div>
      )}

      {conversation.recognized && conversation.messages.length === 0 && (
        <div style={{ padding: 16 }}>
          <EmptyState
            title="No non-system messages"
            description="Check the System, Tools, or Raw JSON tabs for request details."
          />
        </div>
      )}

      {conversation.messages.map((msg, idx) => (
        <MessageCard key={idx} msg={msg} />
      ))}
    </div>
  )
}
