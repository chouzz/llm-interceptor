declare module '@hermes/plugin-sdk' {
  import type * as React from 'react'

  export const ROUTES_AREA: string
  export const SIDEBAR_NAV_AREA: string
  export const PALETTE_AREA: string
  export const STATUSBAR_AREAS: { readonly left: string; readonly right: string }

  export interface PluginStorage {
    get<T>(key: string, fallback: T): T
    set(key: string, value: unknown): void
    remove(key: string): void
  }

  export interface PluginContext {
    readonly source: string
    register: (c: Record<string, unknown>) => () => void
    registerMany: (cs: Array<Record<string, unknown>>) => () => void
    onDispose: (fn: () => void) => void
    onEvent: (type: string, listener: (event: { type: string; payload?: unknown }) => void) => () => void
    rest: <T = unknown>(path: string, opts?: { method?: string; body?: unknown }) => Promise<T>
    storage: PluginStorage
  }

  export interface HermesPlugin {
    id: string
    name?: string
    description?: string
    defaultEnabled?: boolean
    register: (ctx: PluginContext) => void
  }

  export interface ReadableAtom<T> {
    get: () => T
    subscribe?: (listener: (value: T) => void) => () => void
  }

  export const host: {
    navigate: (path: string) => void
    notify: (opts: { kind?: 'info' | 'success' | 'warning' | 'error'; message: string }) => void
    notifyError: (err: unknown, fallback?: string) => void
    request?: <T = unknown>(method: string, params?: Record<string, unknown>) => Promise<T>
    onEvent?: (
      type: string,
      listener: (event: { type?: string; session_id?: string; payload?: unknown }) => void
    ) => () => void
    state?: {
      activeSessionId?: ReadableAtom<string | null>
      awaitingResponse?: ReadableAtom<boolean>
      busy?: ReadableAtom<boolean>
      busyBySession?: ReadableAtom<Record<string, boolean>>
      focusedSessionId?: ReadableAtom<string | null>
      focusedStoredSessionId?: ReadableAtom<string | null>
      gateway?: ReadableAtom<string>
    }
  }

  export function useQuery<TData = unknown>(opts: {
    queryKey: readonly unknown[]
    queryFn: () => Promise<TData>
    enabled?: boolean
    refetchInterval?: number | false
  }): {
    data: TData | undefined
    isLoading: boolean
    isFetching: boolean
    error: unknown
    refetch: () => Promise<unknown>
  }

  export function useMutation<TData = unknown, TVariables = void>(opts: {
    mutationFn: (vars: TVariables) => Promise<TData>
    onSuccess?: (data: TData, vars: TVariables) => void
    onError?: (err: unknown) => void
  }): {
    mutate: (
      vars: TVariables,
      options?: {
        onSuccess?: (data: TData, vars: TVariables) => void
        onError?: (err: unknown) => void
      }
    ) => void
    isPending: boolean
  }

  export interface QueryClientLike {
    invalidateQueries: (opts: { queryKey: readonly unknown[] }) => Promise<void>
  }

  export function useQueryClient(): QueryClientLike

  export function cn(...inputs: Array<string | false | null | undefined>): string
  export function relativeTime(targetMs: number, nowMs?: number, locale?: string): string

  export type StatusTone = 'good' | 'muted' | 'warn' | 'bad'
  export const StatusDot: React.FC<{ tone: StatusTone; className?: string }>
  export const Badge: React.FC<
    React.ComponentProps<'span'> & {
      variant?: 'default' | 'muted' | 'success' | 'warn' | 'destructive' | 'outline' | 'solid'
      size?: 'default' | 'xs' | 'overlay'
    }
  >
  export const Button: React.FC<
    React.ComponentProps<'button'> & {
      variant?: 'default' | 'destructive' | 'outline' | 'secondary' | 'chip' | 'ghost'
      size?: 'default' | 'sm' | 'xs' | 'icon'
    }
  >
  export const RowButton: React.FC<React.ComponentProps<'button'>>
  export const CopyButton: React.FC<{
    text: string | (() => Promise<string> | string)
    label?: string
    showLabel?: boolean
    appearance?: 'button' | 'icon' | 'inline' | 'menu-item' | 'context-menu-item' | 'tool-row'
    className?: string
  }>
  export const EmptyState: React.FC<{ title: string; description?: string; className?: string }>
  export const GlyphSpinner: React.FC<{ className?: string }>
  export const ScrollArea: React.FC<React.ComponentProps<'div'>>
  export const Skeleton: React.FC<React.ComponentProps<'div'>>
  export const SearchField: React.FC<{
    placeholder: string
    value: string
    onChange: (value: string) => void
    onClear?: () => void
    containerClassName?: string
    variant?: 'underline' | 'box'
  }>
  export const Select: React.FC<{
    value?: string
    onValueChange?: (value: string) => void
    children?: React.ReactNode
  }>
  export const SelectTrigger: React.FC<React.ComponentProps<'button'>>
  export const SelectValue: React.FC<{ placeholder?: string }>
  export const SelectContent: React.FC<{ children?: React.ReactNode }>
  export const SelectItem: React.FC<{ value: string; children?: React.ReactNode }>
  export const Tabs: React.FC<{
    value?: string
    onValueChange?: (value: string) => void
    className?: string
    style?: React.CSSProperties
    children?: React.ReactNode
  }>
  export const TabsList: React.FC<React.ComponentProps<'div'>>
  export const TabsTrigger: React.FC<React.ComponentProps<'button'> & { value: string }>
  export const Tip: React.FC<{ label: string; children: React.ReactNode }>
}
