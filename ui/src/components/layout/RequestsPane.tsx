import React, { useState, useCallback, useEffect, useMemo, useRef, memo } from 'react';
import { createPortal } from 'react-dom';
import {
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  Coins,
  Cpu,
  Filter,
  MessageCircle,
  Pencil,
  Wrench,
  X,
} from 'lucide-react';
import type { AnnotationData, NormalizedExchange, ResponseToolCall } from '../../types';
import { formatDuration, formatTimestamp } from '../../utils';
import { computeCacheBreakdown } from '../../utils/cache';
import { stringToColor } from '../../utils/ui';
import { Tooltip } from '../common/Tooltip';

export const RequestsPane: React.FC<{
  width: number | string;
  isCollapsed: boolean;
  setIsCollapsed: (v: boolean) => void;
  onStartResize: (e: React.MouseEvent) => void;

  currentSessionName?: string;
  filteredExchanges: NormalizedExchange[];
  isLoadingSession: boolean;
  selectedExchangeId: string | null;
  onSelectExchange: (exchangeId: string) => void;

  systemPromptFilter: string | null;
  setSystemPromptFilter: (v: string | null) => void;

  selectedSessionId: string | null;
  annotations: Record<string, AnnotationData>;
  onUpdateRequestNote: (sessionId: string, sequenceId: string, note: string) => void;
}> = ({
  width,
  isCollapsed,
  setIsCollapsed,
  onStartResize,
  currentSessionName,
  filteredExchanges,
  isLoadingSession,
  selectedExchangeId,
  onSelectExchange,
  systemPromptFilter,
  setSystemPromptFilter,
  selectedSessionId,
  annotations,
  onUpdateRequestNote,
}) => {
  const [editingRequestNote, setEditingRequestNote] = useState<string | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewportHeight, setViewportHeight] = useState(0);
  const [heightVersion, setHeightVersion] = useState(0);
  const [highlightedExchangeId, setHighlightedExchangeId] = useState<string | null>(null);
  const highlightTimerRef = useRef<number | null>(null);
  const prevSelectedExchangeIdRef = useRef<string | null>(null);
  const pendingScrollExchangeIdRef = useRef<string | null>(null);
  const scrollAdjustAttemptsRef = useRef(0);
  const itemHeightsRef = useRef<{
    collapsed: Record<string, number>;
    expanded: Record<string, number>;
  }>({ collapsed: {}, expanded: {} });

  const heightMode = isCollapsed ? 'collapsed' : 'expanded';
  const estimatedRowHeight = isCollapsed ? 48 : 96;
  const overscanRows = isCollapsed ? 12 : 6;

  // Cache expensive color calculations
  const exchangeColors = useMemo(() => {
    const colors: Record<string, string> = {};
    filteredExchanges.forEach((exchange) => {
      colors[exchange.id] = stringToColor(exchange.systemPromptKey);
    });
    return colors;
  }, [filteredExchanges]);

  // Stable identity key for the exchange list so that lazy detail merges (which
  // create a new array reference) do NOT reset measured heights. Reset only when
  // the actual set of exchanges changes (session switch, filter, new request).
  const exchangeListKey = useMemo(
    () => filteredExchanges.map((exchange) => exchange.id).join('|'),
    [filteredExchanges]
  );

  // Memoize callback functions to prevent unnecessary re-renders
  const handleToggleCollapse = useCallback(() => {
    setIsCollapsed(!isCollapsed);
  }, [isCollapsed, setIsCollapsed]);

  const handleClearFilter = useCallback(() => {
    setSystemPromptFilter(null);
  }, [setSystemPromptFilter]);

  const handleScroll = useCallback((e: React.UIEvent<HTMLDivElement>) => {
    setScrollTop(e.currentTarget.scrollTop);
  }, []);

  useEffect(() => {
    const container = scrollContainerRef.current;
    if (!container) return;

    const updateViewportHeight = () => {
      setViewportHeight(container.clientHeight);
    };

    updateViewportHeight();
    const resizeObserver = new ResizeObserver(updateViewportHeight);
    resizeObserver.observe(container);

    return () => resizeObserver.disconnect();
  }, []);

  useEffect(() => {
    const validIds = new Set(exchangeListKey ? exchangeListKey.split('|') : []);
    let pruned = false;
    for (const mode of ['collapsed', 'expanded'] as const) {
      const heights = itemHeightsRef.current[mode];
      for (const id of Object.keys(heights)) {
        if (!validIds.has(id)) {
          delete heights[id];
          pruned = true;
        }
      }
    }
    if (pruned) {
      setHeightVersion((version) => version + 1);
    }
  }, [exchangeListKey]);

  useEffect(() => {
    setScrollTop(0);
    scrollContainerRef.current?.scrollTo({ top: 0, behavior: 'auto' });
  }, [selectedSessionId, systemPromptFilter, isCollapsed]);

  const handleItemHeightChange = useCallback(
    (exchangeId: string, height: number) => {
      const nextHeight = Math.ceil(height);
      const heights = itemHeightsRef.current[heightMode];
      if (heights[exchangeId] === nextHeight) {
        return;
      }

      heights[exchangeId] = nextHeight;
      setHeightVersion((version) => version + 1);
    },
    [heightMode]
  );

  // Memoize computed values
  const requestCount = useMemo(() => filteredExchanges.length, [filteredExchanges.length]);
  const { totalLatencyMs, failedCount } = useMemo(() => {
    return filteredExchanges.reduce(
      (acc, exchange) => {
        if (exchange.latencyMs > 0) {
          acc.totalLatencyMs += exchange.latencyMs;
        }

        if (exchange.statusCode >= 400 || (exchange.statusCode === 0 && exchange.rawResponse !== null)) {
          acc.failedCount += 1;
        }

        return acc;
      },
      { totalLatencyMs: 0, failedCount: 0 }
    );
  }, [filteredExchanges]);

  const itemMetrics = useMemo(() => {
    let offset = 0;
    const heights = itemHeightsRef.current[heightMode];
    return filteredExchanges.map((exchange) => {
      const height = heights[exchange.id] ?? estimatedRowHeight;
      const metric = { id: exchange.id, top: offset, height, bottom: offset + height };
      offset += height;
      return metric;
    });
  }, [estimatedRowHeight, filteredExchanges, heightMode, heightVersion]);

  const totalHeight = itemMetrics.length > 0 ? itemMetrics[itemMetrics.length - 1].bottom : 0;

  const { startIndex, endIndex } = useMemo(() => {
    if (itemMetrics.length === 0) {
      return { startIndex: 0, endIndex: -1 };
    }

    const overscanPx = estimatedRowHeight * overscanRows;
    const visibleTop = Math.max(scrollTop - overscanPx, 0);
    const visibleBottom = scrollTop + Math.max(viewportHeight, estimatedRowHeight) + overscanPx;

    // Binary search for start index (first item with bottom >= visibleTop)
    let lo = 0, hi = itemMetrics.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (itemMetrics[mid].bottom < visibleTop) lo = mid + 1;
      else hi = mid;
    }
    const start = lo;

    // Binary search for end index (first item with top > visibleBottom)
    lo = start; hi = itemMetrics.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (itemMetrics[mid].top <= visibleBottom) lo = mid + 1;
      else hi = mid;
    }
    const end = lo;

    return {
      startIndex: Math.max(0, start),
      endIndex: Math.min(itemMetrics.length - 1, Math.max(start, end - 1)),
    };
  }, [estimatedRowHeight, itemMetrics, overscanRows, scrollTop, viewportHeight]);

  useEffect(() => {
    return () => {
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
    };
  }, []);

  // Cancel pending programmatic scroll as soon as the user interacts with scrolling
  const cancelPendingScroll = useCallback(() => {
    pendingScrollExchangeIdRef.current = null;
  }, []);

  // Scroll selected request into view and keep adjusting until measured row heights settle
  useEffect(() => {
    if (!selectedExchangeId) {
      prevSelectedExchangeIdRef.current = null;
      pendingScrollExchangeIdRef.current = null;
      scrollAdjustAttemptsRef.current = 0;
      return;
    }

    const isNewSelection = prevSelectedExchangeIdRef.current !== selectedExchangeId;
    if (isNewSelection) {
      prevSelectedExchangeIdRef.current = selectedExchangeId;
      scrollAdjustAttemptsRef.current = 0;
      pendingScrollExchangeIdRef.current = selectedExchangeId;
    }

    if (pendingScrollExchangeIdRef.current !== selectedExchangeId) {
      return;
    }

    const container = scrollContainerRef.current;
    if (!container) return;

    const metric = itemMetrics.find((item) => item.id === selectedExchangeId);
    if (!metric) return;

    const viewTop = container.scrollTop;
    const viewHeight = container.clientHeight;
    if (viewHeight <= 0) return;

    const viewBottom = viewTop + viewHeight;
    const isTargetMeasured = itemHeightsRef.current[heightMode][selectedExchangeId] !== undefined;
    const isFullyVisible = metric.top >= viewTop && metric.bottom <= viewBottom;

    if (isFullyVisible && isTargetMeasured) {
      pendingScrollExchangeIdRef.current = null;
      return;
    }

    if (scrollAdjustAttemptsRef.current >= 5) {
      pendingScrollExchangeIdRef.current = null;
      return;
    }

    const maxScrollTop = Math.max(0, totalHeight - viewHeight);
    const targetTop = Math.min(
      maxScrollTop,
      Math.max(0, metric.top - (viewHeight - metric.height) / 2)
    );
    const isFirstAttempt = scrollAdjustAttemptsRef.current === 0;
    scrollAdjustAttemptsRef.current += 1;

    container.scrollTo({ top: targetTop, behavior: isFirstAttempt ? 'smooth' : 'auto' });
    setScrollTop(targetTop);

    if (isFirstAttempt) {
      if (highlightTimerRef.current !== null) {
        window.clearTimeout(highlightTimerRef.current);
      }
      setHighlightedExchangeId(selectedExchangeId);
      highlightTimerRef.current = window.setTimeout(() => {
        setHighlightedExchangeId(null);
        highlightTimerRef.current = null;
      }, 1400);
    }
  }, [heightMode, heightVersion, itemMetrics, selectedExchangeId, totalHeight]);

  const renderedRequests = useMemo(() => {
    if (endIndex < startIndex) {
      return [];
    }

    return filteredExchanges.slice(startIndex, endIndex + 1).map((exchange, visibleIndex) => {
      const itemIndex = startIndex + visibleIndex;
      const metric = itemMetrics[itemIndex];
      const systemHashColor = exchangeColors[exchange.id];
      const isSelected = selectedExchangeId === exchange.id;
      const isHighlighted = highlightedExchangeId === exchange.id;
      const seqId = exchange.sequenceId || exchange.id;
      const requestNote = selectedSessionId ? annotations[selectedSessionId]?.requests?.[seqId] || '' : '';
      const hasRequestNote = requestNote.length > 0;
      const isEditingRequest = editingRequestNote === seqId;

      return (
        <VirtualizedRequestRow
          key={exchange.id}
          top={metric?.top ?? itemIndex * estimatedRowHeight}
          onHeightChange={handleItemHeightChange}
          exchangeId={exchange.id}
        >
          <RequestItem
            exchange={exchange}
            isSelected={isSelected}
            isHighlighted={isHighlighted}
            isCollapsed={isCollapsed}
            systemHashColor={systemHashColor}
            requestNote={requestNote}
            hasRequestNote={hasRequestNote}
            isEditingRequest={isEditingRequest}
            onSelectExchange={onSelectExchange}
            onSetIsCollapsed={setIsCollapsed}
            onSetEditingRequestNote={setEditingRequestNote}
            onSetSystemPromptFilter={setSystemPromptFilter}
            onUpdateRequestNote={onUpdateRequestNote}
            selectedSessionId={selectedSessionId}
          />
        </VirtualizedRequestRow>
      );
    });
  }, [
    annotations,
    editingRequestNote,
    endIndex,
    estimatedRowHeight,
    exchangeColors,
    filteredExchanges,
    handleItemHeightChange,
    highlightedExchangeId,
    isCollapsed,
    itemMetrics,
    onSelectExchange,
    onUpdateRequestNote,
    selectedExchangeId,
    selectedSessionId,
    setIsCollapsed,
    setSystemPromptFilter,
    startIndex,
  ]);

  return (
    <div
      style={{ width: isCollapsed ? '48px' : width }}
      className="flex-shrink-0 border-r border-gray-200 dark:border-slate-800 bg-gray-50/50 dark:bg-[#0f172a] flex flex-col relative transition-all duration-300 ease-in-out"
    >
      {/* Requests Header */}
      <div
        className={`p-4 border-b border-gray-200 dark:border-slate-800 h-[57px] flex items-center bg-white dark:bg-[#0f172a] ${
          isCollapsed ? 'justify-center' : 'justify-between gap-2'
        }`}
      >
        {!isCollapsed && (
          <div className="flex flex-col min-w-0 overflow-hidden">
            <h2 className="font-bold text-xs tracking-wide text-slate-500 dark:text-slate-400 uppercase">
              Requests
            </h2>
            <div className="text-xs text-slate-600 dark:text-slate-300 truncate font-medium">
              {currentSessionName || 'Select a session'}
            </div>
          </div>
        )}
        <div className="flex items-center gap-2 flex-shrink-0">
          {!isCollapsed && (
            <span className="whitespace-nowrap text-[10px] bg-white dark:bg-slate-800 text-slate-500 dark:text-slate-400 px-2 py-0.5 rounded-full border border-gray-200 dark:border-slate-700 shadow-sm">
              {requestCount}
            </span>
          )}
          {!isCollapsed && (
            <span className="whitespace-nowrap text-[10px] bg-white dark:bg-slate-800 text-slate-500 dark:text-slate-400 px-2 py-0.5 rounded-full border border-gray-200 dark:border-slate-700 shadow-sm inline-flex items-center gap-1">
              <Clock size={10} />
              {formatDuration(totalLatencyMs)}
            </span>
          )}
          {!isCollapsed && failedCount > 0 && (
            <span className="whitespace-nowrap text-[10px] bg-red-50 dark:bg-red-950/30 text-red-600 dark:text-red-400 px-2 py-0.5 rounded-full border border-red-200 dark:border-red-900/40 shadow-sm">
              {failedCount} failed
            </span>
          )}
          <button
            onClick={handleToggleCollapse}
            className="hidden md:inline-flex p-1.5 hover:bg-gray-100 dark:hover:bg-slate-800 rounded text-slate-500 dark:text-slate-400 transition-colors"
            type="button"
          >
            {isCollapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
          </button>
        </div>
      </div>

      {/* Filter Banner */}
      {!isCollapsed && systemPromptFilter && (
        <div className="bg-blue-100 dark:bg-blue-900/30 px-4 py-2 flex items-center justify-between text-xs text-blue-800 dark:text-blue-200 border-b border-blue-200 dark:border-blue-800">
          <span className="font-medium flex items-center gap-2">
            <Filter size={12} />
            Filtered by System Prompt
          </span>
          <button onClick={handleClearFilter} className="hover:text-blue-600" type="button">
            <X size={14} />
          </button>
        </div>
      )}

      <div
        ref={scrollContainerRef}
        onScroll={handleScroll}
        onWheel={cancelPendingScroll}
        onTouchMove={cancelPendingScroll}
        onPointerDown={cancelPendingScroll}
        className="overflow-y-auto flex-1 custom-scrollbar bg-white dark:bg-[#0f172a]"
      >
        {isLoadingSession && filteredExchanges.length === 0 ? (
          <div className="flex items-center justify-center h-full px-6 text-sm text-slate-500 dark:text-slate-400">
            Loading requests...
          </div>
        ) : filteredExchanges.length === 0 ? (
          <div className="flex items-center justify-center h-full px-6 text-sm text-slate-500 dark:text-slate-400">
            No requests in this session.
          </div>
        ) : (
          <div style={{ height: totalHeight, position: 'relative' }}>
            {renderedRequests}
          </div>
        )}
      </div>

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

export const MemoizedRequestsPane = memo(RequestsPane);

const VirtualizedRequestRow: React.FC<{
  top: number;
  exchangeId: string;
  onHeightChange: (exchangeId: string, height: number) => void;
  children: React.ReactNode;
}> = ({ top, exchangeId, onHeightChange, children }) => {
  const rowRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const node = rowRef.current;
    if (!node) return;

    const reportHeight = () => {
      onHeightChange(exchangeId, node.getBoundingClientRect().height);
    };

    reportHeight();
    const resizeObserver = new ResizeObserver(reportHeight);
    resizeObserver.observe(node);

    return () => resizeObserver.disconnect();
  }, [exchangeId, onHeightChange]);

  return (
    <div ref={rowRef} style={{ position: 'absolute', top, left: 0, right: 0 }}>
      {children}
    </div>
  );
};

