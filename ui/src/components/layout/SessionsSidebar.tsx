import React, { useState, useCallback, useEffect, useMemo } from 'react';
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  FolderOpen,
  MessageCircle,
  Moon,
  Pencil,
  Sun,
  Trash2,
  X,
} from 'lucide-react';
import type { AnnotationData, SessionSummary } from '../../types';
import { formatDuration, formatTimestamp } from '../../utils';
import { copyToClipboard } from '../../utils/ui';
import { Tooltip } from '../common/Tooltip';

export const SessionsSidebar: React.FC<{
  width: number | string;
  isCollapsed: boolean;
  setIsCollapsed: (v: boolean) => void;
  onStartResize: (e: React.MouseEvent) => void;

  sessionList: SessionSummary[];
  selectedSessionId: string | null;
  onSelectSession: (sessionId: string) => void;

  isDarkMode: boolean;
  onToggleTheme: () => void;
  isNewestFirst: boolean;
  onToggleSortOrder: () => void;

  annotations: Record<string, AnnotationData>;
  onUpdateSessionNote: (sessionId: string, note: string) => void;
  onDeleteSession: (sessionId: string) => Promise<boolean>;
  appVersion?: string;
  appCommit?: string | null;
}> = ({
  width,
  isCollapsed,
  setIsCollapsed,
  onStartResize,
  sessionList,
  selectedSessionId,
  onSelectSession,
  isDarkMode,
  onToggleTheme,
  isNewestFirst,
  onToggleSortOrder,
  annotations,
  onUpdateSessionNote,
  onDeleteSession,
  appVersion,
  appCommit,
}) => {
  const [editingSessionNote, setEditingSessionNote] = useState<string | null>(null);
  const [pendingDeleteSessionId, setPendingDeleteSessionId] = useState<string | null>(null);
  const [deletingSessionIds, setDeletingSessionIds] = useState<Set<string>>(() => new Set());
  const [copiedVersion, setCopiedVersion] = useState(false);

  // Auto-cancel inline delete confirmation after a short idle window
  useEffect(() => {
    if (!pendingDeleteSessionId) {
      return;
    }

    const timer = window.setTimeout(() => {
      setPendingDeleteSessionId((current) =>
        current === pendingDeleteSessionId ? null : current
      );
    }, 4000);

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setPendingDeleteSessionId(null);
      }
    };
    window.addEventListener('keydown', onKeyDown);

    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('keydown', onKeyDown);
    };
  }, [pendingDeleteSessionId]);

  const handleRequestDeleteSession = useCallback((sessionId: string) => {
    setEditingSessionNote(null);
    setPendingDeleteSessionId(sessionId);
  }, []);

  const handleCancelDeleteSession = useCallback(() => {
    setPendingDeleteSessionId(null);
  }, []);

  const handleConfirmDeleteSession = useCallback(async (sessionId: string) => {
    setPendingDeleteSessionId((current) => (current === sessionId ? null : current));
    setDeletingSessionIds((prev) => {
      if (prev.has(sessionId)) return prev;
      const next = new Set(prev);
      next.add(sessionId);
      return next;
    });
    try {
      await onDeleteSession(sessionId);
    } finally {
      setDeletingSessionIds((prev) => {
        if (!prev.has(sessionId)) return prev;
        const next = new Set(prev);
        next.delete(sessionId);
        return next;
      });
    }
  }, [onDeleteSession]);

  const versionLabel = appVersion
    ? `lli v${appVersion}${appCommit ? ` (${appCommit})` : ''}`
    : appCommit
      ? `lli (${appCommit})`
      : '';

  const handleCopyVersion = useCallback(() => {
    if (!versionLabel) return;
    void copyToClipboard(versionLabel).then((ok) => {
      if (ok) {
        setCopiedVersion(true);
        setTimeout(() => setCopiedVersion(false), 1500);
      }
    });
  }, [versionLabel]);

  // Memoize callback functions
  const handleToggleCollapse = useCallback(() => {
    setIsCollapsed(!isCollapsed);
  }, [isCollapsed, setIsCollapsed]);

  // Memoize rendered sessions
  const renderedSessions = useMemo(() => {
    const orderedSessions = isNewestFirst ? [...sessionList].reverse() : sessionList;

    return orderedSessions.map((session) => {
      const sessionNote = annotations[session.id]?.session_note ?? session.session_note ?? '';
      const hasNote = sessionNote.length > 0;
      const isEditing = editingSessionNote === session.id;
      const isSelected = selectedSessionId === session.id;
      const isPendingDelete = pendingDeleteSessionId === session.id;
      const isDeleting = deletingSessionIds.has(session.id);

      return (
        <SessionItem
          key={session.id}
          session={session}
          isCollapsed={isCollapsed}
          isSelected={isSelected}
          isEditing={isEditing}
          isPendingDelete={isPendingDelete}
          isDeleting={isDeleting}
          sessionNote={sessionNote}
          hasNote={hasNote}
          onSelectSession={onSelectSession}
          onSetIsCollapsed={setIsCollapsed}
          onSetEditingSessionNote={setEditingSessionNote}
          onUpdateSessionNote={onUpdateSessionNote}
          onRequestDeleteSession={handleRequestDeleteSession}
          onCancelDeleteSession={handleCancelDeleteSession}
          onConfirmDeleteSession={handleConfirmDeleteSession}
        />
      );
    });
  }, [
    sessionList,
    isNewestFirst,
    annotations,
    editingSessionNote,
    pendingDeleteSessionId,
    deletingSessionIds,
    selectedSessionId,
    isCollapsed,
    onSelectSession,
    setIsCollapsed,
    onUpdateSessionNote,
    handleRequestDeleteSession,
    handleCancelDeleteSession,
    handleConfirmDeleteSession,
  ]);

  return (
    <div
      style={{ width: isCollapsed ? '48px' : width }}
      className="flex-shrink-0 border-r border-gray-200 dark:border-slate-800 bg-white dark:bg-[#0b1120] flex flex-col relative transition-all duration-300 ease-in-out"
    >
      {/* Sessions Header */}
      <div
        className={`p-4 border-b border-gray-200 dark:border-slate-800 flex items-center ${
          isCollapsed ? 'justify-center flex-col gap-4' : 'justify-between'
        }`}
      >
        {!isCollapsed && (
          <div className="flex items-center gap-2">
            <Activity size={18} className="text-blue-600 dark:text-blue-500" />
            <h2 className="font-bold text-sm tracking-wide text-slate-700 dark:text-slate-200">
              SESSIONS
            </h2>
          </div>
        )}

        <div className={`flex ${isCollapsed ? 'flex-col gap-3' : 'gap-1'}`}>
          <button
            onClick={handleToggleCollapse}
            className="hidden md:inline-flex p-1.5 hover:bg-gray-100 dark:hover:bg-slate-800 rounded text-slate-500 dark:text-slate-400 transition-colors"
            title={isCollapsed ? 'Expand' : 'Collapse'}
            type="button"
          >
            {isCollapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
          </button>
          {!isCollapsed && (
            <button
              onClick={onToggleSortOrder}
              className="p-1.5 hover:bg-gray-100 dark:hover:bg-slate-800 rounded text-slate-500 dark:text-slate-400 transition-colors"
              title={isNewestFirst ? 'Sort: newest first' : 'Sort: oldest first'}
              type="button"
            >
              {isNewestFirst ? <ArrowDown size={14} /> : <ArrowUp size={14} />}
            </button>
          )}
          {!isCollapsed && (
            <button
              onClick={onToggleTheme}
              className="p-1.5 hover:bg-gray-100 dark:hover:bg-slate-800 rounded text-slate-500 dark:text-slate-400 transition-colors"
              title="Toggle Theme"
              type="button"
            >
              {isDarkMode ? <Sun size={14} /> : <Moon size={14} />}
            </button>
          )}
        </div>
      </div>

      {/* Sessions List */}
      <div className="overflow-y-auto flex-1 p-2 space-y-1 custom-scrollbar">
        {renderedSessions}
      </div>

      {/* Version Footer */}
      {versionLabel && (
        <div
          className={`flex-shrink-0 border-t border-gray-200 dark:border-slate-800 ${
            isCollapsed ? 'px-1 py-2 flex justify-center' : 'px-3 py-2'
          }`}
        >
          <button
            type="button"
            onClick={handleCopyVersion}
            title={copiedVersion ? 'Copied!' : `${versionLabel} — click to copy`}
            className={`w-full text-left font-mono text-[11px] text-slate-400 dark:text-slate-500 hover:text-slate-600 dark:hover:text-slate-300 transition-colors truncate ${
              isCollapsed ? 'text-center text-[10px]' : 'flex items-center justify-between gap-2'
            }`}
          >
            {isCollapsed ? (
              <span>{appVersion ? `v${appVersion}` : appCommit}</span>
            ) : (
              <>
                <span className="truncate">{versionLabel}</span>
                {copiedVersion && <Check size={11} className="text-emerald-500 flex-shrink-0" />}
              </>
            )}
          </button>
        </div>
      )}

      {/* Resizer Handle */}
      {!isCollapsed && (
        <div
          className="hidden md:flex absolute top-0 right-0 w-1 h-full cursor-col-resize hover:bg-blue-500/50 transition-colors z-10 items-center justify-center group"
          onMouseDown={onStartResize}
        >
          <div className="w-[1px] h-full bg-gray-200 dark:bg-slate-800 group-hover:bg-blue-500"></div>
        </div>
      )}
    </div>
  );
};

