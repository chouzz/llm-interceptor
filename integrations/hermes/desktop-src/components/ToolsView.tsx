import { useMemo, useState } from 'react'
import { Badge, Button, EmptyState, SearchField } from '@hermes/plugin-sdk'

import type { NormalizedTool } from '../normalize'
import { HoverCopyButton } from './HoverCopyButton'
import { CARD_BOX_STYLE } from './styles'

interface ToolsViewProps {
  tools: NormalizedTool[]
  toolCount: number
  truncated: boolean
  previewRecovered: boolean
}

export function ToolsView({ tools, toolCount, truncated, previewRecovered }: ToolsViewProps) {
  const [filter, setFilter] = useState('')
  const [expandedMap, setExpandedMap] = useState<Record<string, boolean>>({})

  const filtered = useMemo(() => {
    const q = filter.trim().toLowerCase()
    if (!q) return tools
    return tools.filter(
      tool =>
        tool.name.toLowerCase().includes(q) ||
        (tool.description && tool.description.toLowerCase().includes(q))
    )
  }, [tools, filter])

  if (tools.length === 0) {
    return (
      <div style={{ padding: 24 }}>
        <EmptyState
          title="No tools captured in payload"
          description={
            truncated
              ? previewRecovered
                ? `Payload was truncated by Hermes at HERMES_PLUGIN_PAYLOAD_MAX_CHARS (${toolCount} tool(s) reported in metadata) before the tools array in preview. Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes.`
                : `Payload was truncated upstream (${toolCount} tool count recorded in metadata). Set HERMES_PLUGIN_PAYLOAD_MAX_CHARS=500000 in ~/.hermes/.env and restart Hermes.`
              : 'This LLM request did not declare any function or tool definitions.'
          }
        />
      </div>
    )
  }

  const allExpanded = filtered.length > 0 && filtered.every(t => expandedMap[t.name])

  const toggleAll = () => {
    const nextState = !allExpanded
    const updated: Record<string, boolean> = {}
    for (const t of filtered) {
      updated[t.name] = nextState
    }
    setExpandedMap(prev => ({ ...prev, ...updated }))
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
        <div style={{ flex: 1, minWidth: 160 }}>
          <SearchField
            placeholder={`Filter ${tools.length} tools...`}
            value={filter}
            onChange={setFilter}
            onClear={() => setFilter('')}
            variant="box"
          />
        </div>
        <Button variant="outline" size="xs" onClick={toggleAll}>
          {allExpanded ? 'Collapse All' : 'Expand All'}
        </Button>
      </div>

      {filtered.length === 0 && (
        <div
          style={{
            padding: '20px 12px',
            textAlign: 'center',
            fontSize: 12,
            color: 'var(--ui-text-tertiary)'
          }}
        >
          No tool definitions match "{filter}".
        </div>
      )}

      {filtered.map((tool, idx) => {
        const isOpen = Boolean(expandedMap[tool.name])
        const schemaStr =
          tool.parameters !== undefined ? JSON.stringify(tool.parameters, null, 2) : null
        return (
          <div
            key={`${tool.name}-${idx}`}
            className="lli-copy-scope"
            style={{
              ...CARD_BOX_STYLE,
              backgroundColor: 'var(--ui-bg-secondary)'
            }}
          >
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8
              }}
            >
              <button
                type="button"
                onClick={() =>
                  setExpandedMap(prev => ({ ...prev, [tool.name]: !prev[tool.name] }))
                }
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
                  color: 'var(--ui-text-primary)'
                }}
              >
                <span style={{ color: 'var(--ui-text-tertiary)', fontSize: 12 }}>
                  {isOpen ? '▾' : '▸'}
                </span>
                <span
                  style={{
                    fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                    fontSize: 12,
                    fontWeight: 600,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap'
                  }}
                >
                  {tool.name}
                </span>
                <Badge variant="muted" size="xs">
                  #{idx + 1}
                </Badge>
              </button>
              {schemaStr && <HoverCopyButton text={schemaStr} label="Copy schema" />}
            </div>

            {tool.description && (
              <div
                style={{
                  marginTop: 6,
                  fontSize: 12,
                  lineHeight: 1.45,
                  color: 'var(--ui-text-secondary)',
                  whiteSpace: 'pre-wrap',
                  overflowWrap: 'anywhere'
                }}
              >
                {tool.description}
              </div>
            )}

            {isOpen && schemaStr && (
              <pre
                className="lli-scroll"
                style={{
                  margin: '8px 0 0 0',
                  padding: 8,
                  borderRadius: 4,
                  border: '1px solid var(--ui-stroke-secondary)',
                  backgroundColor: 'var(--ui-bg-quaternary, rgba(128,128,128,0.08))',
                  overflowX: 'auto',
                  fontFamily: 'var(--font-mono, ui-monospace, SFMono-Regular, Menlo, monospace)',
                  fontSize: 11,
                  lineHeight: 1.45,
                  color: 'var(--ui-text-secondary)'
                }}
              >
                {schemaStr}
              </pre>
            )}
          </div>
        )
      })}
    </div>
  )
}
