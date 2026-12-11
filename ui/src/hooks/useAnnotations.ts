import { useCallback, useMemo, useRef, useState } from 'react';
import type { AnnotationData } from '../types';
import { debounce } from '../utils/ui';

export function useAnnotations(options: { apiBase: string }) {
  const { apiBase } = options;

  const [annotations, setAnnotations] = useState<Record<string, AnnotationData>>({});
  const loadedSessionsRef = useRef<Set<string>>(new Set());
  const latestSessionNotesRef = useRef<Record<string, string>>({});
  const inFlightFetchesRef = useRef<Map<string, Promise<AnnotationData | null>>>(new Map());

  const fetchAnnotationsRaw = useCallback(
    async (sessionId: string): Promise<AnnotationData | null> => {
      const existingFetch = inFlightFetchesRef.current.get(sessionId);
      if (existingFetch) return existingFetch;

      const promise = (async () => {
        try {
          const res = await fetch(`${apiBase}/api/sessions/${sessionId}/annotations`);
          if (res.ok) {
            const data = (await res.json()) as AnnotationData;
            loadedSessionsRef.current.add(sessionId);
            const draftNote = latestSessionNotesRef.current[sessionId];
            const merged = draftNote !== undefined ? { ...data, session_note: draftNote } : data;
            setAnnotations((prev) => ({ ...prev, [sessionId]: merged }));
            return merged;
          }
        } catch (error) {
          console.error('Failed to fetch annotations', error);
        } finally {
          inFlightFetchesRef.current.delete(sessionId);
        }
        return null;
      })();

      inFlightFetchesRef.current.set(sessionId, promise);
      return promise;
    },
    [apiBase]
  );

  const fetchAnnotations = useCallback(
    async (sessionId: string) => {
      const data = await fetchAnnotationsRaw(sessionId);
      return data ?? ({ session_note: '', requests: {} } satisfies AnnotationData);
    },
    [fetchAnnotationsRaw]
  );

  // Batch fetch annotations for multiple sessions
  const fetchAllAnnotations = useCallback(
    async (sessionIds: string[]) => {
      const results: Record<string, AnnotationData> = {};

      // Fetch all annotations in parallel
      const fetchPromises = sessionIds.map(async (sessionId) => {
        try {
          const res = await fetch(`${apiBase}/api/sessions/${sessionId}/annotations`);
          if (res.ok) {
            const data = (await res.json()) as AnnotationData;
            results[sessionId] = data;
          } else {
            results[sessionId] = { session_note: '', requests: {} };
          }
        } catch (error) {
          console.error(`Failed to fetch annotations for ${sessionId}`, error);
          results[sessionId] = { session_note: '', requests: {} };
        }
      });

      await Promise.all(fetchPromises);

      // Update state with all fetched annotations
      setAnnotations((prev) => ({ ...prev, ...results }));
      return results;
    },
    [apiBase]
  );

  const saveAnnotations = async (sessionId: string, data: AnnotationData) => {
    try {
      const res = await fetch(`${apiBase}/api/sessions/${sessionId}/annotations`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
      });
      if (res.ok) {
        setAnnotations((prev) => ({ ...prev, [sessionId]: data }));
        return;
      }

      let detail = `HTTP ${res.status}`;
      try {
        const errBody = await res.json();
        if (typeof errBody?.detail === 'string') {
          detail = errBody.detail;
        } else if (Array.isArray(errBody?.detail) && errBody.detail[0]?.msg) {
          detail = String(errBody.detail[0].msg);
        }
      } catch {
        // Ignore JSON parse errors on non-JSON error responses.
      }
      console.error('Failed to save annotations:', detail);
      await fetchAnnotations(sessionId);
      window.alert(`Failed to save note: ${detail}`);
    } catch (error) {
      console.error('Failed to save annotations', error);
      await fetchAnnotations(sessionId);
    }
  };

  // Debounced save function (memoized)
  const debouncedSaveAnnotations = useMemo(
    () =>
      debounce((sessionId: string, data: AnnotationData) => {
        saveAnnotations(sessionId, data);
      }, 500),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [apiBase]
  );

  const ensureLoaded = async (sessionId: string) => {
    if (loadedSessionsRef.current.has(sessionId) && annotations[sessionId]) {
      return annotations[sessionId];
    }
    return await fetchAnnotations(sessionId);
  };

  const updateSessionNote = (sessionId: string, note: string) => {
    latestSessionNotesRef.current[sessionId] = note;
    const current = annotations[sessionId] || { session_note: '', requests: {} };
    const updated = { ...current, session_note: note };
    setAnnotations((prev) => ({ ...prev, [sessionId]: updated }));

    if (loadedSessionsRef.current.has(sessionId)) {
      debouncedSaveAnnotations(sessionId, updated);
      return;
    }

    void fetchAnnotationsRaw(sessionId).then((loaded) => {
      if (!loaded) return;
      const latestNote = latestSessionNotesRef.current[sessionId] ?? note;
      const merged = { ...loaded, session_note: latestNote };
      setAnnotations((prev) => ({ ...prev, [sessionId]: merged }));
      debouncedSaveAnnotations(sessionId, merged);
    });
  };

  const updateRequestNote = (sessionId: string, sequenceId: string, note: string) => {
    const current = annotations[sessionId] || { session_note: '', requests: {} };
    const updated = {
      ...current,
      requests: { ...current.requests, [sequenceId]: note },
    };
    setAnnotations((prev) => ({ ...prev, [sessionId]: updated }));
    debouncedSaveAnnotations(sessionId, updated);
  };

  return {
    annotations,
    setAnnotations,
    ensureLoaded,
    fetchAnnotations,
    fetchAllAnnotations,
    updateSessionNote,
    updateRequestNote,
  };
}