const SessionItem = React.memo<{
  session: SessionSummary;
  isCollapsed: boolean;
  isSelected: boolean;
  isEditing: boolean;
  isPendingDelete: boolean;
  isDeleting: boolean;
  sessionNote: string;
  hasNote: boolean;
  onSelectSession: (sessionId: string) => void;
  onSetIsCollapsed: (collapsed: boolean) => void;
  onSetEditingSessionNote: (sessionId: string | null) => void;
  onUpdateSessionNote: (sessionId: string, note: string) => void;
  onRequestDeleteSession: (sessionId: string) => void;
  onCancelDeleteSession: () => void;
  onConfirmDeleteSession: (sessionId: string) => Promise<void>;
}>(({
  session,
  isCollapsed,
  isSelected,
  isEditing,
  isPendingDelete,
  isDeleting,
  sessionNote,
  hasNote,
  onSelectSession,
  onSetIsCollapsed,
  onSetEditingSessionNote,
  onUpdateSessionNote,
  onRequestDeleteSession,
  onCancelDeleteSession,
  onConfirmDeleteSession,
}) => {
  const handleSelectSession = useCallback(() => {
    onSelectSession(session.id);
    if (isCollapsed) onSetIsCollapsed(false);
  }, [session.id, onSelectSession, isCollapsed, onSetIsCollapsed]);

  const handleToggleEdit = useCallback(() => {
    onSetEditingSessionNote(isEditing ? null : session.id);
  }, [isEditing, session.id, onSetEditingSessionNote]);

  const handleUpdateNote = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    onUpdateSessionNote(session.id, e.target.value);
  }, [session.id, onUpdateSessionNote]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') {
      onSetEditingSessionNote(null);
    } else if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      onSetEditingSessionNote(null);
    }
  }, [onSetEditingSessionNote]);

  const handleSaveNote = useCallback(() => {
    onSetEditingSessionNote(null);
  }, [onSetEditingSessionNote]);

  const handleEditNote = useCallback(() => {
    onSetEditingSessionNote(session.id);
  }, [session.id, onSetEditingSessionNote]);

  const handleRequestDelete = useCallback((e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    onRequestDeleteSession(session.id);
  }, [session.id, onRequestDeleteSession]);

  const handleCancelDelete = useCallback((e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    onCancelDeleteSession();
  }, [onCancelDeleteSession]);

  const handleConfirmDelete = useCallback((e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    void onConfirmDeleteSession(session.id);
  }, [session.id, onConfirmDeleteSession]);

  const isSessionActive = session.status === 'active';
  const sessionTooltip = [
    session.id,
    session.agent ? `Agent: ${session.agent}` : null,
    session.external_session_id ? `External ID: ${session.external_session_id}` : null,
    session.status ? `Status: ${session.status}` : null,
  ]
    .filter(Boolean)
    .join('\n');

  return (
    <div>
      {/* Collapsed state */}
      {isCollapsed ? (
        <div
          onClick={handleSelectSession}
          title={sessionTooltip}
          className={`h-12 flex items-center justify-center cursor-pointer border-b border-gray-100 dark:border-slate-800/50 relative rounded-lg mb-1 ${
            isSelected ? 'bg-blue-50 dark:bg-slate-800' : ''
          }`}
        >
          <FolderOpen
            size={20}
            className={
              isSelected
                ? 'text-blue-600 dark:text-blue-400'
                : 'text-slate-400 dark:text-slate-600'
            }
          />
          {hasNote && <div className="absolute top-1 right-1 w-2 h-2 bg-amber-500 rounded-full"></div>}
          {isSessionActive && (
            <div className="absolute bottom-1 right-1 w-2 h-2 bg-emerald-500 rounded-full animate-pulse"></div>
          )}
        </div>
      ) : (
        <div>
          <div
            onClick={handleSelectSession}
            className={`px-3 py-3 border-b border-gray-100 dark:border-slate-800/50 cursor-pointer transition-colors group relative rounded-lg mb-1 ${
              isPendingDelete || isDeleting
                ? 'bg-red-50/70 dark:bg-red-950/25 ring-1 ring-red-300/80 dark:ring-red-800/70 z-10'
                : isSelected
                  ? 'bg-blue-50 dark:bg-slate-800/80 shadow-md z-10'
                  : 'hover:bg-gray-50 dark:hover:bg-slate-800/30'
            }`}
            title={sessionTooltip}
          >
            {/* Action Buttons (appear on hover, stay visible while confirming or deleting) */}
            <div
              className={`absolute right-2 top-2 flex items-center gap-1 transition-opacity z-20 ${
                isPendingDelete || isDeleting ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'
              }`}
            >
              {isPendingDelete || isDeleting ? (
                <>
                  <button
                    onClick={handleConfirmDelete}
                    disabled={isDeleting}
                    className="inline-flex items-center gap-1 px-2 py-1 text-[11px] font-medium bg-red-600 hover:bg-red-700 disabled:opacity-60 text-white rounded shadow-sm transition-colors"
                    title="Confirm delete (removes local files permanently)"
                    type="button"
                  >
                    <Trash2 size={11} />
                    <span>{isDeleting ? 'Deleting…' : 'Delete'}</span>
                  </button>
                  <button
                    onClick={handleCancelDelete}
                    disabled={isDeleting}
                    className="p-1 bg-white dark:bg-slate-700 hover:bg-gray-100 dark:hover:bg-slate-600 disabled:opacity-60 rounded shadow-sm transition-colors"
                    title="Cancel (Esc)"
                    aria-label="Cancel delete"
                    type="button"
                  >
                    <X size={12} className="text-slate-500 dark:text-slate-300" />
                  </button>
                </>
              ) : (
                <>
                  <button
                    onClick={(e) => { e.stopPropagation(); handleToggleEdit(); }}
                    className="p-1.5 bg-white dark:bg-slate-700 rounded shadow-sm hover:scale-110"
                    title="Edit note"
                    type="button"
                  >
                    <Pencil size={12} className="text-slate-500 dark:text-slate-300" />
                  </button>
                  <button
                    onClick={handleRequestDelete}
                    className="p-1.5 bg-white dark:bg-slate-700 rounded shadow-sm hover:scale-110"
                    title="Delete session"
                    type="button"
                  >
                    <Trash2 size={12} className="text-red-500 dark:text-red-400" />
                  </button>
                </>
              )}
            </div>

            {/* Selection indicator */}
            {isSelected && (
              <div className="absolute left-0 top-3 bottom-3 w-1 bg-blue-500 rounded-r-full"></div>
            )}

            <div className="flex items-center justify-between gap-2 mb-1">
              <div className="flex items-center gap-2 min-w-0 flex-1">
                <FolderOpen
                  size={16}
                  className={
                    isSelected
                      ? 'text-blue-600 dark:text-blue-400 flex-shrink-0'
                      : 'text-slate-400 dark:text-slate-600 flex-shrink-0'
                  }
                />
                {isSessionActive && (
                  <span
                    className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse flex-shrink-0"
                    title="Active session"
                  />
                )}
                <span className="font-semibold truncate text-slate-700 dark:text-slate-200" title={sessionTooltip}>
                  {session.id.replace('session_', '')}
                </span>
              </div>
              <div className="flex items-center gap-1 text-xs text-slate-400 dark:text-slate-500 flex-shrink-0">
                <span>{session.request_count}</span>
                {hasNote && !isEditing && <MessageCircle size={10} className="text-amber-500" />}
              </div>
            </div>
            <div className="text-xs text-slate-400 dark:text-slate-500 flex items-center justify-between gap-2">
              <span className="flex-shrink-0">{formatTimestamp(session.timestamp)}</span>
              {session.agent && (
                <span
                  className="px-1.5 py-0.5 text-[10px] font-medium rounded bg-blue-100 text-blue-700 dark:bg-blue-950/60 dark:text-blue-300 truncate max-w-[45%]"
                  title={session.external_session_id ? `${session.agent} (${session.external_session_id})` : session.agent}
                >
                  {session.agent}
                </span>
              )}
            </div>
            <div className="text-xs text-slate-400 dark:text-slate-500 flex items-center gap-1 mt-0.5">
              <Clock size={10} />
              <span>{formatDuration(session.duration_ms)}</span>
            </div>

            {/* Note Section - inside the card */}
            {!isEditing && hasNote && (
              <Tooltip text={sessionNote}>
                <div
                  className="mt-2 px-2 py-1 text-[10px] text-amber-700 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/20 rounded border-l-2 border-amber-400 dark:border-amber-600 cursor-pointer hover:bg-amber-100 dark:hover:bg-amber-950/30 transition-colors truncate"
                  onClick={(e) => { e.stopPropagation(); handleEditNote(); }}
                  title="Click to edit"
                >
                  {sessionNote}
                </div>
              </Tooltip>
            )}

            {/* Note Editor - inside the card */}
            {isEditing && (
              <div className="mt-2 relative">
                <textarea
                  autoFocus
                  value={sessionNote}
                  onChange={handleUpdateNote}
                  onKeyDown={handleKeyDown}
                  onBlur={handleSaveNote}
                  placeholder="Add a note..."
                  maxLength={10000}
                  className="w-full text-xs p-1.5 pr-6 border border-amber-300 dark:border-amber-700 rounded bg-amber-50 dark:bg-amber-950/30 text-slate-700 dark:text-slate-200 placeholder-slate-400 dark:placeholder-slate-500 resize-none focus:outline-none focus:ring-1 focus:ring-amber-400 dark:focus:ring-amber-600"
                  rows={2}
                  onClick={(e) => e.stopPropagation()}
                />
                <button
                  onClick={(e) => { e.stopPropagation(); handleSaveNote(); }}
                  className="absolute top-1 right-1 p-0.5 hover:bg-amber-200 dark:hover:bg-amber-800 rounded text-amber-600 dark:text-amber-400"
                  title="Done (Enter)"
                  type="button"
                >
                  <Check size={10} />
                </button>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
});
