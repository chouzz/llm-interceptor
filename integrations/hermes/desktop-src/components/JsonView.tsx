import { useState } from 'react'
import { Badge, CopyButton } from '@hermes/plugin-sdk'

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
    const colorClass =
      typeof value === 'string'
        ? 'text-emerald-600 dark:text-emerald-300'
        : typeof value === 'number'
          ? 'text-sky-600 dark:text-sky-300'
          : typeof value === 'boolean'
            ? 'text-amber-600 dark:text-amber-300'
            : 'text-(--ui-text-tertiary)'

    return (
      <div className="pl-3 font-mono text-[0.6875rem] leading-5">
        {name !== undefined && <span className="text-(--ui-text-secondary)">"{name}": </span>}
        <span className={`break-all ${colorClass}`}>{formatted}</span>
      </div>
    )
  }

  const openBracket = isArray ? '[' : '{'
  const closeBracket = isArray ? ']' : '}'

  return (
    <div className="pl-3 font-mono text-[0.6875rem] leading-5">
      <button
        type="button"
        className="inline-flex items-center gap-1 text-left hover:underline"
        onClick={() => setOpen(prev => !prev)}
      >
        <span className="text-(--ui-text-tertiary)">{open ? '▾' : '▸'}</span>
        {name !== undefined && <span className="text-(--ui-text-secondary)">"{name}": </span>}
        <span className="text-(--ui-text-tertiary)">
          {open
            ? openBracket
            : `${openBracket} ${entries.length} ${isArray ? 'items' : 'keys'} ${closeBracket}`}
        </span>
      </button>
      {open && (
        <div className="border-l border-(--ui-stroke-secondary) pl-2">
          {entries.map(([k, v]) => (
            <JsonNode key={k} name={isArray ? undefined : k} value={v} depth={depth + 1} />
          ))}
          <div className="pl-3 text-(--ui-text-tertiary)">{closeBracket}</div>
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
    <div className="rounded-md border border-(--ui-stroke-secondary) bg-(--ui-bg-secondary) p-2.5">
      <div className="mb-2 flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5">
          <span className="text-xs font-semibold text-(--ui-text-primary)">{title}</span>
          <Badge variant="muted" size="xs">
            {keyCount} keys
          </Badge>
        </div>
        <CopyButton text={raw} label="Copy JSON" showLabel appearance="inline" />
      </div>
      <div className="overflow-x-auto">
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
  return (
    <div className="flex flex-col gap-3">
      <JsonSection title="Error" data={errorJson} />
      <JsonSection title="Request" data={requestJson} />
      <JsonSection title="Response" data={responseJson} />
      <JsonSection title="Usage" data={usageJson} />
    </div>
  )
}
