import { useState, type CSSProperties } from 'react'
import { Badge, Button, EmptyState } from '@hermes/plugin-sdk'

import {
  formatMessageForCopy,
  formatToolCallArgs,
  formatToolCallForCopy,
  formatToolOutput,
  type NormalizedConversation,
  type NormalizedMessage,
  type NormalizedToolCall,
  type NormalizedToolResult
} from '../normalize'
import { HoverCopyButton } from './HoverCopyButton'

const COLLAPSE_THRESHOLD = 2000

const MONO_FONT = 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)'

interface MessageViewProps {
  conversation: NormalizedConversation
  requestJson: unknown
  responseJson: unknown
  errorJson?: unknown
  requestStatus?: string
}

function CollapsibleText({
  text,
  mono,
  limit = COLLAPSE_THRESHOLD,
  style
}: {
  text: string
  mono?: boolean
  limit?: number
  style?: CSSProperties
}) {
  const [expanded, setExpanded] = useState(false)
  const needsFold = text.length > limit
  const shown = needsFold && !expanded ? `${text.slice(0, limit)}...` : text

  return (
    <div>
      <div
        style={{
          fontSize: mono ? 11.5 : 12.5,
          lineHeight: 1.55,
          overflowWrap: 'anywhere',
          whiteSpace: 'pre-wrap',
          fontFamily: mono ? MONO_FONT : undefined,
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

function SectionDivider({ label, accentColor }: { label: string; accentColor?: string }) {
  const lineColor = accentColor ?? 'var(--ui-stroke-secondary)'
  const textColor = accentColor ?? 'var(--ui-text-tertiary)'
  return (
    <div
      className="lli-nosel"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        gap: 10,
        margin: '6px 0 4px 0',
        fontSize: 10,
        fontWeight: 700,
        letterSpacing: '0.16em',
        textTransform: 'uppercase',
        color: textColor
      }}
    >
      <span style={{ flex: 1, maxWidth: 64, height: 1, backgroundColor: lineColor, opacity: 0.45 }} />
      <span>{label}</span>
      <span style={{ flex: 1, maxWidth: 64, height: 1, backgroundColor: lineColor, opacity: 0.45 }} />
    </div>
  )
}

function SystemBanner({ systemPrompt }: { systemPrompt: string }) {
  const [expanded, setExpanded] = useState(false)

  return (
    <div
      className="lli-copy-scope"
      style={{
        borderRadius: 8,
        border: '1px solid rgba(239, 68, 68, 0.35)',
        backgroundColor: 'rgba(239, 68, 68, 0.05)',
        overflow: 'hidden'
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          padding: '7px 10px',
          backgroundColor: 'rgba(239, 68, 68, 0.1)',
          borderBottom: expanded ? '1px solid rgba(239, 68, 68, 0.25)' : 'none'
        }}
      >
        <button
          type="button"
          onClick={() => setExpanded(prev => !prev)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            flex: 1,
            minWidth: 0,
            background: 'none',
            border: 'none',
            padding: 0,
            cursor: 'pointer',
            textAlign: 'left',
            fontFamily: MONO_FONT,
            fontSize: 11,
            fontWeight: 700,
            letterSpacing: '0.06em',
            textTransform: 'uppercase',
            color: '#ef4444'
          }}
        >
          <span>{expanded ? '▾' : '▸'}</span>
          <span>System Configuration</span>
          <span
            style={{
              fontWeight: 500,
              textTransform: 'none',
              letterSpacing: 0,
              color: 'var(--ui-text-tertiary)'
            }}
          >
            ({systemPrompt.length.toLocaleString()} chars)
          </span>
        </button>
        <HoverCopyButton text={systemPrompt} label="Copy system prompt" />
      </div>
      {expanded && (
        <div
          className="lli-scroll"
          style={{
            padding: 10,
            maxHeight: 280,
            overflowY: 'auto'
          }}
        >
          <CollapsibleText text={systemPrompt} mono />
        </div>
      )}
    </div>
  )
}

function ToolCallCard({ tc }: { tc: NormalizedToolCall }) {
  const [expanded, setExpanded] = useState(true)
  const formattedArgs = formatToolCallArgs(tc.args)
  const copyText = formatToolCallForCopy(tc)

  return (
    <div
      className="lli-copy-scope"
      style={{
        borderRadius: 6,
        border: '1px solid rgba(245, 158, 11, 0.4)',
        backgroundColor: 'rgba(245, 158, 11, 0.06)',
        overflow: 'hidden'
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          padding: '6px 10px',
          backgroundColor: 'rgba(245, 158, 11, 0.13)',
          borderBottom: expanded ? '1px solid rgba(245, 158, 11, 0.25)' : 'none'
        }}
      >
        <button
          type="button"
          onClick={() => setExpanded(prev => !prev)}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            flex: 1,
            minWidth: 0,
            background: 'none',
            border: 'none',
            padding: 0,
            cursor: 'pointer',
            textAlign: 'left',
            fontFamily: MONO_FONT,
            fontSize: 11.5,
            fontWeight: 700,
            color: '#d97706'
          }}
        >
          <span>{expanded ? '▾' : '▸'}</span>
          <span
            style={{
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap'
            }}
          >
            Tool Call: {tc.name}
          </span>
          {tc.id && (
            <span
              style={{
                fontWeight: 400,
                fontSize: 10,
                color: 'var(--ui-text-tertiary)',
                flexShrink: 0
              }}
            >
              {tc.id}
            </span>
          )}
        </button>
        <HoverCopyButton text={copyText} label="Copy tool call" />
      </div>

      {expanded && (
        <div style={{ padding: '8px 10px' }}>
          <div
            className="lli-nosel"
            style={{
              fontSize: 10,
              fontWeight: 600,
              letterSpacing: '0.08em',
              textTransform: 'uppercase',
              color: 'var(--ui-text-tertiary)',
              marginBottom: 4
            }}
          >
            Arguments
          </div>
          <pre
            className="lli-scroll"
            style={{
              margin: 0,
              maxHeight: 360,
              overflowY: 'auto',
              overflowX: 'auto',
              whiteSpace: 'pre-wrap',
              overflowWrap: 'anywhere',
              fontFamily: MONO_FONT,
              fontSize: 11.5,
              lineHeight: 1.5,
              color: 'var(--ui-text-primary)'
            }}
          >
            {formattedArgs}
          </pre>
        </div>
      )}
    </div>
  )
}

