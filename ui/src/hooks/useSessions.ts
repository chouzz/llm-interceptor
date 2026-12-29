import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { Session, SessionSummary, WatchStatus, NormalizedExchange } from '../types';
import { mergeExchangeDetail, normalizeExchangeDetail, normalizeSessionOverview } from '../utils';
import { getNextSessionIdAfterRemoval, orderSessionIds } from '../utils/sessionSelection';

function mergeLiveSessionOverview(prev: Session, incoming: Session): Session {
  const existingByKey = new Map<string, NormalizedExchange>();
  for (const exchange of prev.exchanges) {
    existingByKey.set(exchange.sequenceId || exchange.id, exchange);
  }

  const mergedExchanges = incoming.exchanges.map((nextEx) => {
    const oldEx = existingByKey.get(nextEx.sequenceId || nextEx.id);
    if (!oldEx) {
      return nextEx;
    }

    const oldHasResponse = oldEx.rawResponse !== null;
    const nextHasResponse = nextEx.rawResponse !== null;
    const responseChanged =
      oldHasResponse !== nextHasResponse ||
      oldEx.statusCode !== nextEx.statusCode ||
      oldEx.latencyMs !== nextEx.latencyMs;

    if (oldEx.hasFullDetails && !responseChanged) {
      return oldEx;
    }

    return {
      ...nextEx,
      id: oldEx.id || nextEx.id,
    };
  });

  return {
    ...incoming,
    exchanges: mergedExchanges,
  };
}

function getSessionSummarySignature(summary: SessionSummary | undefined): string | null {
  if (!summary) return null;
  return [
    summary.id,
    summary.request_count,
    summary.total_latency_ms,
    summary.total_tokens,
    summary.duration_ms,
    summary.failed_count,
    summary.status ?? '',
  ].join('|');
}

