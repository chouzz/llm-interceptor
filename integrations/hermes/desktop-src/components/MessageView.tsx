import { useState } from 'react'
import { Badge, Button, cn } from '@hermes/plugin-sdk'

import { normalizeConversation, type NormalizedMessage } from '../normalize'

const COLLAPSE_THRESHOLD = 2000

interface MessageViewProps {
  requestJson: unknown
  responseJson: unknown
}

function CollapsibleText({ text, className }: { text: string; className?: string }) {
  const [expanded, setExpanded] = useState(false)
  const needsFold = text.length > COLLAPSE_THRESHOLD
  const shown = needsFold && !expanded ? `${text.slice(0, COLLAPSE_THRESHOLD)}...` : text

  return (
    <div>
      <div className={cn('text-xs leading-relaxed break-words whitespace-pre-wrap', className)}>
        {shown}
      </div>
      {needsFold && (
        <Button
          variant="ghost"
          size="xs"
          className="mt-1 h-5 px-1.5 text-[0.6875rem]"
          onClick={() => setExpanded(prev => !prev)}
        >
          {expanded ? 'Collapse' : `Show all (${text.length} chars)`}
        </Button>
      )}
    </div>
  )
}

function MessageCard({ msg }: { msg: NormalizedMessage }) {
  const [openToolArgs, setOpenToolArgs] = useState<Record<number, boolean>>({})
  const [openThinking, setOpenThinking] = useState(false)

  const roleStyle =
    msg.role === 'user'
      ? 'ml-6 border-(--ui-accent)/35 bg-(--ui-accent)/8'
      : msg.role === 'tool'
        ? 'border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/50'
        : 'mr-6 border-(--ui-stroke-secondary) bg-(--ui-bg-secondary)'

  return (
    <div className={cn('rounded-md border p-2.5', roleStyle)}>
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <Badge variant={msg.role === 'user' ? 'default' : 'muted'} size="xs">
            {msg.role}
          </Badge>
          {msg.toolCallId && (
            <span className="font-mono text-[0.65rem] text-(--ui-text-tertiary)">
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
        <div className="mb-2 rounded border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/40 px-2 py-1.5">
          <button
            type="button"
            className="text-[0.6875rem] font-medium text-(--ui-text-tertiary) hover:text-(--ui-text-primary)"
            onClick={() => setOpenThinking(prev => !prev)}
          >
            {openThinking ? '▾ Thinking' : `▸ Thinking (${msg.thinking.length} chars)`}
          </button>
          {openThinking && (
            <CollapsibleText text={msg.thinking} className="mt-1 text-(--ui-text-secondary)" />
          )}
        </div>
      )}

      {msg.text && <CollapsibleText text={msg.text} className="text-(--ui-text-primary)" />}

      {msg.toolCalls && msg.toolCalls.length > 0 && (
        <div className="mt-2 flex flex-col gap-1.5">
          {msg.toolCalls.map((tc, idx) => {
            const isOpen = Boolean(openToolArgs[idx])
            return (
              <div
                key={`${tc.name}-${idx}`}
                className="rounded border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/40 px-2 py-1.5"
              >
                <button
                  type="button"
                  className="flex w-full items-center justify-between text-left text-xs font-medium text-(--ui-text-primary)"
                  onClick={() => setOpenToolArgs(prev => ({ ...prev, [idx]: !prev[idx] }))}
                >
                  <span className="font-mono">
                    {isOpen ? '▾' : '▸'} {tc.name}
                  </span>
                  {tc.id && (
                    <span className="font-mono text-[0.65rem] text-(--ui-text-tertiary)">
                      {tc.id}
                    </span>
                  )}
                </button>
                {isOpen && (
                  <pre className="mt-1.5 overflow-x-auto font-mono text-[0.6875rem] text-(--ui-text-secondary)">
                    {typeof tc.args === 'string' ? tc.args : JSON.stringify(tc.args, null, 2)}
                  </pre>
                )}
              </div>
            )
          })}
        </div>
      )}

      {msg.toolResults && msg.toolResults.length > 0 && (
        <div className="mt-2 flex flex-col gap-1.5">
          {msg.toolResults.map((tr, idx) => (
            <div
              key={`${tr.toolUseId ?? 'res'}-${idx}`}
              className="rounded border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/30 px-2 py-1.5"
            >
              <div className="mb-1 flex items-center gap-1.5 text-[0.6875rem] text-(--ui-text-tertiary)">
                <Badge variant={tr.isError ? 'destructive' : 'outline'} size="xs">
                  tool_result
                </Badge>
                {tr.toolUseId && <span className="font-mono">{tr.toolUseId}</span>}
              </div>
              <CollapsibleText text={tr.content} className="font-mono text-[0.6875rem]" />
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

export function MessageView({ requestJson, responseJson }: MessageViewProps) {
  const [showSystem, setShowSystem] = useState(false)
  const parsed = normalizeConversation(requestJson, responseJson)

  return (
    <div className="flex flex-col gap-2.5">
      {parsed.truncated && (
        <div className="rounded-md border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-(--ui-text-primary)">
          Payload was truncated upstream by Hermes (HERMES_PLUGIN_PAYLOAD_MAX_CHARS). Check Raw tab
          for the truncated preview or increase HERMES_PLUGIN_PAYLOAD_MAX_CHARS in ~/.hermes/.env.
        </div>
      )}

      {parsed.systemPrompt && (
        <div className="rounded-md border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary)/50 px-3 py-2">
          <button
            type="button"
            className="flex w-full items-center justify-between text-left text-xs font-medium text-(--ui-text-secondary)"
            onClick={() => setShowSystem(prev => !prev)}
          >
            <span>{showSystem ? '▾ System Prompt' : '▸ System Prompt'}</span>
            <span className="text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)">
              {parsed.systemPrompt.length} chars · {parsed.toolCount} tools
            </span>
          </button>
          {showSystem && (
            <CollapsibleText
              text={parsed.systemPrompt}
              className="mt-2 text-(--ui-text-primary)"
            />
          )}
        </div>
      )}

      {!parsed.recognized && (
        <div className="rounded-md border border-(--ui-stroke-secondary) p-3 text-xs text-(--ui-text-secondary)">
          <div className="mb-2 font-medium">
            Unrecognized message payload shape — inspect the Raw tab for full JSON.
          </div>
          <pre className="overflow-x-auto font-mono text-[0.6875rem] text-(--ui-text-tertiary)">
            {JSON.stringify({ request: requestJson, response: responseJson }, null, 2)}
          </pre>
        </div>
      )}

      {parsed.messages.map((msg, idx) => (
        <MessageCard key={idx} msg={msg} />
      ))}
    </div>
  )
}