function ThinkingBlock({ thinking, defaultOpen }: { thinking: string; defaultOpen: boolean }) {
  const [open, setOpen] = useState(defaultOpen)
  return (
    <div
      className="lli-copy-scope"
      style={{
        borderLeft: '2.5px solid #8b5cf6',
        borderRadius: '0 6px 6px 0',
        backgroundColor: 'rgba(139, 92, 246, 0.08)',
        padding: '6px 10px'
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginBottom: open ? 4 : 0
        }}
      >
        <button
          type="button"
          onClick={() => setOpen(prev => !prev)}
          style={{
            background: 'none',
            border: 'none',
            padding: 0,
            cursor: 'pointer',
            fontSize: 10.5,
            fontWeight: 700,
            letterSpacing: '0.06em',
            textTransform: 'uppercase',
            color: '#8b5cf6'
          }}
        >
          {open ? '▾ Thinking' : `▸ Thinking (${thinking.length.toLocaleString()} chars)`}
        </button>
        <HoverCopyButton text={thinking} label="Copy thinking" />
      </div>
      {open && (
        <div
          className="lli-scroll"
          style={{
            maxHeight: 340,
            overflowY: 'auto'
          }}
        >
          <CollapsibleText
            text={thinking}
            style={{ fontStyle: 'italic', color: 'var(--ui-text-secondary)' }}
          />
        </div>
      )}
    </div>
  )
}

function ToolResultBlock({
  content,
  toolCallId,
  isError
}: {
  content: string
  toolCallId?: string
  isError?: boolean
}) {
  const accent = isError ? '#ef4444' : '#10b981'
  const bg = isError ? 'rgba(239, 68, 68, 0.07)' : 'rgba(16, 185, 129, 0.07)'
  const formattedContent = formatToolOutput(content)

  return (
    <div
      className="lli-copy-scope"
      style={{
        borderLeft: `2.5px solid ${accent}`,
        borderRadius: '0 6px 6px 0',
        backgroundColor: bg,
        padding: '7px 10px'
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginBottom: 4
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, flexWrap: 'wrap' }}>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 700,
              letterSpacing: '0.06em',
              textTransform: 'uppercase',
              color: accent
            }}
          >
            {isError ? 'Tool Result (error)' : 'Tool Result'}
          </span>
          {toolCallId && (
            <span
              style={{
                fontFamily: MONO_FONT,
                fontSize: 10,
                color: 'var(--ui-text-tertiary)'
              }}
            >
              {toolCallId}
            </span>
          )}
        </div>
        {formattedContent && (
          <HoverCopyButton text={formattedContent} label="Copy tool output" />
        )}
      </div>
      <div
        className="lli-scroll"
        style={{
          maxHeight: 360,
          overflowY: 'auto'
        }}
      >
        <CollapsibleText text={formattedContent || '(empty output)'} mono limit={1400} />
      </div>
    </div>
  )
}

