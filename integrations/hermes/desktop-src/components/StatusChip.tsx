import { Tip, cn, host, useQueryClient } from '@hermes/plugin-sdk'
import { useEffect } from 'react'

import { formatTokens } from '../api'
import { invalidateInspectorQueries, useHealth, useStats } from '../queries'

export function StatusChip({
  subscribe
}: {
  subscribe?: (invalidate: () => void) => () => void
}) {
  const queryClient = useQueryClient()
  const { data: health } = useHealth()
  const enabled = Boolean(health?.ok && health?.statusbar_chip !== false)
  const { data: stats } = useStats('24h', enabled)

  useEffect(() => {
    if (!subscribe) return
    return subscribe(() => invalidateInspectorQueries(queryClient))
  }, [queryClient, subscribe])

  if (!enabled || !stats) {
    return null
  }

  const inp = formatTokens(stats.totals.input_tokens)
  const out = formatTokens(stats.totals.output_tokens)

  return (
    <Tip label={`LLM Interceptor (24h): ${stats.totals.requests} requests, ${stats.totals.errors} errors`}>
      <button
        type="button"
        onClick={() => host.navigate('/llm-interceptor')}
        className={cn(
          'inline-flex h-full items-center gap-1 rounded-none px-1.5 text-[0.6875rem] tabular-nums transition-colors',
          'text-(--ui-text-tertiary) hover:bg-(--chrome-action-hover) hover:text-(--ui-text-primary)'
        )}
      >
        <span>
          ⬆{inp} ⬇{out}
        </span>
      </button>
    </Tip>
  )
}