// Memoized individual request item component for performance
const RequestItem = React.memo<{
  exchange: NormalizedExchange;
  isSelected: boolean;
  isHighlighted: boolean;
  isCollapsed: boolean;
  systemHashColor: string;
  requestNote: string;
  hasRequestNote: boolean;
  isEditingRequest: boolean;
  onSelectExchange: (exchangeId: string) => void;
  onSetIsCollapsed: (collapsed: boolean) => void;
  onSetEditingRequestNote: (seqId: string | null) => void;
  onSetSystemPromptFilter: (color: string) => void;
  onUpdateRequestNote: (sessionId: string, sequenceId: string, note: string) => void;
  selectedSessionId: string | null;
}>(({
  exchange,
  isSelected,
  isHighlighted,
  isCollapsed,
  systemHashColor,
  requestNote,
  hasRequestNote,
  isEditingRequest,
  onSelectExchange,
  onSetIsCollapsed,
  onSetEditingRequestNote,
  onSetSystemPromptFilter,
  onUpdateRequestNote,
  selectedSessionId,
}) => {
  const seqId = exchange.sequenceId || exchange.id;

  const handleSelectExchange = useCallback(() => {
    onSelectExchange(exchange.id);
  }, [exchange.id, onSelectExchange]);

  const handleCollapsedSelect = useCallback(() => {
    onSelectExchange(exchange.id);
    onSetIsCollapsed(false);
  }, [exchange.id, onSelectExchange, onSetIsCollapsed]);

  const handleToggleEdit = useCallback((e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    onSetEditingRequestNote(isEditingRequest ? null : seqId);
  }, [isEditingRequest, seqId, onSetEditingRequestNote]);

  const handleFilterBySystemPrompt = useCallback((e: React.MouseEvent<HTMLButtonElement>) => {
    e.stopPropagation();
    onSetSystemPromptFilter(systemHashColor);
  }, [systemHashColor, onSetSystemPromptFilter]);

  const handleUpdateNote = useCallback((e: React.ChangeEvent<HTMLTextAreaElement>) => {
    if (selectedSessionId) {
      onUpdateRequestNote(selectedSessionId, seqId, e.target.value);
    }
  }, [selectedSessionId, seqId, onUpdateRequestNote]);

  const handleKeyDown = useCallback((e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') {
      onSetEditingRequestNote(null);
    } else if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      onSetEditingRequestNote(null);
    }
  }, [onSetEditingRequestNote]);

  const handleSaveNote = useCallback(() => {
    onSetEditingRequestNote(null);
  }, [onSetEditingRequestNote]);

  const handleEditNote = useCallback(() => {
    onSetEditingRequestNote(seqId);
  }, [seqId, onSetEditingRequestNote]);

  if (isCollapsed) {
    return (
      <div
        onClick={handleCollapsedSelect}
        className={`h-12 flex items-center justify-center cursor-pointer border-b border-gray-100 dark:border-slate-800/50 relative ${
          isSelected ? 'bg-blue-50 dark:bg-slate-800' : ''
        }`}
      >
        <div className="w-2 h-2 rounded-full" style={{ backgroundColor: systemHashColor }} />
        {hasRequestNote && (
          <div className="absolute top-1 right-1 w-1.5 h-1.5 bg-amber-500 rounded-full"></div>
        )}
      </div>
    );
  }

  return (
    <div>
      <div
        onClick={handleSelectExchange}
        className={`px-4 py-3 border-b border-gray-100 dark:border-slate-800/50 cursor-pointer transition-all group relative ${
          isSelected ? 'bg-blue-50 dark:bg-slate-800/80 shadow-md z-10' : 'hover:bg-gray-50 dark:hover:bg-slate-800/30'
        } ${isHighlighted ? 'ring-2 ring-inset ring-blue-400/70 dark:ring-blue-500/70' : ''}`}
      >
        {/* Colored indicator for System Prompt grouping */}
        <div
          className="absolute left-0 top-0 bottom-0 w-1 transition-all"
          style={{ backgroundColor: systemHashColor, opacity: isSelected ? 1 : 0.6 }}
        ></div>

        {/* Action Buttons (appear on hover) */}
        <div className="absolute right-2 top-2 flex gap-1 opacity-0 group-hover:opacity-100 transition-opacity z-20">
          <button
            onClick={handleToggleEdit}
            className="p-1.5 bg-white dark:bg-slate-700 rounded shadow-sm hover:scale-110"
            title="Edit note"
            type="button"
          >
            <Pencil size={12} className="text-slate-500 dark:text-slate-300" />
          </button>
          <button
            onClick={handleFilterBySystemPrompt}
            className="p-1.5 bg-white dark:bg-slate-700 rounded shadow-sm hover:scale-110"
            title="Filter by this System Prompt"
            type="button"
          >
            <Filter size={12} className="text-slate-500 dark:text-slate-300" />
          </button>
        </div>

        <div className="flex items-center justify-between mb-1.5 pl-2">
          <div className="flex items-center gap-2">
            {exchange.sequenceId && (
              <span
                className="text-xs font-mono font-bold px-1.5 py-0.5 rounded border shadow-sm"
                style={{
                  borderColor: isSelected ? 'transparent' : `${systemHashColor}40`,
                  backgroundColor: isSelected ? systemHashColor : `${systemHashColor}15`,
                  color: isSelected ? '#ffffff' : systemHashColor,
                }}
              >
                {exchange.sequenceId}
              </span>
            )}
            <span
              className={`text-[10px] font-bold px-1.5 py-0.5 rounded shadow-sm border ${
                exchange.rawRequest.method === 'POST'
                  ? 'bg-green-100 dark:bg-green-900/20 text-green-700 dark:text-green-400 border-green-200 dark:border-green-900/30'
                  : 'bg-blue-100 dark:bg-blue-900/20 text-blue-700 dark:text-blue-400 border-blue-200 dark:border-blue-900/30'
              }`}
            >
              {exchange.rawRequest.method}
            </span>
            {hasRequestNote && !isEditingRequest && <MessageCircle size={10} className="text-amber-500 flex-shrink-0" />}
          </div>
          <span
            className={`text-[10px] font-mono flex items-center gap-1 px-1 rounded ${
              isSelected
                ? 'text-slate-600 dark:text-slate-300'
                : 'text-slate-400 dark:text-slate-500 bg-gray-100 dark:bg-slate-900/50'
            }`}
          >
            <Clock size={10} />
            {formatTimestamp(exchange.timestamp)}
          </span>
        </div>
        <div
          className={`text-xs font-mono truncate mb-2 pl-2 transition-opacity ${
            isSelected
              ? 'text-slate-800 dark:text-white font-medium'
              : 'text-slate-600 dark:text-slate-400 opacity-80 group-hover:opacity-100'
          }`}
          title={exchange.rawRequest.url}
        >
          {exchange.rawRequest.url.split('/').pop()}
        </div>
        <div className="flex items-center justify-between gap-2 text-[10px] text-slate-500 pl-2">
          <div className="flex items-center gap-1.5 min-w-0 flex-1">
            <Cpu
              size={10}
              className={`flex-shrink-0 ${
                exchange.model.includes('sonnet')
                  ? 'text-purple-500 dark:text-purple-400'
                  : 'text-slate-400 dark:text-slate-600'
              }`}
            />
            <span className={`truncate ${isSelected ? 'dark:text-slate-300' : ''}`}>
              {exchange.model}
            </span>
          </div>
          <div className="flex items-center gap-1.5 flex-shrink-0">
            {exchange.usage && (
              <TokenUsageInline
                usage={exchange.usage}
                provider={exchange.provider}
                isSelected={isSelected}
              />
            )}
            {exchange.latencyMs > 0 && (
              <span className={`${isSelected ? 'dark:text-slate-300' : 'text-slate-500 dark:text-slate-600'}`}>
                {(exchange.latencyMs / 1000).toFixed(2)}s
              </span>
            )}
            {exchange.rawResponse ? (
              <span
                className={`font-bold px-1 rounded ${
                  exchange.statusCode === 200
                    ? 'text-green-600 dark:text-green-500 bg-green-100 dark:bg-green-900/10'
                    : 'text-red-600 dark:text-red-500 bg-red-100 dark:bg-red-900/10'
                }`}
              >
                {exchange.statusCode}
              </span>
            ) : (
              <span className="text-yellow-600 dark:text-yellow-500 font-bold px-1 rounded bg-yellow-100 dark:bg-yellow-900/10">
                N/A
              </span>
            )}
          </div>
        </div>

        {/* Response Tool Calls - compact summary with hover details */}
        {exchange.responseToolCalls.length > 0 && (
          <ToolCallsInline toolCalls={exchange.responseToolCalls} isSelected={isSelected} />
        )}

        {/* Note Section - inside the card */}
        {!isEditingRequest && hasRequestNote && (
          <Tooltip text={requestNote}>
            <div
              className="mt-2 px-2 py-1 text-[10px] text-amber-700 dark:text-amber-300 bg-amber-50 dark:bg-amber-950/20 rounded border-l-2 border-amber-400 dark:border-amber-600 cursor-pointer hover:bg-amber-100 dark:hover:bg-amber-950/30 transition-colors truncate"
              onClick={(e) => { e.stopPropagation(); handleEditNote(); }}
              title="Click to edit"
            >
              {requestNote}
            </div>
          </Tooltip>
        )}

        {/* Note Editor - inside the card */}
        {isEditingRequest && (
          <div className="mt-2 relative">
            <textarea
              autoFocus
              value={requestNote}
              onChange={handleUpdateNote}
              onKeyDown={handleKeyDown}
              onBlur={handleSaveNote}
              placeholder="Add a note..."
              maxLength={5000}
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
  );
});