function RoleAvatar({ role }: { role: NormalizedMessage['role'] }) {
  const isUser = role === 'user'
  const isTool = role === 'tool'
  const bg = isUser
    ? '#2563eb'
    : isTool
      ? '#10b981'
      : role === 'developer'
        ? '#0ea5e9'
        : '#7c3aed'
  const label = isUser ? 'U' : isTool ? 'T' : role === 'developer' ? 'D' : 'A'
  return (
    <div
      className="lli-nosel"
      style={{
        width: 26,
        height: 26,
        borderRadius: '9999px',
        backgroundColor: bg,
        color: '#ffffff',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        fontSize: 11,
        fontWeight: 700,
        flexShrink: 0,
        marginTop: 4
      }}
    >
      {label}
    </div>
  )
}

function ChatMessageRow({ msg }: { msg: NormalizedMessage }) {
  const isUser = msg.role === 'user'
  const isTool = msg.role === 'tool'
  const isRightAligned = isUser || isTool
  const copyPayload = formatMessageForCopy(msg)

  const bubbleStyle: CSSProperties = isUser
    ? {
        borderRadius: '12px 3px 12px 12px',
        border: '1px solid rgba(37, 99, 235, 0.35)',
        backgroundColor: 'rgba(37, 99, 235, 0.08)',
        padding: '10px 12px',
        minWidth: 0
      }
    : isTool
      ? {
          borderRadius: '12px 3px 12px 12px',
          border: '1px solid rgba(16, 185, 129, 0.38)',
          backgroundColor: 'rgba(16, 185, 129, 0.07)',
          padding: '10px 12px',
          minWidth: 0
        }
      : {
          borderRadius: '3px 12px 12px 12px',
          border:
            msg.source === 'response'
              ? '1px solid rgba(16, 185, 129, 0.45)'
              : '1px solid var(--ui-stroke-secondary)',
          backgroundColor: 'var(--ui-bg-secondary)',
          padding: '10px 12px',
          minWidth: 0
        }

  return (
    <div
      style={{
        display: 'flex',
        width: '100%',
        justifyContent: isRightAligned ? 'flex-end' : 'flex-start'
      }}
    >
      <div
        style={{
          display: 'flex',
          flexDirection: isRightAligned ? 'row-reverse' : 'row',
          alignItems: 'flex-start',
          gap: 8,
          maxWidth: isRightAligned ? '86%' : '90%'
        }}
      >
        <RoleAvatar role={msg.role} />
        <div className="lli-copy-bubble" style={bubbleStyle}>
          <div
            className="lli-copy-bubble-header"
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 10,
              marginBottom: 6
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', minWidth: 0 }}>
              <span
                style={{
                  fontSize: 10.5,
                  fontWeight: 700,
                  letterSpacing: '0.07em',
                  textTransform: 'uppercase',
                  color: isTool ? '#10b981' : 'var(--ui-text-tertiary)'
                }}
              >
                {msg.role}
              </span>
              {isTool && msg.toolName && (
                <Badge variant="outline" size="xs">
                  {msg.toolName}
                </Badge>
              )}
              {isTool && msg.toolCallId && (
                <span
                  style={{
                    fontFamily: MONO_FONT,
                    fontSize: 10,
                    color: 'var(--ui-text-tertiary)'
                  }}
                >
                  {msg.toolCallId}
                </span>
              )}
              {msg.source === 'response' && (
                <Badge variant="success" size="xs">
                  response
                </Badge>
              )}
              {msg.toolCalls && msg.toolCalls.length > 0 && (
                <Badge variant="warn" size="xs">
                  {msg.toolCalls.length} tool{msg.toolCalls.length > 1 ? 's' : ''}
                </Badge>
              )}
            </div>
            {copyPayload && (
              <HoverCopyButton
                text={copyPayload}
                label={isTool ? 'Copy tool output' : 'Copy message'}
              />
            )}
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {msg.thinking && (
              <ThinkingBlock thinking={msg.thinking} defaultOpen={msg.source === 'response'} />
            )}

            {isTool ? (
              <div
                className="lli-scroll"
                style={{
                  maxHeight: 360,
                  overflowY: 'auto'
                }}
              >
                <CollapsibleText
                  text={msg.text ? formatToolOutput(msg.text) : '(empty output)'}
                  mono
                  limit={1400}
                />
              </div>
            ) : (
              msg.text && <CollapsibleText text={msg.text} />
            )}

            {msg.toolCalls && msg.toolCalls.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {msg.toolCalls.map((tc, idx) => (
                  <ToolCallCard key={`${tc.id ?? tc.name}-${idx}`} tc={tc} />
                ))}
              </div>
            )}

            {msg.toolResults && msg.toolResults.length > 0 && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {msg.toolResults.map((tr: NormalizedToolResult, idx: number) => (
                  <ToolResultBlock
                    key={`${tr.toolUseId ?? 'res'}-${idx}`}
                    content={tr.content}
                    toolCallId={tr.toolUseId}
                    isError={tr.isError}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

export function MessageView({
  conversation,
  requestJson,
  responseJson,
  errorJson,
  requestStatus
}: MessageViewProps) {
  const contextMessages = conversation.messages.filter(m => m.source === 'request')
  const responseMessages = conversation.messages.filter(m => m.source === 'response')
  const hasErrorPayload = requestStatus === 'error' || errorJson != null

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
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

      {!conversation.recognized && !hasErrorPayload && (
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
              fontFamily: MONO_FONT,
              fontSize: 11,
              color: 'var(--ui-text-tertiary)'
            }}
          >
            {JSON.stringify({ request: requestJson, response: responseJson }, null, 2)}
          </pre>
        </div>
      )}

      {conversation.systemPrompt && <SystemBanner systemPrompt={conversation.systemPrompt} />}

      {contextMessages.length > 0 && (
        <>
          <SectionDivider label={`Context History (${contextMessages.length})`} />
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {contextMessages.map((msg, idx) => (
              <ChatMessageRow key={`ctx-${idx}`} msg={msg} />
            ))}
          </div>
        </>
      )}

      {(responseMessages.length > 0 || hasErrorPayload || conversation.responseTruncated) && (
        <>
          <SectionDivider
            label={hasErrorPayload && responseMessages.length === 0 ? 'Request Error' : 'Model Response'}
            accentColor={hasErrorPayload && responseMessages.length === 0 ? '#ef4444' : '#10b981'}
          />
          {conversation.responseTruncated && (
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
              {conversation.responsePreviewRecovered
                ? 'Recovered partial response from Hermes truncated preview (incomplete answer; strings capped at HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw JSON or set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 for complete responses.'
                : 'Response payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw JSON tab for details.'}
            </div>
          )}
          {responseMessages.map((msg, idx) => (
            <ChatMessageRow key={`resp-${idx}`} msg={msg} />
          ))}
          {responseMessages.length === 0 && hasErrorPayload && (
            <div
              className="lli-copy-scope"
              style={{
                borderRadius: 8,
                border: '1px solid rgba(239, 68, 68, 0.45)',
                backgroundColor: 'rgba(239, 68, 68, 0.08)',
                padding: 10
              }}
            >
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  marginBottom: 6
                }}
              >
                <Badge variant="destructive" size="xs">
                  error
                </Badge>
                {errorJson != null && (
                  <HoverCopyButton
                    text={JSON.stringify(errorJson, null, 2)}
                    label="Copy error JSON"
                  />
                )}
              </div>
              <pre
                className="lli-scroll"
                style={{
                  margin: 0,
                  overflowX: 'auto',
                  whiteSpace: 'pre-wrap',
                  overflowWrap: 'anywhere',
                  fontFamily: MONO_FONT,
                  fontSize: 11.5,
                  color: 'var(--ui-text-primary)'
                }}
              >
                {errorJson != null
                  ? JSON.stringify(errorJson, null, 2)
                  : 'API request failed without an error payload.'}
              </pre>
            </div>
          )}
        </>
      )}

      {conversation.recognized && conversation.messages.length === 0 && !hasErrorPayload && (
        <div style={{ padding: 16 }}>
          <EmptyState
            title="No messages captured"
            description="Check the System, Tools, or Raw JSON tabs for request details."
          />
        </div>
      )}
    </div>
  )
}