export function useSessions(options: { apiBase: string; pollMs?: number; isNewestFirst?: boolean }) {
  const { apiBase, pollMs = 2000, isNewestFirst = false } = options;

  // Data State
  const [sessionList, setSessionList] = useState<SessionSummary[]>([]);
  const [currentSession, setCurrentSession] = useState<Session | null>(null);
  const [isLoadingList, setIsLoadingList] = useState(true);
  const [isLoadingSession, setIsLoadingSession] = useState(false);
  const [loadingExchangeSequenceId, setLoadingExchangeSequenceId] = useState<string | null>(null);
  const [watchStatus, setWatchStatus] = useState<WatchStatus | null>(null);

  // Selection State
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [selectedExchangeId, setSelectedExchangeId] = useState<string | null>(null);
  const sessionRequestRef = useRef(0);
  const exchangeRequestRef = useRef(0);
  const sessionAbortRef = useRef<AbortController | null>(null);
  const liveRefreshAbortRef = useRef<AbortController | null>(null);
  const exchangeAbortRef = useRef<AbortController | null>(null);
  const selectedSessionIdRef = useRef<string | null>(selectedSessionId);
  const sessionListRef = useRef<SessionSummary[]>(sessionList);
  const isNewestFirstRef = useRef<boolean>(isNewestFirst);
  const prevOrderedSessionIdsRef = useRef<string[]>([]);
  const selectedSummarySigRef = useRef<string | null>(null);
  const hasPendingExchangeRef = useRef(false);

  useEffect(() => {
    selectedSessionIdRef.current = selectedSessionId;
  }, [selectedSessionId]);

  useEffect(() => {
    sessionListRef.current = sessionList;
  }, [sessionList]);

  useEffect(() => {
    isNewestFirstRef.current = isNewestFirst;
  }, [isNewestFirst]);

  useEffect(() => {
    hasPendingExchangeRef.current =
      !!currentSession && currentSession.exchanges.some((ex) => ex.rawResponse === null);
  }, [currentSession]);

  const exchangesMap = useMemo(() => {
    const map = new Map<string, NormalizedExchange>();
    if (!currentSession) return map;
    for (const exchange of currentSession.exchanges) {
      map.set(exchange.id, exchange);
    }
    return map;
  }, [currentSession]);

  const selectedExchange = useMemo(() => {
    if (!selectedExchangeId) return null;
    return exchangesMap.get(selectedExchangeId) ?? null;
  }, [exchangesMap, selectedExchangeId]);


  const fetchWatchStatus = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/api/status`);
      if (res.ok) {
        const data = (await res.json()) as WatchStatus;
        setWatchStatus(data);
        return data;
      }
    } catch (error) {
      console.error('Failed to fetch watch status', error);
    }
    return null;
  }, [apiBase]);

  const fetchSessionList = useCallback(async () => {
    try {
      const res = await fetch(`${apiBase}/api/sessions`);
      if (res.ok) {
        const data = await res.json();
        setSessionList(data);
        return data as SessionSummary[];
      }
    } catch (error) {
      console.error('Failed to fetch sessions', error);
    }
    return [] as SessionSummary[];
  }, [apiBase]);

  const fetchSessionDetails = useCallback(async (sessionId: string) => {
    sessionAbortRef.current?.abort();
    liveRefreshAbortRef.current?.abort();
    const requestId = sessionRequestRef.current + 1;
    sessionRequestRef.current = requestId;
    const controller = new AbortController();
    sessionAbortRef.current = controller;
    setIsLoadingSession(true);
    setLoadingExchangeSequenceId(null);

    const fetchStartedAt = performance.now();
    try {
      const res = await fetch(`${apiBase}/api/sessions/${sessionId}`, { signal: controller.signal });
      if (res.ok) {
        const responseReceivedAt = performance.now();
        const data = await res.json();
        const jsonParsedAt = performance.now();
        const session = normalizeSessionOverview(data);
        const normalizedAt = performance.now();

        if (requestId !== sessionRequestRef.current) {
          return;
        }

        setCurrentSession(session);
        setSelectedExchangeId(session.exchanges.length > 0 ? session.exchanges[session.exchanges.length - 1].id : null);

        if (import.meta.env.DEV) {
          requestAnimationFrame(() => {
            console.debug('[session-load]', {
              sessionId,
              exchangeCount: session.exchanges.length,
              fetchMs: Math.round(responseReceivedAt - fetchStartedAt),
              parseMs: Math.round(jsonParsedAt - responseReceivedAt),
              normalizeMs: Math.round(normalizedAt - jsonParsedAt),
              totalMs: Math.round(normalizedAt - fetchStartedAt),
            });
          });
        }
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        return;
      }
      console.error('Failed to fetch session details', error);
    } finally {
      if (requestId === sessionRequestRef.current) {
        setIsLoadingSession(false);
      }
    }
  }, [apiBase]);

  const refreshSelectedSessionOverview = useCallback(async (sessionId: string) => {
    liveRefreshAbortRef.current?.abort();
    const controller = new AbortController();
    liveRefreshAbortRef.current = controller;

    try {
      const res = await fetch(`${apiBase}/api/sessions/${sessionId}`, { signal: controller.signal });
      if (!res.ok) return;

      const data = await res.json();
      const incoming = normalizeSessionOverview(data);
      if (selectedSessionIdRef.current !== sessionId) {
        return;
      }

      setCurrentSession((prev) =>
        prev && prev.id === sessionId ? mergeLiveSessionOverview(prev, incoming) : incoming
      );
      setSelectedExchangeId((prevId) => {
        if (prevId) return prevId;
        return incoming.exchanges.length > 0
          ? incoming.exchanges[incoming.exchanges.length - 1].id
          : null;
      });
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        return;
      }
      console.error('Failed to refresh live session overview', error);
    }
  }, [apiBase]);

  const fetchExchangeDetails = useCallback(async (sessionId: string, exchangeId: string, sequenceId: string) => {
    exchangeAbortRef.current?.abort();
    const requestId = exchangeRequestRef.current + 1;
    exchangeRequestRef.current = requestId;
    const controller = new AbortController();
    exchangeAbortRef.current = controller;
    setLoadingExchangeSequenceId(sequenceId);

    const startedAt = performance.now();
    try {
      const res = await fetch(`${apiBase}/api/sessions/${sessionId}/exchanges/${sequenceId}`, {
        signal: controller.signal,
      });
      if (!res.ok) {
        return;
      }

      const responseReceivedAt = performance.now();
      const data = await res.json();
      const jsonParsedAt = performance.now();
      const detailedExchange = normalizeExchangeDetail(data, sessionId);
      const normalizedAt = performance.now();

      if (!detailedExchange || requestId !== exchangeRequestRef.current) {
        return;
      }

      setCurrentSession((prev) => {
        if (!prev || prev.id !== sessionId) return prev;
        return mergeExchangeDetail(prev, {
          ...detailedExchange,
          id: exchangeId || detailedExchange.id,
        });
      });

      if (import.meta.env.DEV) {
        console.debug('[exchange-load]', {
          sessionId,
          sequenceId,
          fetchMs: Math.round(responseReceivedAt - startedAt),
          parseMs: Math.round(jsonParsedAt - responseReceivedAt),
          normalizeMs: Math.round(normalizedAt - jsonParsedAt),
          totalMs: Math.round(normalizedAt - startedAt),
        });
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        return;
      }
      console.error('Failed to fetch exchange details', error);
    } finally {
      if (requestId === exchangeRequestRef.current) {
        setLoadingExchangeSequenceId((current) => (current === sequenceId ? null : current));
      }
    }
  }, [apiBase]);

  const deleteSession = useCallback(async (sessionId: string) => {
    try {
      const res = await fetch(`${apiBase}/api/sessions/${sessionId}`, { method: 'DELETE' });
      if (!res.ok) {
        return false;
      }

      const currentOrderedIds = orderSessionIds(
        sessionListRef.current.map((session) => session.id),
        isNewestFirstRef.current
      );
      const isDeletingSelectedSession = selectedSessionIdRef.current === sessionId;
      const nextSelectedSessionId = isDeletingSelectedSession
        ? getNextSessionIdAfterRemoval(currentOrderedIds, sessionId)
        : selectedSessionIdRef.current;

      setSessionList((prev) => prev.filter((session) => session.id !== sessionId));

      if (isDeletingSelectedSession) {
        setSelectedSessionId(nextSelectedSessionId);
        setSelectedExchangeId(null);
      }
      setCurrentSession((prev) => (prev?.id === sessionId ? null : prev));
      return true;
    } catch (error) {
      console.error('Failed to delete session', error);
      return false;
    }
  }, [apiBase]);

  // Poll for session list updates
  useEffect(() => {
    const load = async () => {
      await Promise.all([fetchSessionList(), fetchWatchStatus()]);
      setIsLoadingList(false);
    };

    load();
    const interval = setInterval(() => {
      void fetchSessionList();
      void fetchWatchStatus();
      const activeSessionId = selectedSessionIdRef.current;
      if (activeSessionId && hasPendingExchangeRef.current) {
        void refreshSelectedSessionOverview(activeSessionId);
      }
    }, pollMs);
    return () => clearInterval(interval);
  }, [fetchSessionList, fetchWatchStatus, pollMs, refreshSelectedSessionOverview]);

  // Refresh the active session overview silently when polling detects summary changes
  useEffect(() => {
    if (!selectedSessionId) {
      selectedSummarySigRef.current = null;
      return;
    }

    const summary = sessionList.find((session) => session.id === selectedSessionId);
    const nextSig = getSessionSummarySignature(summary);
    if (!nextSig) return;

    const prevSig = selectedSummarySigRef.current;
    selectedSummarySigRef.current = nextSig;
    if (prevSig && prevSig.startsWith(`${selectedSessionId}|`) && prevSig !== nextSig) {
      void refreshSelectedSessionOverview(selectedSessionId);
    }
  }, [refreshSelectedSessionOverview, selectedSessionId, sessionList]);

  // When selectedSessionId changes, fetch details
  useEffect(() => {
    selectedSummarySigRef.current = null;
    if (selectedSessionId) {
      setCurrentSession(null);
      setSelectedExchangeId(null);
      fetchSessionDetails(selectedSessionId);
    } else {
      sessionAbortRef.current?.abort();
      liveRefreshAbortRef.current?.abort();
      exchangeAbortRef.current?.abort();
      setCurrentSession(null);
      setSelectedExchangeId(null);
      setIsLoadingSession(false);
      setLoadingExchangeSequenceId(null);
    }
  }, [fetchSessionDetails, selectedSessionId]);

  useEffect(() => {
    if (!selectedSessionId || !selectedExchangeId || !currentSession) return;

    if (!selectedExchange || selectedExchange.hasFullDetails || !selectedExchange.sequenceId) {
      return;
    }

    fetchExchangeDetails(selectedSessionId, selectedExchange.id, selectedExchange.sequenceId);
  }, [currentSession, fetchExchangeDetails, selectedExchangeId, selectedSessionId, selectedExchange]);

  // Auto-select a session once the list loads, and handle externally removed sessions.
  // When the active session disappears, prefer its visual neighbor over jumping to the top.
  useEffect(() => {
    const orderedIds = orderSessionIds(
      sessionList.map((session) => session.id),
      isNewestFirst
    );

    if (orderedIds.length === 0) {
      prevOrderedSessionIdsRef.current = [];
      if (selectedSessionId !== null) {
        setSelectedSessionId(null);
      }
      setSelectedExchangeId(null);
      return;
    }

    const availableIds = new Set(orderedIds);
    const hasSelection = selectedSessionId !== null && availableIds.has(selectedSessionId);
    if (!hasSelection) {
      const nextId =
        selectedSessionId !== null
          ? getNextSessionIdAfterRemoval(
              prevOrderedSessionIdsRef.current,
              selectedSessionId,
              availableIds
            )
          : null;
      setSelectedSessionId(nextId ?? orderedIds[0]);
    }

    prevOrderedSessionIdsRef.current = orderedIds;
  }, [isNewestFirst, sessionList, selectedSessionId]);

  useEffect(() => {
    return () => {
      sessionAbortRef.current?.abort();
      liveRefreshAbortRef.current?.abort();
      exchangeAbortRef.current?.abort();
    };
  }, []);

  return {
    sessionList,
    currentSession,
    exchangesMap,
    selectedExchange,
    isLoadingList,
    isLoadingSession,
    loadingExchangeSequenceId,
    watchStatus,
    selectedSessionId,
    setSelectedSessionId,
    selectedExchangeId,
    setSelectedExchangeId,
    refreshSessionList: fetchSessionList,
    fetchSessionDetails,
    fetchExchangeDetails,
    deleteSession,
  };
}
