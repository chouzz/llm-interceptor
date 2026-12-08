import type { CSSProperties } from 'react'

const STYLE_ELEMENT_ID = 'llm-interceptor-plugin-styles'

const PLUGIN_CSS = `
.lli-scroll {
  scrollbar-width: thin;
  scrollbar-color: var(--ui-stroke-secondary, rgba(128, 128, 128, 0.35)) transparent;
}
.lli-scroll::-webkit-scrollbar {
  width: 6px;
  height: 6px;
}
.lli-scroll::-webkit-scrollbar-track {
  background: transparent;
}
.lli-scroll::-webkit-scrollbar-thumb {
  background-color: var(--ui-stroke-secondary, rgba(128, 128, 128, 0.35));
  border-radius: 9999px;
}
.lli-scroll::-webkit-scrollbar-thumb:hover {
  background-color: var(--ui-text-tertiary, rgba(128, 128, 128, 0.55));
}
.lli-row {
  transition: background-color 120ms ease, border-color 120ms ease;
}
.lli-row:hover {
  background-color: var(--chrome-action-hover, rgba(128, 128, 128, 0.08)) !important;
}
/* Hermes Desktop sets user-select: none globally; opt plugin content back in */
.lli-selectable,
.lli-selectable * {
  user-select: text !important;
  -webkit-user-select: text !important;
}
.lli-nosel,
.lli-nosel * {
  user-select: none !important;
  -webkit-user-select: none !important;
}
.lli-copy-target {
  opacity: 0;
  flex-shrink: 0;
  transition: opacity 120ms ease;
}
.lli-copy-inline {
  flex-shrink: 0;
}
.lli-copy-scope:hover .lli-copy-target,
.lli-copy-scope:focus-within .lli-copy-target,
.lli-copy-target:focus-within {
  opacity: 1;
}
.lli-copy-bubble:hover > .lli-copy-bubble-header > .lli-copy-target,
.lli-copy-bubble:focus-within > .lli-copy-bubble-header > .lli-copy-target {
  opacity: 1;
}
.lli-copy-bubble:has(.lli-copy-scope:hover) > .lli-copy-bubble-header > .lli-copy-target:not(:focus-within) {
  opacity: 0;
}
@media (hover: none) {
  .lli-copy-target {
    opacity: 0.85;
  }
}
.lli-resizer {
  position: relative;
  width: 1px;
  flex-shrink: 0;
  background-color: var(--ui-stroke-secondary);
  transition: background-color 120ms ease;
}
.lli-resizer-hit {
  position: absolute;
  top: 0;
  bottom: 0;
  left: -3px;
  width: 7px;
  cursor: col-resize;
  z-index: 10;
  touch-action: none;
}
.lli-resizer:hover,
.lli-resizer:focus-visible,
.lli-resizer[data-dragging='true'] {
  width: 2px;
  background-color: var(--ui-accent, #3b82f6);
  outline: none;
}
.lli-scroll-fab {
  width: 34px;
  height: 34px;
  border-radius: 9999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border: 1px solid var(--ui-stroke-primary, var(--ui-stroke-secondary));
  background-color: var(--ui-bg-secondary, var(--ui-bg-primary));
  color: var(--ui-text-secondary);
  box-shadow: 0 4px 12px rgba(0, 0, 0, 0.22);
  cursor: pointer;
  transition: transform 140ms ease, background-color 140ms ease, color 140ms ease, opacity 140ms ease;
}
.lli-scroll-fab:hover:not(:disabled) {
  background-color: var(--ui-bg-quaternary, var(--chrome-action-hover));
  color: var(--ui-text-primary);
  border-color: var(--ui-accent, var(--ui-stroke-primary));
  transform: translateY(-2px);
}
.lli-scroll-fab-down:hover:not(:disabled) {
  transform: translateY(2px);
}
.lli-scroll-fab:focus-visible {
  outline: 2px solid var(--ui-accent, #3b82f6);
  outline-offset: 2px;
}
.lli-scroll-fab:disabled {
  opacity: 0.38;
  cursor: not-allowed;
  box-shadow: none;
}
`

export function ensureInspectorStyles(): void {
  if (typeof document === 'undefined') return
  if (document.getElementById(STYLE_ELEMENT_ID)) return
  const style = document.createElement('style')
  style.id = STYLE_ELEMENT_ID
  style.textContent = PLUGIN_CSS
  document.head.appendChild(style)
}

export const PANE_COLUMN_STYLE: CSSProperties = {
  display: 'flex',
  flexDirection: 'column',
  height: '100%',
  minHeight: 0,
  minWidth: 0,
  overflow: 'hidden'
}

export const PANE_HEADER_STYLE: CSSProperties = {
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 6,
  padding: '8px 10px',
  borderBottom: '1px solid var(--ui-stroke-secondary)',
  flexShrink: 0
}

export const PANE_SCROLL_BODY_STYLE: CSSProperties = {
  flex: 1,
  minHeight: 0,
  overflowY: 'auto',
  overflowX: 'hidden'
}

export const COLLAPSED_PANE_STYLE: CSSProperties = {
  display: 'flex',
  flexDirection: 'column',
  alignItems: 'center',
  justifyContent: 'space-between',
  width: 36,
  flexShrink: 0,
  height: '100%',
  minHeight: 0,
  padding: '8px 4px',
  borderRight: '1px solid var(--ui-stroke-secondary)',
  backgroundColor: 'var(--ui-bg-secondary, transparent)'
}

export const CARD_BOX_STYLE: CSSProperties = {
  borderRadius: 6,
  border: '1px solid var(--ui-stroke-secondary)',
  padding: 10
}