// Inline token usage display with hover tooltip showing breakdown
const TokenUsageInline: React.FC<{
  usage: {
    input_tokens: number;
    output_tokens: number;
    total_tokens: number;
    cache_read_tokens?: number | null;
    cache_write_tokens?: number | null;
  };
  provider?: string;
  isSelected: boolean;
}> = ({ usage, provider, isSelected }) => {
  const [showTooltip, setShowTooltip] = useState(false);
  const [tooltipPos, setTooltipPos] = useState({ x: 0, y: 0 });
  const ref = useRef<HTMLSpanElement>(null);
  const cache = computeCacheBreakdown(usage, provider);

  const handleMouseEnter = (e: React.MouseEvent) => {
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    setTooltipPos({ x: rect.left, y: rect.bottom + 4 });
    setShowTooltip(true);
  };

  const handleMouseLeave = () => {
    setShowTooltip(false);
  };

  return (
    <span
      ref={ref}
      className={`relative flex items-center gap-0.5 cursor-default font-mono px-1 rounded ${
        isSelected
          ? 'text-cyan-600 dark:text-cyan-400 bg-cyan-50 dark:bg-cyan-900/20'
          : 'text-cyan-600 dark:text-cyan-500 bg-cyan-50 dark:bg-cyan-900/10'
      }`}
      onMouseEnter={handleMouseEnter}
      onMouseLeave={handleMouseLeave}
    >
      <Coins size={9} />
      <span>{usage.total_tokens.toLocaleString()}</span>
      {showTooltip &&
        createPortal(
          <div
            className="fixed z-50 pointer-events-none p-2.5 text-xs bg-slate-900 dark:bg-slate-700 text-white rounded-lg shadow-xl whitespace-nowrap font-mono"
            style={{ left: tooltipPos.x, top: tooltipPos.y }}
          >
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between gap-4">
                <span className="text-blue-300">Prompt Tokens:</span>
                <span className="font-bold">{usage.input_tokens.toLocaleString()}</span>
              </div>
              <div className="flex items-center justify-between gap-4">
                <span className="text-purple-300">Completion Tokens:</span>
                <span className="font-bold">{usage.output_tokens.toLocaleString()}</span>
              </div>
              {cache.hasCacheData && (
                <>
                  <div className="flex items-center justify-between gap-4">
                    <span className="text-emerald-300">Cache Read:</span>
                    <span className="font-bold">{cache.cacheReadTokens.toLocaleString()}</span>
                  </div>
                  {cache.cacheWriteTokens > 0 && (
                    <div className="flex items-center justify-between gap-4">
                      <span className="text-amber-300">Cache Write:</span>
                      <span className="font-bold">{cache.cacheWriteTokens.toLocaleString()}</span>
                    </div>
                  )}
                  <div className="flex items-center justify-between gap-4">
                    <span className="text-cyan-300">Cache Hit Rate:</span>
                    <span className="font-bold">{cache.cacheHitRate.toFixed(1)}%</span>
                  </div>
                </>
              )}
              <div className="flex items-center justify-between gap-4 border-t border-slate-600 pt-1.5">
                <span className="text-cyan-300">Total Tokens:</span>
                <span className="font-bold">{usage.total_tokens.toLocaleString()}</span>
              </div>
            </div>
          </div>,
          document.body
        )}
    </span>
  );
};

