import { formatDuration, formatTokens, type RequestDetail } from '../api'
import { CARD_BOX_STYLE } from './styles'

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
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12, fontSize: 12 }}>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
          gap: 8
        }}
      >
        {[
          ['Input Tokens', formatTokens(detail.input_tokens)],
          ['Output Tokens', formatTokens(detail.output_tokens)],
          ['Duration', formatDuration(detail.duration_ms)],
          ['TTFT', formatDuration(ttftMs)]
        ].map(([label, val]) => (
          <div key={label} style={CARD_BOX_STYLE}>
            <div style={{ fontSize: 11, color: 'var(--ui-text-tertiary)' }}>{label}</div>
            <div
              style={{
                marginTop: 2,
                fontSize: 14,
                fontWeight: 600,
                fontVariantNumeric: 'tabular-nums'
              }}
            >
              {val}
            </div>
          </div>
        ))}
      </div>

      <div style={CARD_BOX_STYLE}>
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            marginBottom: 6,
            fontSize: 11,
            color: 'var(--ui-text-secondary)'
          }}
        >
          <span>Input ({inPct}%)</span>
          <span>Output ({outPct}%)</span>
        </div>
        <div
          style={{
            display: 'flex',
            height: 10,
            width: '100%',
            overflow: 'hidden',
            borderRadius: 9999,
            backgroundColor: 'var(--ui-bg-quaternary, rgba(128,128,128,0.15))'
          }}
        >
          <div style={{ height: '100%', width: `${inPct}%`, backgroundColor: 'var(--ui-accent)' }} />
          <div style={{ height: '100%', width: `${outPct}%`, backgroundColor: '#10b981' }} />
        </div>
      </div>

      <div
        style={{
          ...CARD_BOX_STYLE,
          display: 'grid',
          gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
          gap: 8,
          fontSize: 11
        }}
      >
        {[
          ['Finish Reason', detail.finish_reason ?? '—'],
          ['Retries', String(detail.retry_count ?? 0)],
          ['Messages / Tools', `${detail.message_count ?? '—'} / ${detail.tool_count ?? '—'}`],
          ['Approx Pre Tokens', formatTokens(detail.approx_input_tokens)],
          ['Input / Msg', formatTokens(tokensPerMessage)],
          ['Output / Tool Call', formatTokens(tokensPerTool)]
        ].map(([label, val]) => (
          <div key={label}>
            <span style={{ color: 'var(--ui-text-tertiary)' }}>{label}: </span>
            <span
              style={{
                fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)'
              }}
            >
              {val}
            </span>
          </div>
        ))}
      </div>

      {usageEntries.length > 0 && (
        <div style={CARD_BOX_STYLE}>
          <div style={{ marginBottom: 8, fontSize: 12, fontWeight: 600 }}>Raw Usage Fields</div>
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(2, minmax(0, 1fr))',
              columnGap: 16,
              rowGap: 4,
              fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
              fontSize: 11
            }}
          >
            {usageEntries.map(([k, v]) => (
              <div
                key={k}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  borderBottom: '1px solid var(--ui-stroke-secondary)',
                  padding: '2px 0'
                }}
              >
                <span
                  style={{
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                    color: 'var(--ui-text-tertiary)'
                  }}
                >
                  {k}
                </span>
                <span style={{ color: 'var(--ui-text-primary)' }}>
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
