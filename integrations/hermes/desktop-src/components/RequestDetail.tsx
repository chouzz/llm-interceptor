import { useMemo } from 'react'
import {
  Badge,
  EmptyState,
  Skeleton,
  StatusDot,
  Tabs,
  TabsList,
  TabsTrigger
} from '@hermes/plugin-sdk'

import { formatDuration, formatTokens, getContext } from '../api'
import { normalizeConversation } from '../normalize'
import { useRequestDetail } from '../queries'
import { JsonView } from './JsonView'
import { MessageView } from './MessageView'
import { SystemView } from './SystemView'
import { ToolsView } from './ToolsView'
import { UsageView } from './UsageView'
import { PANE_COLUMN_STYLE, PANE_HEADER_STYLE, PANE_SCROLL_BODY_STYLE } from './styles'

export type DetailTab = 'chat' | 'system' | 'tools' | 'usage' | 'raw'

const VALID_TABS = new Set<DetailTab>(['chat', 'system', 'tools', 'usage', 'raw'])

export function parseDetailTab(value: unknown): DetailTab {
  return typeof value === 'string' && VALID_TABS.has(value as DetailTab)
    ? (value as DetailTab)
    : 'chat'
}

interface RequestDetailProps {
  requestId: number | null
  requestSeq?: number | null
  tab: DetailTab
  onTabChange: (tab: DetailTab) => void
}

export function RequestDetail({ requestId, requestSeq, tab, onTabChange }: RequestDetailProps) {
  const { data, isLoading, error } = useRequestDetail(requestId)
  const conversation = useMemo(
    () => (data ? normalizeConversation(data.request_json, data.response_json) : null),
    [data]
  )

  if (requestId == null) {
    return (
      <div
        style={{
          ...PANE_COLUMN_STYLE,
          flex: 1,
          alignItems: 'center',
          justifyContent: 'center',
          padding: 24
        }}
      >
        <EmptyState
          title="Select a request"
          description="Pick any request in the middle pane to inspect chat messages, system prompt, tools, usage, and raw JSON."
        />
      </div>
    )
  }

  if (isLoading) {
    return (
      <div style={{ ...PANE_COLUMN_STYLE, flex: 1, gap: 12, padding: 16 }}>
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }

  if (error || !data || !conversation) {
    return (
      <div
        style={{
          ...PANE_COLUMN_STYLE,
          flex: 1,
          alignItems: 'center',
          justifyContent: 'center',
          padding: 24
        }}
      >
        <EmptyState
          title="Request unavailable"
          description="The selected request could not be loaded (it may have been pruned)."
        />
      </div>
    )
  }

  const handleTab = (next: string) => {
    const valid = parseDetailTab(next)
    onTabChange(valid)
    try {
      getContext().storage.set('lastDetailTab', valid)
    } catch {
      // ignore storage errors
    }
  }

  const isError = data.status === 'error'
  const toolDisplayCount = conversation.tools.length || data.tool_count || conversation.toolCount

  return (
    <div style={{ ...PANE_COLUMN_STYLE, flex: 1 }}>
      <div style={{ ...PANE_HEADER_STYLE, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, minWidth: 0, fontSize: 12 }}>
          <StatusDot tone={isError ? 'bad' : 'good'} />
          <span
            style={{
              fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
              color: 'var(--ui-text-tertiary)'
            }}
          >
            #{data.session_seq ?? requestSeq ?? data.id}
          </span>
          <span
            style={{
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
              fontWeight: 600,
              color: 'var(--ui-text-primary)'
            }}
          >
            {data.response_model ?? data.model ?? 'unknown'}
          </span>
          {data.provider && (
            <Badge variant="outline" size="xs">
              {data.provider}
            </Badge>
          )}
          {data.api_mode && (
            <Badge variant="muted" size="xs">
              {data.api_mode}
            </Badge>
          )}
        </div>
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: 10,
            fontSize: 11,
            fontVariantNumeric: 'tabular-nums',
            color: 'var(--ui-text-tertiary)'
          }}
        >
          <span>
            ⬆{formatTokens(data.input_tokens)} ⬇{formatTokens(data.output_tokens)}
          </span>
          <span>{formatDuration(data.duration_ms)}</span>
        </div>
      </div>

      <Tabs
        value={tab}
        onValueChange={handleTab}
        style={{
          display: 'flex',
          flexDirection: 'column',
          flex: 1,
          minHeight: 0,
          gap: 0,
          overflow: 'hidden'
        }}
      >
        <div
          style={{
            padding: '6px 12px',
            borderBottom: '1px solid var(--ui-stroke-secondary)',
            flexShrink: 0
          }}
        >
          <TabsList style={{ height: 28 }}>
            <TabsTrigger value="chat" style={{ height: 22, padding: '0 10px', fontSize: 12 }}>
              Chat ({conversation.messages.length})
            </TabsTrigger>
            <TabsTrigger value="system" style={{ height: 22, padding: '0 10px', fontSize: 12 }}>
              System
            </TabsTrigger>
            <TabsTrigger value="tools" style={{ height: 22, padding: '0 10px', fontSize: 12 }}>
              Tools ({toolDisplayCount})
            </TabsTrigger>
            <TabsTrigger value="usage" style={{ height: 22, padding: '0 10px', fontSize: 12 }}>
              Usage
            </TabsTrigger>
            <TabsTrigger value="raw" style={{ height: 22, padding: '0 10px', fontSize: 12 }}>
              Raw JSON
            </TabsTrigger>
          </TabsList>
        </div>

        <div className="lli-scroll" style={{ ...PANE_SCROLL_BODY_STYLE, padding: 12 }}>
          {tab === 'chat' && (
            <MessageView
              conversation={conversation}
              requestJson={data.request_json}
              responseJson={data.response_json}
              errorJson={data.error_json}
              requestStatus={data.status}
            />
          )}
          {tab === 'system' && (
            <SystemView
              systemPrompt={conversation.systemPrompt}
              truncated={conversation.systemTruncated}
              previewRecovered={conversation.previewRecovered}
            />
          )}
          {tab === 'tools' && (
            <ToolsView
              tools={conversation.tools}
              toolCount={toolDisplayCount}
              truncated={conversation.toolsTruncated}
              previewRecovered={conversation.previewRecovered}
            />
          )}
          {tab === 'usage' && <UsageView detail={data} />}
          {tab === 'raw' && (
            <JsonView
              requestJson={data.request_json}
              responseJson={data.response_json}
              usageJson={data.usage_json}
              errorJson={data.error_json}
            />
          )}
        </div>
      </Tabs>
    </div>
  )
}
