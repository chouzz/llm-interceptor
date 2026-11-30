import {
  Badge,
  EmptyState,
  ScrollArea,
  Skeleton,
  StatusDot,
  Tabs,
  TabsList,
  TabsTrigger
} from '@hermes/plugin-sdk'

import { formatDuration, formatTokens, getContext } from '../api'
import { useRequestDetail } from '../queries'
import { JsonView } from './JsonView'
import { MessageView } from './MessageView'
import { UsageView } from './UsageView'

export type DetailTab = 'chat' | 'raw' | 'usage'

interface RequestDetailProps {
  requestId: number | null
  tab: DetailTab
  onTabChange: (tab: DetailTab) => void
}

export function RequestDetail({ requestId, tab, onTabChange }: RequestDetailProps) {
  const { data, isLoading, error } = useRequestDetail(requestId)

  if (requestId == null) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <EmptyState
          title="Select a request"
          description="Pick any request in the middle pane to inspect prompts, raw JSON, and token usage."
        />
      </div>
    )
  }

  if (isLoading) {
    return (
      <div className="flex h-full flex-col gap-3 p-4">
        <Skeleton className="h-8 w-full" />
        <Skeleton className="h-24 w-full" />
        <Skeleton className="h-48 w-full" />
      </div>
    )
  }

  if (error || !data) {
    return (
      <div className="flex h-full items-center justify-center p-6">
        <EmptyState
          title="Request unavailable"
          description="The selected request could not be loaded (it may have been pruned)."
        />
      </div>
    )
  }

  const handleTab = (next: string) => {
    const valid: DetailTab = next === 'raw' || next === 'usage' ? next : 'chat'
    onTabChange(valid)
    try {
      getContext().storage.set('lastDetailTab', valid)
    } catch {
      // ignore storage errors
    }
  }

  const isError = data.status === 'error'

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-(--ui-stroke-secondary) px-3 py-2">
        <div className="flex min-w-0 items-center gap-1.5 text-xs">
          <StatusDot tone={isError ? 'bad' : 'good'} />
          <span className="font-mono text-(--ui-text-tertiary)">#{data.id}</span>
          <span className="truncate font-medium text-(--ui-text-primary)">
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
        <div className="flex items-center gap-2 text-[0.6875rem] tabular-nums text-(--ui-text-tertiary)">
          <span>
            ⬆{formatTokens(data.input_tokens)} ⬇{formatTokens(data.output_tokens)}
          </span>
          <span>{formatDuration(data.duration_ms)}</span>
        </div>
      </div>

      <Tabs value={tab} onValueChange={handleTab} className="flex min-h-0 flex-1 flex-col gap-0">
        <div className="border-b border-(--ui-stroke-secondary) px-3 py-1.5">
          <TabsList className="h-7">
            <TabsTrigger value="chat" className="h-5 px-2.5 text-xs">
              Chat
            </TabsTrigger>
            <TabsTrigger value="raw" className="h-5 px-2.5 text-xs">
              Raw JSON
            </TabsTrigger>
            <TabsTrigger value="usage" className="h-5 px-2.5 text-xs">
              Usage
            </TabsTrigger>
          </TabsList>
        </div>

        <ScrollArea className="flex-1">
          <div className="p-3">
            {tab === 'chat' && (
              <MessageView requestJson={data.request_json} responseJson={data.response_json} />
            )}
            {tab === 'raw' && (
              <JsonView
                requestJson={data.request_json}
                responseJson={data.response_json}
                usageJson={data.usage_json}
                errorJson={data.error_json}
              />
            )}
            {tab === 'usage' && <UsageView detail={data} />}
          </div>
        </ScrollArea>
      </Tabs>
    </div>
  )
}
