import { CopyButton } from '@hermes/plugin-sdk'

interface HoverCopyButtonProps {
  text: string
  label?: string
  alwaysVisible?: boolean
}

/** Icon-only copy control revealed when hovering its enclosing `.lli-copy-scope` or `.lli-copy-bubble`. */
export function HoverCopyButton({
  text,
  label = 'Copy',
  alwaysVisible = false
}: HoverCopyButtonProps) {
  return (
    <span className={alwaysVisible ? 'lli-copy-inline' : 'lli-copy-target'}>
      <CopyButton text={text} label={label} appearance="icon" />
    </span>
  )
}
