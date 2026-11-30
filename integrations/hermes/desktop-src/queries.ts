import { useMutation, useQuery, useQueryClient, type QueryClientLike } from '@hermes/plugin-sdk'

import {
  clearData,
  fetchHealth,
  fetchRequestDetail,
  fetchRequests,
  fetchSessions,
  fetchStats,
  type RequestFilters
} from './api'

export const INSPECTOR_ROOT_KEY = ['llm-inspector'] as const

export const queryKeys = {
  health: () => ['llm-inspector', 'health'] as const,
  sessions: () => ['llm-inspector', 'sessions'] as const,
  requests: (sessionId: string, filters: RequestFilters) =>
    ['llm-inspector', 'requests', sessionId, filters] as const,
  request: (id: number) => ['llm-inspector', 'request', id] as const,
  stats: (window: '24h' | '7d' | '30d') => ['llm-inspector', 'stats', window] as const
}

export function invalidateInspectorQueries(queryClient: QueryClientLike): void {
  void queryClient.invalidateQueries({ queryKey: INSPECTOR_ROOT_KEY })
}

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health(),
    queryFn: fetchHealth,
    refetchInterval: 30_000
  })
}

export function useSessions(enabled = true) {
  return useQuery({
    queryKey: queryKeys.sessions(),
    queryFn: () => fetchSessions(200),
    enabled,
    refetchInterval: 5_000
  })
}

export function useRequests(sessionId: string | null, filters: RequestFilters, enabled = true) {
  return useQuery({
    queryKey: queryKeys.requests(sessionId ?? '', filters),
    queryFn: () => fetchRequests(sessionId!, filters),
    enabled: Boolean(enabled && sessionId),
    refetchInterval: filters.beforeId ? false : 5_000
  })
}

export function useRequestDetail(id: number | null) {
  return useQuery({
    queryKey: queryKeys.request(id ?? 0),
    queryFn: () => fetchRequestDetail(id!),
    enabled: id != null
  })
}

export function useStats(window: '24h' | '7d' | '30d' = '24h', enabled = true) {
  return useQuery({
    queryKey: queryKeys.stats(window),
    queryFn: () => fetchStats(window),
    enabled,
    refetchInterval: 60_000
  })
}

export function useClearData() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (sessionId?: string) => clearData(sessionId),
    onSuccess: () => {
      invalidateInspectorQueries(qc)
    }
  })
}
