import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, ExternalLink, Menu, X } from 'lucide-react';
import { EmptyState } from './components/layout/EmptyState';
import { ExchangeDetailsPane } from './components/layout/ExchangeDetailsPane';
import { MemoizedRequestsPane } from './components/layout/RequestsPane';
import { SessionsSidebar } from './components/layout/SessionsSidebar';
import { useAnnotations } from './hooks/useAnnotations';
import { useResizablePanels } from './hooks/useResizablePanels';
import { useSessionListPreferences } from './hooks/useSessionListPreferences';
import { useSessions } from './hooks/useSessions';
import { useTheme } from './hooks/useTheme';
import { stringToColor } from './utils/ui';

// API Base URL - empty for relative path (production), or localhost for dev
const API_BASE = import.meta.env.DEV ? 'http://localhost:48080' : '';

type DrawerTab = 'sessions' | 'requests';

const App: React.FC = () => {
  const { isDarkMode, toggleTheme } = useTheme();
  const { isNewestFirst, toggleSortOrder } = useSessionListPreferences();
  const [systemPromptFilter, setSystemPromptFilter] = useState<string | null>(null);
  const [isMobile, setIsMobile] = useState<boolean>(() =>
    typeof window !== 'undefined' ? window.matchMedia('(max-width: 767px)').matches : false
  );
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);
  const [drawerTab, setDrawerTab] = useState<DrawerTab>('requests');
  const drawerTriggerRef = useRef<HTMLButtonElement | null>(null);
  const drawerCloseRef = useRef<HTMLButtonElement | null>(null);
  const drawerRef = useRef<HTMLElement | null>(null);
  const wasDrawerOpenRef = useRef(false);

  useEffect(() => {
    const mq = window.matchMedia('(max-width: 767px)');
    const onChange = (e: MediaQueryListEvent) => {
      setIsMobile(e.matches);
      if (!e.matches) setIsDrawerOpen(false);
    };
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);

  useEffect(() => {
    if (isDrawerOpen) {
      wasDrawerOpenRef.current = true;
      drawerCloseRef.current?.focus();

      const onKeyDown = (e: KeyboardEvent) => {
        if (e.key === 'Escape') {
          setIsDrawerOpen(false);
          return;
        }
        if (e.key !== 'Tab' || !drawerRef.current) return;
        const focusables = Array.from(
          drawerRef.current.querySelectorAll<HTMLElement>(
            'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])'
          )
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      };

      document.addEventListener('keydown', onKeyDown);
      return () => document.removeEventListener('keydown', onKeyDown);
    }

    if (wasDrawerOpenRef.current) {
      wasDrawerOpenRef.current = false;
      drawerTriggerRef.current?.focus();
    }
  }, [isDrawerOpen]);

  const {
    sessionsWidth,
    requestsWidth,
    isSessionsCollapsed,
    setIsSessionsCollapsed,
    isRequestsCollapsed,
    setIsRequestsCollapsed,
    startResizingSessions,
    startResizingRequests,
  } = useResizablePanels();

  const {
    sessionList,
    currentSession,
    isLoadingList,
    isLoadingSession,
    loadingExchangeSequenceId,
    watchStatus,
    selectedSessionId,
    setSelectedSessionId,
    selectedExchangeId,
    setSelectedExchangeId,
    deleteSession,
    selectedExchange: currentExchange,
  } = useSessions({ apiBase: API_BASE, pollMs: 2000, isNewestFirst });

  const { annotations, setAnnotations, ensureLoaded, updateSessionNote, updateRequestNote } = useAnnotations({
    apiBase: API_BASE,
  });

  // Ensure annotations are loaded when session changes (fallback)
  useEffect(() => {
    if (!selectedSessionId) return;
    if (annotations[selectedSessionId]) return;
    void ensureLoaded(selectedSessionId);
  }, [annotations, ensureLoaded, selectedSessionId]);

  const filteredExchanges = useMemo(() => {
    if (!currentSession) return [];
    if (!systemPromptFilter) return currentSession.exchanges;
    return currentSession.exchanges.filter(
      (ex) => stringToColor(ex.systemPromptKey) === systemPromptFilter
    );
  }, [currentSession, systemPromptFilter]);

  const handleDeleteSession = async (sessionId: string) => {
    const deleted = await deleteSession(sessionId);
    if (deleted) {
      setAnnotations((prev) => {
        const next = { ...prev };
        delete next[sessionId];
        return next;
      });
    }

    return deleted;
  };

  const currentExchangeIndex = useMemo(() => {
    if (!selectedExchangeId) return -1;
    return filteredExchanges.findIndex((ex) => ex.id === selectedExchangeId);
  }, [filteredExchanges, selectedExchangeId]);

  const handleSelectSession = (sessionId: string) => {
    setSelectedSessionId(sessionId);
    if (isMobile) setDrawerTab('requests');
  };

  const handleSelectExchange = (exchangeId: string) => {
    setSelectedExchangeId(exchangeId);
    if (isMobile) setIsDrawerOpen(false);
  };

  const handleStepExchange = (delta: -1 | 1) => {
    const nextIdx = currentExchangeIndex + delta;
    if (nextIdx >= 0 && nextIdx < filteredExchanges.length) {
      setSelectedExchangeId(filteredExchanges[nextIdx].id);
    }
  };

  return (
    <div
      className={`${
        isDarkMode ? 'dark' : ''
      } h-dvh w-full flex flex-col md:flex-row bg-gray-50 dark:bg-[#0f172a] text-slate-900 dark:text-slate-200 overflow-hidden font-sans selection:bg-blue-200 dark:selection:bg-blue-500/30 transition-colors duration-200`}
    >
      {sessionList.length === 0 ? (
        <EmptyState
          isDarkMode={isDarkMode}
          isLoadingList={isLoadingList}
          onToggleTheme={toggleTheme}
          outputDir={watchStatus?.output_dir ?? null}
          isDefaultOutputDir={watchStatus?.is_default_output_dir ?? false}
          isRecording={watchStatus?.active ?? false}
          recordingSessionId={watchStatus?.session_id ?? null}
          watchMode={watchStatus?.mode ?? null}
        />
      ) : isMobile ? (
        <>
          {/* Mobile Top Bar */}
          <div
            aria-hidden={isDrawerOpen || undefined}
            className="flex-shrink-0 h-12 border-b border-gray-200 dark:border-slate-800 bg-white dark:bg-[#0b1120] px-3 flex items-center justify-between gap-2"
          >
            <button
              ref={drawerTriggerRef}
              type="button"
              onClick={() => setIsDrawerOpen(true)}
              aria-expanded={isDrawerOpen}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium bg-gray-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200"
              aria-label="Open navigation drawer"
            >
              <Menu size={15} />
              <span>Sessions</span>
            </button>

            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => handleStepExchange(-1)}
                disabled={currentExchangeIndex <= 0}
                className="p-1.5 rounded-md text-slate-600 dark:text-slate-300 disabled:opacity-30 hover:bg-gray-100 dark:hover:bg-slate-800"
                title="Previous request"
              >
                <ChevronLeft size={16} />
              </button>
              <span className="text-xs font-mono font-semibold text-slate-600 dark:text-slate-300 px-2 text-center">
                {currentExchange?.sequenceId ? `#${currentExchange.sequenceId}` : '—'}
              </span>
              <button
                type="button"
                onClick={() => handleStepExchange(1)}
                disabled={currentExchangeIndex < 0 || currentExchangeIndex >= filteredExchanges.length - 1}
                className="p-1.5 rounded-md text-slate-600 dark:text-slate-300 disabled:opacity-30 hover:bg-gray-100 dark:hover:bg-slate-800"
                title="Next request"
              >
                <ChevronRight size={16} />
              </button>
            </div>

            <a
              href="https://github.com/chouzz/llm-interceptor"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 px-2 py-1.5 rounded-md text-xs text-slate-500 dark:text-slate-400 hover:text-blue-600 dark:hover:text-blue-400"
              title="GitHub: chouzz/llm-interceptor"
            >
              <span>GitHub</span>
              <ExternalLink size={12} />
            </a>
          </div>

          {/* Mobile Main Details View */}
          <div
            aria-hidden={isDrawerOpen || undefined}
            className="flex-1 min-w-0 min-h-0 flex"
          >
            <ExchangeDetailsPane
              currentExchange={currentExchange}
              sessionExchanges={filteredExchanges}
              isLoadingSession={isLoadingSession}
              isLoadingExchangeDetails={
                !!currentExchange &&
                ((!currentExchange.hasFullDetails && currentExchange.id === selectedExchangeId) ||
                  loadingExchangeSequenceId === currentExchange.sequenceId)
              }
              onSelectExchange={handleSelectExchange}
            />
          </div>

          {/* Mobile Slide-Over Drawer */}
          {isDrawerOpen && (
            <div className="fixed inset-0 z-50 flex">
              <div
                className="fixed inset-0 bg-black/45 backdrop-blur-[1px]"
                onClick={() => setIsDrawerOpen(false)}
              />
              <aside
                ref={drawerRef}
                role="dialog"
                aria-modal="true"
                aria-label="Sessions and requests navigation"
                className="relative z-10 w-[85vw] max-w-sm h-full flex flex-col bg-white dark:bg-[#0b1120] border-r border-gray-200 dark:border-slate-800 shadow-2xl"
              >
                <div className="flex-shrink-0 px-3 py-2 border-b border-gray-200 dark:border-slate-800 flex items-center justify-between gap-2">
                  <div className="flex flex-1 bg-gray-100 dark:bg-slate-800 p-0.5 rounded-lg">
                    <button
                      type="button"
                      onClick={() => setDrawerTab('sessions')}
                      className={`flex-1 py-1 text-xs font-medium rounded-md transition-colors ${
                        drawerTab === 'sessions'
                          ? 'bg-white dark:bg-slate-700 text-slate-900 dark:text-white shadow-sm'
                          : 'text-slate-500 dark:text-slate-400'
                      }`}
                    >
                      Sessions ({sessionList.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setDrawerTab('requests')}
                      className={`flex-1 py-1 text-xs font-medium rounded-md transition-colors ${
                        drawerTab === 'requests'
                          ? 'bg-white dark:bg-slate-700 text-slate-900 dark:text-white shadow-sm'
                          : 'text-slate-500 dark:text-slate-400'
                      }`}
                    >
                      Requests ({filteredExchanges.length})
                    </button>
                  </div>
                  <button
                    ref={drawerCloseRef}
                    type="button"
                    onClick={() => setIsDrawerOpen(false)}
                    className="p-1.5 rounded-md text-slate-500 hover:bg-gray-100 dark:hover:bg-slate-800"
                    aria-label="Close drawer"
                  >
                    <X size={16} />
                  </button>
                </div>

                <div className="flex-1 min-h-0 flex">
                  {drawerTab === 'sessions' ? (
                    <SessionsSidebar
                      width="100%"
                      isCollapsed={false}
                      setIsCollapsed={setIsSessionsCollapsed}
                      onStartResize={startResizingSessions}
                      sessionList={sessionList}
                      selectedSessionId={selectedSessionId}
                      onSelectSession={handleSelectSession}
                      isDarkMode={isDarkMode}
                      onToggleTheme={toggleTheme}
                      isNewestFirst={isNewestFirst}
                      onToggleSortOrder={toggleSortOrder}
                      annotations={annotations}
                      onUpdateSessionNote={updateSessionNote}
                      onDeleteSession={handleDeleteSession}
                      appVersion={watchStatus?.version}
                      appCommit={watchStatus?.commit || __BUILD_COMMIT__ || null}
                    />
                  ) : (
                    <MemoizedRequestsPane
                      width="100%"
                      isCollapsed={false}
                      setIsCollapsed={setIsRequestsCollapsed}
                      onStartResize={startResizingRequests}
                      currentSessionName={currentSession?.name}
                      filteredExchanges={filteredExchanges}
                      isLoadingSession={isLoadingSession}
                      selectedExchangeId={selectedExchangeId}
                      onSelectExchange={handleSelectExchange}
                      systemPromptFilter={systemPromptFilter}
                      setSystemPromptFilter={setSystemPromptFilter}
                      selectedSessionId={selectedSessionId}
                      annotations={annotations}
                      onUpdateRequestNote={updateRequestNote}
                    />
                  )}
                </div>
              </aside>
            </div>
          )}
        </>
      ) : (
        <>
          <SessionsSidebar
            width={sessionsWidth}
            isCollapsed={isSessionsCollapsed}
            setIsCollapsed={setIsSessionsCollapsed}
            onStartResize={startResizingSessions}
            sessionList={sessionList}
            selectedSessionId={selectedSessionId}
            onSelectSession={handleSelectSession}
            isDarkMode={isDarkMode}
            onToggleTheme={toggleTheme}
            isNewestFirst={isNewestFirst}
            onToggleSortOrder={toggleSortOrder}
            annotations={annotations}
            onUpdateSessionNote={updateSessionNote}
            onDeleteSession={handleDeleteSession}
            appVersion={watchStatus?.version}
            appCommit={watchStatus?.commit || __BUILD_COMMIT__ || null}
          />

          <MemoizedRequestsPane
            width={requestsWidth}
            isCollapsed={isRequestsCollapsed}
            setIsCollapsed={setIsRequestsCollapsed}
            onStartResize={startResizingRequests}
            currentSessionName={currentSession?.name}
            filteredExchanges={filteredExchanges}
            isLoadingSession={isLoadingSession}
            selectedExchangeId={selectedExchangeId}
            onSelectExchange={handleSelectExchange}
            systemPromptFilter={systemPromptFilter}
            setSystemPromptFilter={setSystemPromptFilter}
            selectedSessionId={selectedSessionId}
            annotations={annotations}
            onUpdateRequestNote={updateRequestNote}
          />

          <ExchangeDetailsPane
            currentExchange={currentExchange}
            sessionExchanges={filteredExchanges}
            isLoadingSession={isLoadingSession}
            isLoadingExchangeDetails={
              !!currentExchange &&
              ((!currentExchange.hasFullDetails && currentExchange.id === selectedExchangeId) ||
                loadingExchangeSequenceId === currentExchange.sequenceId)
            }
            onSelectExchange={handleSelectExchange}
          />
        </>
      )}
    </div>
  );
};

export default App;
