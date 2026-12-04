import { useMemo, useState } from 'react'
import { Badge } from '@hermes/plugin-sdk'

import { recoverTruncatedJson } from '../normalize'
import { HoverCopyButton } from './HoverCopyButton'

interface JsonNodeProps {
  name?: string
  value: unknown
  depth?: number
}

function JsonNode({ name, value, depth = 0 }: JsonNodeProps) {
  const isArray = Array.isArray(value)
  const isObject = typeof value === 'object' && value !== null && !isArray
  const entries = isArray
    ? value.map((v, i) => [String(i), v] as const)
    : isObject
      ? Object.entries(value as Record<string, unknown>)
      : null

  const defaultOpen = depth < 2 && (entries ? entries.length <= 50 : true)
  const [open, setOpen] = useState(defaultOpen)

  if (!entries) {
    const formatted =
      typeof value === 'string'
        ? JSON.stringify(value)
        : value === null
          ? 'null'
          : String(value)
    const color =
      typeof value === 'string'
        ? '#10b981'
        : typeof value === 'number'
          ? '#0ea5e9'
          : typeof value === 'boolean'
            ? '#f59e0b'
            : 'var(--ui-text-tertiary)'

    return (
      <div
        style={{
          paddingLeft: 12,
          fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
          fontSize: 11,
          lineHeight: '20px'
        }}
      >
        {name !== undefined && <span style={{ color: 'var(--ui-text-secondary)' }}>"{name}": </span>}
        <span style={{ overflowWrap: 'anywhere', color }}>{formatted}</span>
      </div>
    )
  }

  const openBracket = isArray ? '[' : '{'
  const closeBracket = isArray ? ']' : '}'

  return (
    <div
      style={{
        paddingLeft: 12,
        fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
        fontSize: 11,
        lineHeight: '20px'
      }}
    >
      <button
        type="button"
        onClick={() => setOpen(prev => !prev)}
        style={{
          display: 'inline-flex',
          alignItems: 'center',
          gap: 4,
          background: 'none',
          border: 'none',
          padding: 0,
          cursor: 'pointer',
          textAlign: 'left'
        }}
      >
        <span style={{ color: 'var(--ui-text-tertiary)' }}>{open ? '▾' : '▸'}</span>
        {name !== undefined && <span style={{ color: 'var(--ui-text-secondary)' }}>"{name}": </span>}
        <span style={{ color: 'var(--ui-text-tertiary)' }}>
          {open
            ? openBracket
            : `${openBracket} ${entries.length} ${isArray ? 'items' : 'keys'} ${closeBracket}`}
        </span>
      </button>
      {open && (
        <div style={{ borderLeft: '1px solid var(--ui-stroke-secondary)', paddingLeft: 8 }}>
          {entries.map(([k, v]) => (
            <JsonNode key={k} name={isArray ? undefined : k} value={v} depth={depth + 1} />
          ))}
          <div style={{ paddingLeft: 12, color: 'var(--ui-text-tertiary)' }}>{closeBracket}</div>
        </div>
      )}
    </div>
  )
}

function JsonSection({ title, data }: { title: string; data: unknown }) {
  if (data == null) return null
  const raw = JSON.stringify(data, null, 2)
  const keyCount =
    typeof data === 'object' && data !== null ? Object.keys(data as Record<string, unknown>).length : 0

  return (
    <div
      className="lli-copy-scope"
      style={{
        borderRadius: 6,
        border: '1px solid var(--ui-stroke-secondary)',
        backgroundColor: 'var(--ui-bg-secondary)',
        padding: 10
      }}
    >
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 8,
          marginBottom: 8
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <span style={{ fontSize: 12, fontWeight: 600, color: 'var(--ui-text-primary)' }}>
            {title}
          </span>
          <Badge variant="muted" size="xs">
            {keyCount} keys
          </Badge>
        </div>
        <HoverCopyButton text={raw} label="Copy JSON" />
      </div>
      <div className="lli-scroll" style={{ overflowX: 'auto' }}>
        <JsonNode value={data} depth={0} />
      </div>
    </div>
  )
}

interface JsonViewProps {
  requestJson: unknown
  responseJson: unknown
  usageJson: unknown
  errorJson: unknown
}

export function JsonView({ requestJson, responseJson, usageJson, errorJson }: JsonViewProps) {
  const recoveredPreview = useMemo(() => {
    if (
      typeof requestJson === 'object' &&
      requestJson !== null &&
      !Array.isArray(requestJson)
    ) {
      const rec = requestJson as Record<string, unknown>
      if (rec._truncated === true && typeof rec.preview === 'string') {
        return recoverTruncatedJson(rec.preview)
      }
      if (typeof rec.body === 'object' && rec.body !== null && !Array.isArray(rec.body)) {
        const body = rec.body as Record<string, unknown>
        if (body._truncated === true && typeof body.preview === 'string') {
          return recoverTruncatedJson(body.preview)
        }
      }
    }
    return null
  }, [requestJson])

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      <JsonSection title="Error" data={errorJson} />
      {recoveredPreview != null && (
        <JsonSection title="Request Preview (Parsed Partial JSON)" data={recoveredPreview} />
      )}
      <JsonSection title="Request" data={requestJson} />
      <JsonSection title="Response" data={responseJson} />
      <JsonSection title="Usage" data={usageJson} />
    </div>
  )
}