// Compact inline display of response tool calls with hover popover showing full list & args preview
const ToolCallsInline: React.FC<{
  toolCalls: ResponseToolCall[];
  isSelected: boolean;
}> = ({ toolCalls, isSelected }) => {
  const [showTooltip, setShowTooltip] = useState(false);
  const [tooltipPos, setTooltipPos] = useState<{
    left: number;
    width: number;
    maxListHeight: number;
    top?: number;
    bottom?: number;
  }>({
    left: 0,
    width: 384,
    maxListHeight: 320,
    top: 0,
  });
  const hideTimerRef = useRef<number | null>(null);

  const clearHideTimer = useCallback(() => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  useEffect(() => () => clearHideTimer(), [clearHideTimer]);

  const handleMouseEnter = (e: React.MouseEvent<HTMLDivElement>) => {
    clearHideTimer();
    const rect = e.currentTarget.getBoundingClientRect();
    const margin = 8;
    const gap = 6;
    const chromeHeight = 58; // header + padding
    const width = Math.min(384, Math.max(200, window.innerWidth - margin * 2));
    const left = Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin));
    const spaceBelow = window.innerHeight - rect.bottom - margin - gap;
    const spaceAbove = rect.top - margin - gap;
    const openAbove = spaceBelow < 360 && spaceAbove > spaceBelow;
    const availableSpace = openAbove ? spaceAbove : spaceBelow;
    const maxListHeight = Math.max(80, Math.min(320, availableSpace - chromeHeight));

    setTooltipPos(
      openAbove
        ? { left, width, maxListHeight, bottom: window.innerHeight - rect.top + gap }
        : { left, width, maxListHeight, top: rect.bottom + gap }
    );
    setShowTooltip(true);
  };

  const handleMouseLeave = () => {
    clearHideTimer();
    hideTimerRef.current = window.setTimeout(() => {
      setShowTooltip(false);
    }, 120);
  };

  const firstCall = toolCalls[0];
  const extraCount = toolCalls.length - 1;
  const argsClampClass = toolCalls.length > 1 ? 'line-clamp-2' : 'line-clamp-3';

  return (
    <div className="mt-1.5 pl-2 flex min-w-0">
      <div
        className="inline-flex items-center gap-1.5 min-w-0 max-w-full"
        onMouseEnter={handleMouseEnter}
        onMouseLeave={handleMouseLeave}
      >
        <span
          className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded text-[10px] font-mono min-w-0 max-w-full border ${
            isSelected
              ? 'bg-indigo-100/80 dark:bg-indigo-900/40 text-indigo-700 dark:text-indigo-300 border-indigo-200 dark:border-indigo-700/60'
              : 'bg-indigo-50 dark:bg-indigo-950/30 text-indigo-700 dark:text-indigo-300 border-indigo-200/70 dark:border-indigo-900/50'
          }`}
        >
          <Wrench size={9} className="flex-shrink-0" />
          <span className="truncate">{firstCall.name}</span>
        </span>
        {extraCount > 0 && (
          <span className="flex-shrink-0 whitespace-nowrap text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-slate-700">
            +{extraCount}
          </span>
        )}
      </div>
      {showTooltip &&
        createPortal(
          <div
            onMouseEnter={clearHideTimer}
            onMouseLeave={handleMouseLeave}
            onClick={(e) => e.stopPropagation()}
            className="fixed z-50 p-2.5 text-xs bg-slate-900 dark:bg-slate-800 text-slate-100 rounded-lg shadow-xl border border-slate-700/80"
            style={{
              left: tooltipPos.left,
              width: tooltipPos.width,
              top: tooltipPos.top,
              bottom: tooltipPos.bottom,
            }}
          >
            <div className="flex items-center justify-between mb-2 pb-1.5 border-b border-slate-700">
              <span className="font-semibold text-indigo-300 inline-flex items-center gap-1.5">
                <Wrench size={11} />
                Tool calls ({toolCalls.length})
              </span>
            </div>
            <div
              className="flex flex-col gap-2 overflow-y-auto pr-1 custom-scrollbar"
              style={{ maxHeight: tooltipPos.maxListHeight }}
            >
              {toolCalls.map((tc, idx) => (
                <div
                  key={`${tc.id || tc.name}-${idx}`}
                  className="flex flex-col gap-1 shrink-0 pt-2 first:pt-0 border-t first:border-t-0 border-slate-700/60"
                >
                  <div className="flex items-center justify-between gap-2 min-w-0">
                    <span className="font-mono font-semibold text-amber-300 truncate min-w-0">
                      {toolCalls.length > 1 ? `${idx + 1}. ` : ''}
                      {tc.name}
                    </span>
                    {tc.id && (
                      <span className="font-mono text-[10px] text-slate-400 truncate max-w-[40%] flex-shrink-0">
                        {tc.id}
                      </span>
                    )}
                  </div>
                  {tc.args_preview && (
                    <div className="bg-slate-950/60 px-2 py-1 rounded">
                      <div
                        className={`font-mono text-[10px] leading-[1.45] text-slate-300 whitespace-pre-wrap break-all overflow-hidden ${argsClampClass}`}
                      >
                        {tc.args_preview}
                      </div>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </div>,
          document.body
        )}
    </div>
  );
};
