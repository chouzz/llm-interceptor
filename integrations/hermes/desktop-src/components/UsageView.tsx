import { formatDuration, formatTokens, type RequestDetail } from '../api'

interface UsageViewProps {
  detail: RequestDetail
}

export function UsageView({ detail }: UsageViewProps) {
  const inp = detail.input_tokens ?? 0
  const out = detail.output_tokens ?? 0
  const total = Math.max(1, inp + out)
  const inPct = Math.round((inp / total) * 100)
  const outPct = 100 - inPct

  const ttftMs =
    detail.first_chunk_at != null && detail.started_at != null
      ? Math.max(0, (detail.first_chunk_at - detail.started_at) * 1000)
      : null

  const tokensPerMessage =
    detail.message_count && detail.message_count > 0 && detail.input_tokens != null
      ? Math.round(detail.input_tokens / detail.message_count)
      : null

  const tokensPerTool =
    detail.assistant_tool_call_count &&
    detail.assistant_tool_call_count > 0 &&
    detail.output_tokens != null
      ? Math.round(detail.output_tokens / detail.assistant_tool_call_count)
      : null

  const usageEntries =
    detail.usage_json && typeof detail.usage_json === 'object'
      ? Object.entries(detail.usage_json)
      : []

  return (
    <div className="flex flex-col gap-3 text-xs">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div className="rounded-md border border-(--ui-stroke-secondary) p-2.5">
          <div className="text-[0.6875rem] text-(--ui-text-tertiary)">Input Tokens</div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums">
            {formatTokens(detail.input_tokens)}
          </div>
        </div>
        <div className="rounded-md border border-(--ui-stroke-secondary) p-2.5">
          <div className="text-[0.6875rem] text-(--ui-text-tertiary)">Output Tokens</div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums">
            {formatTokens(detail.output_tokens)}
          </div>
        </div>
        <div className="rounded-md border border-(--ui-stroke-secondary) p-2.5">
          <div className="text-[0.6875rem] text-(--ui-text-tertiary)">Duration</div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums">
            {formatDuration(detail.duration_ms)}
          </div>
        </div>
        <div className="rounded-md border border-(--ui-stroke-secondary) p-2.5">
          <div className="text-[0.6875rem] text-(--ui-text-tertiary)">TTFT</div>
          <div className="mt-0.5 text-sm font-semibold tabular-nums">{formatDuration(ttftMs)}</div>
        </div>
      </div>

      <div className="rounded-md border border-(--ui-stroke-secondary) p-3">
        <div className="mb-1.5 flex justify-between text-[0.6875rem] text-(--ui-text-secondary)">
          <span>Input ({inPct}%)</span>
          <span>Output ({outPct}%)</span>
        </div>
        <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-(--ui-bg-quaternary)">
          <div className="h-full bg-(--ui-accent)" style={{ width: `${inPct}%` }} />
          <div className="h-full bg-emerald-500/80" style={{ width: `${outPct}%` }} />
        </div>
      </div>

      <div className="grid grid-cols-2 gap-2 rounded-md border border-(--ui-stroke-secondary) p-3 text-[0.6875rem]">
        <div>
          <span className="text-(--ui-text-tertiary)">Finish Reason: </span>
          <span className="font-mono">{detail.finish_reason ?? '—'}</span>
        </div>
        <div>
          <span className="text-(--ui-text-tertiary)">Retries: </span>
          <span className="font-mono">{detail.retry_count ?? 0}</span>
        </div>
        <div>
          <span className="text-(--ui-text-tertiary)">Messages / Tools: </span>
          <span className="font-mono">
            {detail.message_count ?? '—'} / {detail.tool_count ?? '—'}
          </span>
        </div>
        <div>
          <span className="text-(--ui-text-tertiary)">Approx Pre Tokens: </span>
          <span className="font-mono">{formatTokens(detail.approx_input_tokens)}</span>
        </div>
        <div>
          <span className="text-(--ui-text-tertiary)">Input / Msg: </span>
          <span className="font-mono">{formatTokens(tokensPerMessage)}</span>
        </div>
        <div>
          <span className="text-(--ui-text-tertiary)">Output / Tool Call: </span>
          <span className="font-mono">{formatTokens(tokensPerTool)}</span>
        </div>
      </div>

      {usageEntries.length > 0 && (
        <div className="rounded-md border border-(--ui-stroke-secondary) p-3">
          <div className="mb-2 text-xs font-semibold text-(--ui-text-primary)">
            Raw Usage Fields
          </div>
          <div className="grid grid-cols-2 gap-x-4 gap-y-1 font-mono text-[0.6875rem]">
            {usageEntries.map(([k, v]) => (
              <div key={k} className="flex items-center justify-between border-b border-(--ui-stroke-secondary)/50 py-0.5">
                <span className="truncate text-(--ui-text-tertiary)">{k}</span>
                <span className="text-(--ui-text-primary)">
                  {typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
