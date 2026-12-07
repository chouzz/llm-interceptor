import { useMutation, useQuery, useQueryClient, type QueryClientLike } from '@hermes/plugin-sdk'

import {
  clearData,
  fetchDiagnostics,
  fetchHealth,
  fetchLiveSessions,
  fetchRequestDetail,
  fetchRequests,
  fetchSessions,
  fetchStats,
  type RequestFilters
} from './api'

export const INSPECTOR_ROOT_KEY = ['llm-interceptor'] as const

export const queryKeys = {
  health: () => ['llm-interceptor', 'health'] as const,
  diagnostics: (lines: number) => ['llm-interceptor', 'diagnostics', lines] as const,
  sessions: () => ['llm-interceptor', 'sessions'] as const,
  liveSessions: () => ['llm-interceptor', 'live-sessions'] as const,
  requests: (sessionId: string, filters: RequestFilters) =>
    ['llm-interceptor', 'requests', sessionId, filters] as const,
  request: (id: number) => ['llm-interceptor', 'request', id] as const,
  stats: (window: '24h' | '7d' | '30d') => ['llm-interceptor', 'stats', window] as const
}

export function invalidateInspectorQueries(queryClient: QueryClientLike): void {
  void queryClient.invalidateQueries({ queryKey: INSPECTOR_ROOT_KEY })
}

export function useHealth() {
  return useQuery({
    queryKey: queryKeys.health(),
    queryFn: fetchHealth,
    refetchInterval: 15_000
  })
}

export function useDiagnostics(enabled = true, lines = 80) {
  return useQuery({
    queryKey: queryKeys.diagnostics(lines),
    queryFn: () => fetchDiagnostics(lines),
    enabled,
    refetchInterval: 10_000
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

export function useLiveSessions(enabled = true) {
  return useQuery({
    queryKey: queryKeys.liveSessions(),
    queryFn: fetchLiveSessions,
    enabled,
    refetchInterval: 2_500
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
    enabled: id != null,
    refetchInterval: 5_000
  })
}

export function useStats(window: '24h' | '7d' | '30d' = '24h', enabled = true) {
  return useQuery({
    queryKey: queryKeys.stats(window),
    queryFn: () => fetchStats(window),
    enabled,
    refetchInterval: 15_000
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
