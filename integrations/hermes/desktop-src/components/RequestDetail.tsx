import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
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

const BASE_SCROLL_PADDING = 12
// Reserve space for two 34px buttons + 8px gap + 16px bottom offset (92px) plus breathing room.
const CHAT_FAB_CLEARANCE = 100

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
  const scrollRef = useRef<HTMLDivElement>(null)
  const [scrollState, setScrollState] = useState({ scrollable: false, atTop: true, atBottom: true })

  const updateScrollState = useCallback(() => {
    const el = scrollRef.current
    if (!el) return
    // Subtract any extra FAB clearance so resizing a long chat larger doesn't keep `scrollable` stuck on.
    const currentPaddingBottom = parseFloat(el.style.paddingBottom) || BASE_SCROLL_PADDING
    const extraBottomPadding = Math.max(0, currentPaddingBottom - BASE_SCROLL_PADDING)
    const scrollable = el.scrollHeight - extraBottomPadding - el.clientHeight > 12
    const atTop = el.scrollTop <= 8
    const atBottom = el.scrollTop + el.clientHeight >= el.scrollHeight - 8
    setScrollState(prev =>
      prev.scrollable === scrollable && prev.atTop === atTop && prev.atBottom === atBottom
        ? prev
        : { scrollable, atTop, atBottom }
    )
  }, [])

  useEffect(() => {
    const el = scrollRef.current
    if (el) {
      el.scrollTop = 0
    }
    const raf = requestAnimationFrame(updateScrollState)
    return () => cancelAnimationFrame(raf)
  }, [requestId, tab, updateScrollState])

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const raf = requestAnimationFrame(updateScrollState)
    if (typeof ResizeObserver === 'undefined') {
      return () => cancelAnimationFrame(raf)
    }
    const observer = new ResizeObserver(updateScrollState)
    observer.observe(el)
    if (el.firstElementChild) {
      observer.observe(el.firstElementChild)
    }
    return () => {
      cancelAnimationFrame(raf)
      observer.disconnect()
    }
  }, [data, tab, conversation?.messages.length, scrollState.scrollable, updateScrollState])

  const scrollToEdge = (edge: 'top' | 'bottom') => {
    const el = scrollRef.current
    if (!el) return
    const reducedMotion =
      typeof window !== 'undefined' &&
      window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    el.scrollTo({
      top: edge === 'top' ? 0 : el.scrollHeight,
      behavior: reducedMotion ? 'auto' : 'smooth'
    })
  }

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

        <div
          style={{
            position: 'relative',
            flex: 1,
            minHeight: 0,
            display: 'flex',
            flexDirection: 'column',
            overflow: 'hidden'
          }}
        >
          <div
            ref={scrollRef}
            onScroll={updateScrollState}
            className="lli-scroll"
            style={{
              ...PANE_SCROLL_BODY_STYLE,
              paddingTop: BASE_SCROLL_PADDING,
              paddingRight: BASE_SCROLL_PADDING,
              paddingLeft: BASE_SCROLL_PADDING,
              paddingBottom:
                tab === 'chat' && scrollState.scrollable
                  ? CHAT_FAB_CLEARANCE
                  : BASE_SCROLL_PADDING
            }}
          >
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

          {tab === 'chat' && scrollState.scrollable && (
            <div
              style={{
                position: 'absolute',
                right: 16,
                bottom: 16,
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
                zIndex: 20
              }}
            >
              <button
                type="button"
                className="lli-scroll-fab"
                aria-label="Scroll to top"
                title="Scroll to top"
                disabled={scrollState.atTop}
                onClick={() => scrollToEdge('top')}
              >
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M12 19V5" />
                  <path d="m5 12 7-7 7 7" />
                </svg>
              </button>
              <button
                type="button"
                className="lli-scroll-fab lli-scroll-fab-down"
                aria-label="Scroll to bottom"
                title="Scroll to bottom"
                disabled={scrollState.atBottom}
                onClick={() => scrollToEdge('bottom')}
              >
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M12 5v14" />
                  <path d="m19 12-7 7-7-7" />
                </svg>
              </button>
            </div>
          )}
        </div>
      </Tabs>
    </div>
  )
}
