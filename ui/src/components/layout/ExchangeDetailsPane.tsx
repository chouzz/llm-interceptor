import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  ArrowDown,
  ArrowUp,
  Box,
  ChevronDown,
  Database,
  FileJson,
  LineChart as LineChartIcon,
  MessageSquare,
  Terminal,
  Wrench,
  WrapText,
  Zap,
} from 'lucide-react';
import {
  Bar,
  BarChart,
  Brush,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import type { NormalizedExchange } from '../../types';
import { computeCacheBreakdown } from '../../utils/cache';
import { computeToolCallStats } from '../../utils/toolCalls';
import { extractTextContent, safeJSONStringify } from '../../utils/ui';
import { ChatBubble } from '../chat/ChatBubble';
import { CopyButton } from '../common/CopyButton';
import { JSONViewer } from '../common/JSONViewer';
import { TokenBadge } from '../common/TokenBadge';
import { ToolsList } from '../tools/ToolsList';

const TABS = [
  { id: 'chat', icon: MessageSquare, label: 'Chat' },
  { id: 'system', icon: Terminal, label: 'System' },
  { id: 'tools', icon: Box, label: 'Tools' },
  { id: 'stats', icon: LineChartIcon, label: 'Statistical' },
  { id: 'raw', icon: FileJson, label: 'JSON' },
] as const;

type TabId = (typeof TABS)[number]['id'];
const DEFAULT_BRUSH_VISIBLE_POINTS = 50;
const MAX_BAR_SIZE = 28;
const COMPACT_BAR_THRESHOLD = 40;
const LOW_REQUEST_PADDING_THRESHOLD = 10;
const getBarCategoryGap = (count: number) =>
  count > COMPACT_BAR_THRESHOLD ? 1 : '20%';
const getLowCountXAxisPadding = (count: number) =>
  count <= LOW_REQUEST_PADDING_THRESHOLD ? { left: 16, right: 16 } : undefined;

const formatSecondsFromMs = (ms: number, maximumFractionDigits = 3) =>
  (ms / 1000).toLocaleString(undefined, { maximumFractionDigits });
const formatInteger = (value: number) => value.toLocaleString();
const formatPercent = (value: number, maximumFractionDigits = 1) =>
  `${value.toLocaleString(undefined, { maximumFractionDigits })}%`;
const formatRequestHeading = (requestIndex: number, sequenceId?: string) => {
  if (sequenceId && sequenceId.trim().length > 0) {
    const numericSeq = Number(sequenceId);
    if (!Number.isNaN(numericSeq) && numericSeq === requestIndex) {
      return `Request #${sequenceId}`;
    }
    return `Request #${sequenceId} (pos ${requestIndex})`;
  }
  return `Request #${requestIndex}`;
};

const DetailsLoadingState: React.FC<{ label: string }> = ({ label }) => (
  <div className="max-w-4xl mx-auto py-16">
    <div className="rounded-xl border border-dashed border-gray-200 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/20 px-6 py-10 text-center">
      <div className="text-sm font-medium text-slate-600 dark:text-slate-300">{label}</div>
      <div className="mt-2 text-xs text-slate-500 dark:text-slate-500">
        Request details are loading lazily so the request list can appear immediately.
      </div>
    </div>
  </div>
);

export const ExchangeDetailsPane: React.FC<{
  currentExchange: NormalizedExchange | null;
  sessionExchanges: NormalizedExchange[];
  isLoadingSession: boolean;
  isLoadingExchangeDetails: boolean;
  onSelectExchange?: (exchangeId: string) => void;
}> = ({
  currentExchange,
  sessionExchanges,
  isLoadingSession,
  isLoadingExchangeDetails,
  onSelectExchange,
}) => {
  const [activeTab, setActiveTab] = useState<TabId>('chat');
  const [chatScrollEdges, setChatScrollEdges] = useState({ atTop: true, atBottom: true });
  const [isJsonWrapped, setIsJsonWrapped] = useState(false);

  const chatScrollRef = useRef<HTMLDivElement>(null);
  const [latencyBrushRange, setLatencyBrushRange] = useState<{
    startIndex: number;
    endIndex: number;
  } | null>(null);
  const [tokenBrushRange, setTokenBrushRange] = useState<{
    startIndex: number;
    endIndex: number;
  } | null>(null);
  const [cacheBrushRange, setCacheBrushRange] = useState<{
    startIndex: number;
    endIndex: number;
  } | null>(null);
  const [toolBrushRange, setToolBrushRange] = useState<{
    startIndex: number;
    endIndex: number;
  } | null>(null);
  const [selectedToolFilter, setSelectedToolFilter] = useState<string | null>(null);

  // Sticky tool header state
  const [stickyToolInfo, setStickyToolInfo] = useState<{
    name: string | null;
    toggleFn: (() => void) | null;
    scrollFn: (() => void) | null;
  }>({ name: null, toggleFn: null, scrollFn: null });

  const handleStickyToolChange = useCallback(
    (toolName: string | null, toggleFn: (() => void) | null, scrollFn: (() => void) | null) => {
      setStickyToolInfo({ name: toolName, toggleFn, scrollFn });
    },
    []
  );

  const handleTabChange = (tabId: TabId) => {
    setActiveTab(tabId);
    if (tabId !== 'tools') {
      setStickyToolInfo({ name: null, toggleFn: null, scrollFn: null });
    }
    if (tabId !== 'chat') {
      setChatScrollEdges({ atTop: true, atBottom: true });
    }
  };

  const requestBodyText = useMemo(
    () => (currentExchange ? safeJSONStringify(currentExchange.rawRequest) : ''),
    [currentExchange]
  );

  const responseBodyText = useMemo(
    () => (currentExchange?.rawResponse ? safeJSONStringify(currentExchange.rawResponse) : ''),
    [currentExchange]
  );

  const systemPromptText = useMemo(
    () => (currentExchange?.systemPrompt != null ? extractTextContent(currentExchange.systemPrompt).trim() : ''),
    [currentExchange]
  );

  const hasSystemPrompt = systemPromptText.length > 0;

  const shouldComputeStats = activeTab === 'stats' && sessionExchanges.length > 0;
  const isExchangeReady = !!currentExchange?.hasFullDetails && !isLoadingExchangeDetails;

  const statsSummary = useMemo(() => {
    if (!shouldComputeStats) {
      return { totalLatencyMs: 0, averageLatencyMs: 0, requestCount: 0 };
    }

    const totalLatencyMs = sessionExchanges.reduce((sum, exchange) => sum + exchange.latencyMs, 0);
    const requestCount = sessionExchanges.length;

    return {
      totalLatencyMs,
      averageLatencyMs: totalLatencyMs / requestCount,
      requestCount,
    };
  }, [sessionExchanges, shouldComputeStats]);

  const handleOpenExchangeFromChart = useCallback(
    (exchangeId: string | undefined) => {
      if (!exchangeId || !onSelectExchange) return;
      onSelectExchange(exchangeId);
      setActiveTab('chat');
      setStickyToolInfo({ name: null, toggleFn: null, scrollFn: null });
    },
    [onSelectExchange]
  );

  const selectedRequestIndex = useMemo(() => {
    if (!shouldComputeStats || !currentExchange) return null;
    const idx = sessionExchanges.findIndex((ex) => ex.id === currentExchange.id);
    return idx >= 0 ? idx + 1 : null;
  }, [currentExchange, sessionExchanges, shouldComputeStats]);

  const latencyChartData = useMemo(
    () =>
      shouldComputeStats
        ? sessionExchanges.map((exchange, index) => ({
            id: exchange.id,
            sequenceId: exchange.sequenceId,
            requestIndex: index + 1,
            latencySec: exchange.latencyMs / 1000,
          }))
        : [],
    [sessionExchanges, shouldComputeStats]
  );

  const tokenChartData = useMemo(
    () =>
      shouldComputeStats
        ? sessionExchanges.map((exchange, index) => ({
            id: exchange.id,
            sequenceId: exchange.sequenceId,
            requestIndex: index + 1,
            totalTokens: exchange.usage?.total_tokens ?? 0,
            inputTokens: exchange.usage?.input_tokens ?? 0,
            outputTokens: exchange.usage?.output_tokens ?? 0,
          }))
        : [],
    [sessionExchanges, shouldComputeStats]
  );

  const tokenSummary = useMemo(() => {
    if (!shouldComputeStats) {
      return {
        totalTokens: 0,
        averageTokens: 0,
        totalInputTokens: 0,
        totalOutputTokens: 0,
      };
    }

    const totals = sessionExchanges.reduce(
      (acc, exchange) => {
        acc.totalTokens += exchange.usage?.total_tokens ?? 0;
        acc.totalInputTokens += exchange.usage?.input_tokens ?? 0;
        acc.totalOutputTokens += exchange.usage?.output_tokens ?? 0;
        return acc;
      },
      { totalTokens: 0, totalInputTokens: 0, totalOutputTokens: 0 }
    );

    return {
      ...totals,
      averageTokens: totals.totalTokens / sessionExchanges.length,
    };
  }, [sessionExchanges, shouldComputeStats]);

  const cacheChartData = useMemo(
    () =>
      shouldComputeStats
        ? sessionExchanges.map((exchange, index) => {
            const breakdown = computeCacheBreakdown(exchange.usage, exchange.provider);
            return {
              id: exchange.id,
              sequenceId: exchange.sequenceId,
              requestIndex: index + 1,
              hasCacheData: breakdown.hasCacheData,
              cacheReadTokens: breakdown.cacheReadTokens,
              cacheWriteTokens: breakdown.cacheWriteTokens,
              uncachedInputTokens: breakdown.uncachedInputTokens,
              totalPromptTokens: breakdown.totalPromptTokens,
              cacheHitRate: breakdown.cacheHitRate,
            };
          })
        : [],
    [sessionExchanges, shouldComputeStats]
  );

  const hasAnyCacheData = useMemo(
    () => cacheChartData.some((row) => row.hasCacheData),
    [cacheChartData]
  );

  const cacheSummary = useMemo(() => {
    if (!shouldComputeStats || cacheChartData.length === 0) {
      return {
        totalCacheRead: 0,
        totalCacheWrite: 0,
        totalUncachedInput: 0,
        totalPrompt: 0,
        cacheHitRate: 0,
      };
    }

    const totals = cacheChartData.reduce(
      (acc, row) => {
        acc.totalCacheRead += row.cacheReadTokens;
        acc.totalCacheWrite += row.cacheWriteTokens;
        acc.totalUncachedInput += row.uncachedInputTokens;
        acc.totalPrompt += row.totalPromptTokens;
        return acc;
      },
      { totalCacheRead: 0, totalCacheWrite: 0, totalUncachedInput: 0, totalPrompt: 0 }
    );

    return {
      ...totals,
      cacheHitRate:
        totals.totalPrompt > 0 ? (totals.totalCacheRead / totals.totalPrompt) * 100 : 0,
    };
  }, [cacheChartData, shouldComputeStats]);

  const toolStats = useMemo(() => {
    if (!shouldComputeStats) {
      return computeToolCallStats([]);
    }
    return computeToolCallStats(sessionExchanges);
  }, [sessionExchanges, shouldComputeStats]);

  const activeToolFilter = useMemo(() => {
    if (!selectedToolFilter) {
      return null;
    }
    return toolStats.counts.some((row) => row.toolName === selectedToolFilter)
      ? selectedToolFilter
      : null;
  }, [selectedToolFilter, toolStats.counts]);

  const activeToolFilterColor = useMemo(() => {
    if (!activeToolFilter) {
      return null;
    }
    return (
      toolStats.counts.find((row) => row.toolName === activeToolFilter)?.color ??
      '#f97316'
    );
  }, [activeToolFilter, toolStats.counts]);

  const handleToggleToolFilter = useCallback((toolName: string) => {
    setSelectedToolFilter((prev) => (prev === toolName ? null : toolName));
  }, []);

  const toolColorMap = useMemo(
    () => new Map(toolStats.counts.map((item) => [item.toolName, item.color])),
    [toolStats.counts]
  );

  const visibleToolDomain = useMemo(() => {
    const total = toolStats.chartData.length;
    if (total === 0) {
      return [1, 1] as [number, number];
    }
    const startIdx = toolBrushRange ? Math.max(0, toolBrushRange.startIndex) : 0;
    const endIdx = toolBrushRange ? Math.min(total - 1, toolBrushRange.endIndex) : total - 1;
    const startReq = toolStats.chartData[startIdx]?.requestIndex ?? 1;
    const endReq = toolStats.chartData[endIdx]?.requestIndex ?? total;
    return [startReq, endReq] as [number, number];
  }, [toolBrushRange, toolStats.chartData]);

  const visibleToolPoints = useMemo(() => {
    const [startReq, endReq] = visibleToolDomain;
    return toolStats.points.filter((point) => {
      if (point.requestIndex < startReq || point.requestIndex > endReq) {
        return false;
      }
      if (activeToolFilter && point.toolName !== activeToolFilter) {
        return false;
      }
      return true;
    });
  }, [activeToolFilter, toolStats.points, visibleToolDomain]);

  const toolLineChartData = useMemo(() => {
    if (!activeToolFilter) {
      return toolStats.chartData;
    }
    const filteredIndex = toolStats.toolNames.indexOf(activeToolFilter);
    return toolStats.chartData.map((row) => ({
      ...row,
      primaryToolIndex:
        filteredIndex >= 0 && (row.countsByTool[activeToolFilter] ?? 0) > 0
          ? filteredIndex
          : null,
    }));
  }, [activeToolFilter, toolStats.chartData, toolStats.toolNames]);

  const toolYAxisWidth = useMemo(() => {
    const maxLen = toolStats.toolNames.reduce((max, name) => Math.max(max, name.length), 8);
    return Math.min(180, Math.max(100, Math.min(maxLen, 22) * 7 + 16));
  }, [toolStats.toolNames]);

  useEffect(() => {
    if (sessionExchanges.length === 0) {
      setLatencyBrushRange(null);
      setTokenBrushRange(null);
      setCacheBrushRange(null);
      setToolBrushRange(null);
      return;
    }

    const endIndex = sessionExchanges.length - 1;
    const startIndex = Math.max(0, sessionExchanges.length - DEFAULT_BRUSH_VISIBLE_POINTS);
    setLatencyBrushRange({ startIndex, endIndex });
    setTokenBrushRange({ startIndex, endIndex });
    setCacheBrushRange({ startIndex, endIndex });
    setToolBrushRange({ startIndex, endIndex });
  }, [sessionExchanges]);

  const handleRequestChartClick = useCallback(
    (
      rows: Array<{ id: string }>,
      state: { activeTooltipIndex?: number | string | null } | null | undefined
    ) => {
      const rawIndex = state?.activeTooltipIndex;
      const index =
        typeof rawIndex === 'number'
          ? rawIndex
          : typeof rawIndex === 'string' && rawIndex.trim().length > 0
            ? Number(rawIndex)
            : -1;
      if (Number.isInteger(index) && index >= 0 && index < rows.length) {
        handleOpenExchangeFromChart(rows[index].id);
      }
    },
    [handleOpenExchangeFromChart]
  );

  const handleLatencyChartClick = useCallback(
    (state: { activeTooltipIndex?: number | string | null }) => {
      handleRequestChartClick(latencyChartData, state);
    },
    [handleRequestChartClick, latencyChartData]
  );

  const handleTokenChartClick = useCallback(
    (state: { activeTooltipIndex?: number | string | null }) => {
      handleRequestChartClick(tokenChartData, state);
    },
    [handleRequestChartClick, tokenChartData]
  );

  const handleCacheChartClick = useCallback(
    (state: { activeTooltipIndex?: number | string | null }) => {
      handleRequestChartClick(cacheChartData, state);
    },
    [cacheChartData, handleRequestChartClick]
  );

  const handleToolChartClick = useCallback(
    (state: { activeTooltipIndex?: number | string | null; activeLabel?: number | string | null }) => {
      const activeLabel = state?.activeLabel;
      if (typeof activeLabel === 'number' && Number.isInteger(activeLabel)) {
        const match = toolStats.chartData.find((row) => row.requestIndex === activeLabel);
        if (match) {
          handleOpenExchangeFromChart(match.id);
          return;
        }
      }
      handleRequestChartClick(toolStats.chartData, state);
    },
    [handleOpenExchangeFromChart, handleRequestChartClick, toolStats.chartData]
  );

  const handleLatencyBrushChange = useCallback(
    (range: { startIndex?: number; endIndex?: number }) => {
      if (typeof range.startIndex !== 'number' || typeof range.endIndex !== 'number') {
        return;
      }
      setLatencyBrushRange({ startIndex: range.startIndex, endIndex: range.endIndex });
    },
    []
  );

  const handleTokenBrushChange = useCallback(
    (range: { startIndex?: number; endIndex?: number }) => {
      if (typeof range.startIndex !== 'number' || typeof range.endIndex !== 'number') {
        return;
      }
      setTokenBrushRange({ startIndex: range.startIndex, endIndex: range.endIndex });
    },
    []
  );

  const handleCacheBrushChange = useCallback(
    (range: { startIndex?: number; endIndex?: number }) => {
      if (typeof range.startIndex !== 'number' || typeof range.endIndex !== 'number') {
        return;
      }
      setCacheBrushRange({ startIndex: range.startIndex, endIndex: range.endIndex });
    },
    []
  );

  const handleToolBrushChange = useCallback(
    (range: { startIndex?: number; endIndex?: number }) => {
      if (typeof range.startIndex !== 'number' || typeof range.endIndex !== 'number') {
        return;
      }
      setToolBrushRange({ startIndex: range.startIndex, endIndex: range.endIndex });
    },
    []
  );

  useEffect(() => {
    const el = chatScrollRef.current;
    if (!el || activeTab !== 'chat') return;

    const handleScroll = () => {
      const { scrollTop, scrollHeight, clientHeight } = el;
      setChatScrollEdges({
        atTop: scrollTop <= 8,
        atBottom: scrollTop + clientHeight >= scrollHeight - 8,
      });
    };

    handleScroll();
    el.addEventListener('scroll', handleScroll);
    return () => el.removeEventListener('scroll', handleScroll);
  }, [activeTab, currentExchange]);

  const scrollChatTo = (position: 'top' | 'bottom') => {
    const el = chatScrollRef.current;
    if (!el) return;
    const top = position === 'top' ? 0 : el.scrollHeight;
    el.scrollTo({ top, behavior: 'smooth' });
  };

  return (
    <div className="flex-1 min-w-0 min-h-0 flex flex-col bg-white dark:bg-[#0f172a] relative">
      {currentExchange ? (
        <>
          {/* Header */}
          <header className="min-h-[57px] md:h-[57px] border-b border-gray-200 dark:border-slate-800 flex flex-wrap md:flex-nowrap items-center justify-between gap-2 px-3 py-2 md:px-6 md:py-0 bg-white/80 dark:bg-slate-900/50 backdrop-blur sticky top-0 z-20">
            <div className="flex flex-col justify-center">
              <div className="flex items-center gap-2 md:gap-3 flex-wrap">
                <span className="text-xs font-bold text-slate-500 dark:text-slate-400 bg-gray-100 dark:bg-slate-800 px-2 py-0.5 rounded border border-gray-200 dark:border-slate-700 font-mono">
                  {currentExchange.model}
                </span>
                <TokenBadge usage={currentExchange.usage} provider={currentExchange.provider} />
              </div>
            </div>
            <div className="flex max-w-full overflow-x-auto bg-gray-100 dark:bg-slate-800/80 p-1 rounded-lg border border-gray-200 dark:border-slate-700">
              {TABS.map((tab) => (
                <button
                  key={tab.id}
                  onClick={() => handleTabChange(tab.id)}
                  className={`flex items-center gap-1.5 md:gap-2 px-2.5 md:px-3 py-1.5 rounded-md text-xs font-medium whitespace-nowrap transition-all ${
                    activeTab === tab.id
                      ? 'bg-white dark:bg-slate-600 text-slate-900 dark:text-white shadow-sm ring-1 ring-black/5 dark:ring-white/10'
                      : 'text-slate-500 dark:text-slate-400 hover:text-slate-700 dark:hover:text-slate-200 hover:bg-gray-200/50 dark:hover:bg-slate-700/50'
                  }`}
                  type="button"
                >
                  <tab.icon size={14} />
                  {tab.label}
                </button>
              ))}
            </div>
          </header>

          {/* Content Area */}
          <div
            ref={chatScrollRef}
            className="flex-1 overflow-y-auto px-3 md:px-6 pb-6 scroll-smooth custom-scrollbar bg-white dark:bg-[#0f172a]"
          >
            {/* Chat View */}
            {activeTab === 'chat' && (
              isExchangeReady ? (
              <div className="max-w-4xl mx-auto">
                {/* Reconstruct conversation history (Context) */}
                <div className="mb-8">
                  <div className="text-[10px] font-bold text-slate-400 dark:text-slate-600 mb-6 flex items-center justify-center gap-2 uppercase tracking-[0.2em]">
                    <span className="w-12 h-[1px] bg-gray-200 dark:bg-slate-800"></span>
                    Context History
                    <span className="w-12 h-[1px] bg-gray-200 dark:bg-slate-800"></span>
                  </div>

                  {hasSystemPrompt && currentExchange.systemPrompt != null && (
                    <ChatBubble message={{ role: 'system', content: currentExchange.systemPrompt }} />
                  )}

                  {currentExchange.messages.length === 0 && !hasSystemPrompt && (
                    <div className="text-sm text-slate-500 dark:text-slate-600 italic text-center py-8 bg-gray-50 dark:bg-slate-900/20 rounded-lg border border-dashed border-gray-200 dark:border-slate-800">
                      No prior context messages. This appears to be the start of a conversation.
                    </div>
                  )}

                  {currentExchange.messages.map((msg, i) => {
                    // Hide trailing assistant messages (pre-fills) to avoid duplication with the actual response
                    if (i === currentExchange.messages.length - 1 && msg.role === 'assistant') {
                      return null;
                    }
                    return <ChatBubble key={i} message={msg} />;
                  })}
                </div>

                {/* The Response */}
                <div className="mt-12 pt-8 border-t border-gray-200 dark:border-slate-800">
                  <div className="text-[10px] font-bold text-emerald-600 dark:text-emerald-500/70 mb-8 flex items-center justify-center gap-2 uppercase tracking-[0.2em]">
                    <span className="w-12 h-[1px] bg-emerald-100 dark:bg-emerald-900/30"></span>
                    <Zap size={12} />
                    Model Response
                    <span className="w-12 h-[1px] bg-emerald-100 dark:bg-emerald-900/30"></span>
                  </div>
                  {currentExchange.responseContent ? (
                    <ChatBubble message={{ role: 'assistant', content: currentExchange.responseContent }} />
                  ) : (
                    <div className="text-slate-500 italic p-6 border border-dashed border-gray-200 dark:border-slate-800 rounded-lg text-sm text-center bg-gray-50 dark:bg-slate-900/20">
                      Response data unavailable or failed to parse.
                    </div>
                  )}
                </div>
              </div>
              ) : (
                <DetailsLoadingState label="Loading conversation details..." />
              )
            )}

            {/* System Prompt View */}
            {activeTab === 'system' && (
              isExchangeReady ? (
              <div className="max-w-4xl mx-auto">
                <div className="bg-white dark:bg-[#0d1117] border border-gray-200 dark:border-slate-800 rounded-lg overflow-hidden shadow-xl">
                  <div className="px-4 py-3 bg-gray-100 dark:bg-slate-900 border-b border-gray-200 dark:border-slate-800 flex items-center justify-between">
                    <div className="flex items-center gap-2">
                      <Terminal size={16} className="text-red-500 dark:text-red-400" />
                      <span className="text-sm font-bold text-slate-700 dark:text-slate-300">
                        System Instruction
                      </span>
                    </div>
                    {hasSystemPrompt && (
                      <CopyButton
                        content={systemPromptText}
                        className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700"
                      />
                    )}
                  </div>
                  <div className="p-6 overflow-x-auto bg-gray-50 dark:bg-transparent">
                    {hasSystemPrompt ? (
                      <pre className="text-sm font-mono text-slate-800 dark:text-slate-300 whitespace-pre-wrap leading-relaxed selection:bg-red-200 dark:selection:bg-red-900/30">
                        {systemPromptText}
                      </pre>
                    ) : (
                      <div className="text-gray-500 dark:text-slate-500 italic text-sm text-center py-8">
                        No system prompt found in this request.
                      </div>
                    )}
                  </div>
                </div>
              </div>
              ) : (
                <DetailsLoadingState label="Loading system prompt..." />
              )
            )}

            {/* Tools View */}
            {activeTab === 'tools' && (
              isExchangeReady ? (
              <>
                {/* Sticky bar: always rendered to avoid layout thrash/flicker while scrolling */}
                <div
                  className={`sticky top-0 z-10 -mx-6 bg-white dark:bg-[#0f172a] border-b shadow-sm ${
                    stickyToolInfo.name
                      ? 'border-orange-200 dark:border-orange-800/50'
                      : 'border-gray-200 dark:border-slate-800'
                  }`}
                >
                  <div className="px-6">
                    <div className="max-w-4xl mx-auto">
                      <div className="flex items-center justify-between h-12">
                        {stickyToolInfo.name ? (
                          <>
                            {/* Clickable area to scroll to tool */}
                            <div
                              className="flex items-center gap-3 cursor-pointer hover:opacity-80 transition-opacity flex-1"
                              onClick={() => stickyToolInfo.scrollFn?.()}
                              title="Click to scroll to this tool"
                            >
                              <div className="p-1.5 bg-orange-100 dark:bg-orange-950/50 rounded text-orange-600 dark:text-orange-400">
                                <Box size={14} />
                              </div>
                              <span className="font-mono font-bold text-sm text-orange-700 dark:text-orange-300">
                                {stickyToolInfo.name}
                              </span>
                            </div>
                            {/* Collapse button */}
                            <button
                              className="p-1.5 hover:bg-orange-100 dark:hover:bg-orange-900/30 rounded transition-colors"
                              onClick={() => stickyToolInfo.toggleFn?.()}
                              title="Collapse this tool"
                              type="button"
                            >
                              <ChevronDown size={16} className="text-orange-500 dark:text-orange-400" />
                            </button>
                          </>
                        ) : (
                          <>
                            <h3 className="text-base font-bold text-slate-700 dark:text-slate-200 flex items-center gap-2">
                              <Box size={18} className="text-orange-500 dark:text-orange-400" />
                              Available Tools
                            </h3>
                            <span className="text-xs bg-gray-100 dark:bg-slate-800 px-3 py-1 rounded-full text-slate-500 dark:text-slate-400 border border-gray-200 dark:border-slate-700">
                              {currentExchange.tools?.length || 0} definitions
                            </span>
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                </div>

                <div className="max-w-4xl mx-auto pt-4">
                  {currentExchange.tools && currentExchange.tools.length > 0 ? (
                    <ToolsList
                      tools={currentExchange.tools}
                      scrollContainerRef={chatScrollRef}
                      onStickyToolChange={handleStickyToolChange}
                    />
                  ) : (
                    <div className="p-12 text-center text-slate-500 border border-dashed border-gray-200 dark:border-slate-800 rounded-xl bg-gray-50 dark:bg-slate-900/20">
                      <Box size={32} className="mx-auto mb-3 opacity-20" />
                      No tools defined in this request.
                    </div>
                  )}
                </div>
              </>
              ) : (
                <DetailsLoadingState label="Loading tool definitions..." />
              )
            )}


            {/* Statistical View */}
            {activeTab === 'stats' && (
              <div className="w-full">
                <div className="bg-white dark:bg-[#0d1117] border border-gray-200 dark:border-slate-800 rounded-xl p-5 shadow-sm">
                  <div className="flex items-center justify-between mb-4">
                    <h3 className="text-sm font-bold text-slate-700 dark:text-slate-200 flex items-center gap-2">
                      <LineChartIcon size={16} className="text-indigo-500" />
                      Request Latency Trend
                    </h3>
                    <span className="text-xs text-slate-500 dark:text-slate-400">Y: Latency (s) · X: Request #</span>
                  </div>

                  {latencyChartData.length > 0 ? (
                    <div className="rounded-lg border border-gray-100 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/30 p-3 h-[420px]">
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart
                          data={latencyChartData}
                          onClick={handleLatencyChartClick}
                          style={{ cursor: 'pointer' }}
                          margin={{ top: 14, right: 22, left: 8, bottom: 12 }}
                        >
                          <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.3} />
                          <XAxis
                            dataKey="requestIndex"
                            tick={{ fontSize: 11, fill: '#64748b' }}
                            tickLine={false}
                            axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                            minTickGap={20}
                          />
                          <YAxis
                            tick={{ fontSize: 11, fill: '#64748b' }}
                            tickLine={false}
                            axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                            tickFormatter={(value: number) => value.toLocaleString(undefined, { maximumFractionDigits: 3 })}
                            width={72}
                            label={{
                              value: 'Latency (s)',
                              angle: -90,
                              position: 'insideLeft',
                              offset: -4,
                              fill: '#64748b',
                              fontSize: 12,
                            }}
                          />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (!active || !payload || payload.length === 0) {
                                return null;
                              }
                              const row = payload[0]?.payload as (typeof latencyChartData)[number] | undefined;
                              if (!row) return null;
                              return (
                                <div className="rounded-lg border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2.5 shadow-lg text-xs font-mono">
                                  <div className="font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
                                    {formatRequestHeading(row.requestIndex, row.sequenceId)}
                                  </div>
                                  <div className="flex items-center justify-between gap-4">
                                    <span className="text-indigo-600 dark:text-indigo-400">Latency:</span>
                                    <span className="font-bold text-slate-800 dark:text-slate-100">
                                      {row.latencySec.toLocaleString(undefined, { maximumFractionDigits: 3 })} s
                                    </span>
                                  </div>
                                  <div className="mt-1.5 pt-1 border-t border-gray-100 dark:border-slate-800 text-[10px] font-sans text-slate-400 dark:text-slate-500">
                                    Click to open Chat
                                  </div>
                                </div>
                              );
                            }}
                          />
                          {selectedRequestIndex !== null && (
                            <ReferenceLine
                              x={selectedRequestIndex}
                              stroke="#3b82f6"
                              strokeWidth={1.5}
                              strokeDasharray="4 4"
                            />
                          )}
                          <Line
                            type="monotone"
                            dataKey="latencySec"
                            name="Latency"
                            stroke="#6366f1"
                            strokeWidth={2.5}
                            dot={false}
                            activeDot={{ r: 4, cursor: 'pointer' }}
                            isAnimationActive={false}
                          />
                          {latencyBrushRange && (
                            <Brush
                              dataKey="requestIndex"
                              height={30}
                              travellerWidth={10}
                              stroke="#6366f1"
                              startIndex={latencyBrushRange.startIndex}
                              endIndex={latencyBrushRange.endIndex}
                              onChange={handleLatencyBrushChange}
                            />
                          )}
                        </LineChart>
                      </ResponsiveContainer>
                    </div>
                  ) : (
                    <div className="text-sm text-slate-500 italic text-center py-8">No request data available for statistics.</div>
                  )}

                  <div className="grid grid-cols-3 gap-3 mt-5">
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Total Time</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">{formatSecondsFromMs(statsSummary.totalLatencyMs, 2)} s</p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Average Time</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">{formatSecondsFromMs(statsSummary.averageLatencyMs, 3)} s</p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Request Count</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">{statsSummary.requestCount}</p>
                    </div>
                  </div>

                  <div className="mt-6">
                    <div className="flex items-center justify-between mb-4">
                      <h3 className="text-sm font-bold text-slate-700 dark:text-slate-200 flex items-center gap-2">
                        <LineChartIcon size={16} className="text-violet-500" />
                        Request Token Usage
                      </h3>
                      <span className="text-xs text-slate-500 dark:text-slate-400">
                        Y: Tokens · X: Request #
                      </span>
                    </div>

                    {tokenChartData.length > 0 ? (
                      <div className="rounded-lg border border-gray-100 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/30 p-3 h-[320px]">
                        <ResponsiveContainer width="100%" height="100%">
                          <BarChart
                            data={tokenChartData}
                            onClick={handleTokenChartClick}
                            style={{ cursor: 'pointer' }}
                            margin={{ top: 14, right: 22, left: 8, bottom: 12 }}
                            barCategoryGap={getBarCategoryGap(tokenChartData.length)}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.3} />
                            <XAxis
                              dataKey="requestIndex"
                              tick={{ fontSize: 11, fill: '#64748b' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              minTickGap={20}
                              padding={getLowCountXAxisPadding(tokenChartData.length)}
                            />
                            <YAxis
                              tick={{ fontSize: 11, fill: '#64748b' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              tickFormatter={(value: number) => formatInteger(value)}
                              width={72}
                              label={{
                                value: 'Tokens',
                                angle: -90,
                                position: 'insideLeft',
                                offset: -4,
                                fill: '#64748b',
                                fontSize: 12,
                              }}
                            />
                            <Tooltip
                              content={({ active, payload }) => {
                                if (!active || !payload || payload.length === 0) {
                                  return null;
                                }
                                const row = payload[0]?.payload as (typeof tokenChartData)[number] | undefined;
                                if (!row) return null;
                                return (
                                  <div className="rounded-lg border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2.5 shadow-lg text-xs font-mono">
                                    <div className="font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
                                      {formatRequestHeading(row.requestIndex, row.sequenceId)}
                                    </div>
                                    <div className="flex flex-col gap-1">
                                      <div className="flex items-center justify-between gap-4">
                                        <span className="text-violet-600 dark:text-violet-400">Total Tokens:</span>
                                        <span className="font-bold text-slate-800 dark:text-slate-100">
                                          {formatInteger(row.totalTokens)}
                                        </span>
                                      </div>
                                      <div className="flex items-center justify-between gap-4">
                                        <span className="text-slate-500 dark:text-slate-400">Input / Output:</span>
                                        <span className="text-slate-800 dark:text-slate-100">
                                          {formatInteger(row.inputTokens)} / {formatInteger(row.outputTokens)}
                                        </span>
                                      </div>
                                    </div>
                                    <div className="mt-1.5 pt-1 border-t border-gray-100 dark:border-slate-800 text-[10px] font-sans text-slate-400 dark:text-slate-500">
                                      Click to open Chat
                                    </div>
                                  </div>
                                );
                              }}
                            />
                            {selectedRequestIndex !== null && (
                              <ReferenceLine
                                x={selectedRequestIndex}
                                stroke="#3b82f6"
                                strokeWidth={1.5}
                                strokeDasharray="4 4"
                              />
                            )}
                            <Bar
                              dataKey="totalTokens"
                              name="Total Tokens"
                              fill="#8b5cf6"
                              maxBarSize={MAX_BAR_SIZE}
                              radius={[3, 3, 0, 0]}
                              cursor="pointer"
                              isAnimationActive={false}
                            />
                            {tokenBrushRange && (
                              <Brush
                                dataKey="requestIndex"
                                height={30}
                                travellerWidth={10}
                                stroke="#8b5cf6"
                                startIndex={tokenBrushRange.startIndex}
                                endIndex={tokenBrushRange.endIndex}
                                onChange={handleTokenBrushChange}
                              />
                            )}
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <div className="text-sm text-slate-500 italic text-center py-8">
                        No token data available for statistics.
                      </div>
                    )}
                  </div>

                  <div className="grid grid-cols-4 gap-3 mt-5">
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Total Tokens</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(tokenSummary.totalTokens)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Average Tokens</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(Math.round(tokenSummary.averageTokens))}
                      </p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Input Tokens</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(tokenSummary.totalInputTokens)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Output Tokens</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(tokenSummary.totalOutputTokens)}
                      </p>
                    </div>
                  </div>

                  <div className="mt-6">
                    <div className="flex items-center justify-between mb-4">
                      <h3 className="text-sm font-bold text-slate-700 dark:text-slate-200 flex items-center gap-2">
                        <Database size={16} className="text-emerald-500" />
                        Request Cache Token Usage
                      </h3>
                      <span className="text-xs text-slate-500 dark:text-slate-400">
                        Y: Prompt Tokens / Hit Rate (%) · X: Request #
                      </span>
                    </div>

                    {cacheChartData.length > 0 && hasAnyCacheData ? (
                      <div className="rounded-lg border border-gray-100 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/30 p-3 h-[340px]">
                        <ResponsiveContainer width="100%" height="100%">
                          <ComposedChart
                            data={cacheChartData}
                            onClick={handleCacheChartClick}
                            style={{ cursor: 'pointer' }}
                            margin={{ top: 14, right: 16, left: 8, bottom: 12 }}
                            barCategoryGap={getBarCategoryGap(cacheChartData.length)}
                            barGap={0}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.3} />
                            <XAxis
                              dataKey="requestIndex"
                              tick={{ fontSize: 11, fill: '#64748b' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              minTickGap={20}
                              padding={getLowCountXAxisPadding(cacheChartData.length)}
                            />
                            <YAxis
                              yAxisId="tokens"
                              tick={{ fontSize: 11, fill: '#64748b' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              tickFormatter={(value: number) => formatInteger(value)}
                              width={72}
                              label={{
                                value: 'Prompt Tokens',
                                angle: -90,
                                position: 'insideLeft',
                                offset: -4,
                                fill: '#64748b',
                                fontSize: 12,
                              }}
                            />
                            <YAxis
                              yAxisId="rate"
                              orientation="right"
                              domain={[0, 100]}
                              tick={{ fontSize: 11, fill: '#0891b2' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              tickFormatter={(value: number) => `${value}%`}
                              width={52}
                              label={{
                                value: 'Hit Rate (%)',
                                angle: 90,
                                position: 'insideRight',
                                offset: 6,
                                fill: '#0891b2',
                                fontSize: 12,
                              }}
                            />
                            <Tooltip
                              content={({ active, payload }) => {
                                if (!active || !payload || payload.length === 0) {
                                  return null;
                                }
                                const row = payload[0]?.payload as (typeof cacheChartData)[number] | undefined;
                                if (!row) return null;
                                return (
                                  <div className="rounded-lg border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2.5 shadow-lg text-xs font-mono">
                                    <div className="font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
                                      {formatRequestHeading(row.requestIndex, row.sequenceId)}
                                    </div>
                                    <div className="flex flex-col gap-1">
                                      <div className="flex items-center justify-between gap-4">
                                        <span className="text-cyan-600 dark:text-cyan-400">Hit Rate:</span>
                                        <span className="font-bold text-slate-800 dark:text-slate-100">
                                          {formatPercent(row.cacheHitRate, 1)}
                                        </span>
                                      </div>
                                      <div className="flex items-center justify-between gap-4">
                                        <span className="text-emerald-600 dark:text-emerald-400">Cache Read:</span>
                                        <span className="text-slate-800 dark:text-slate-100">
                                          {formatInteger(row.cacheReadTokens)}
                                        </span>
                                      </div>
                                      <div className="flex items-center justify-between gap-4">
                                        <span className="text-amber-600 dark:text-amber-400">Cache Write:</span>
                                        <span className="text-slate-800 dark:text-slate-100">
                                          {formatInteger(row.cacheWriteTokens)}
                                        </span>
                                      </div>
                                      <div className="flex items-center justify-between gap-4">
                                        <span className="text-slate-500 dark:text-slate-400">Uncached Input:</span>
                                        <span className="text-slate-800 dark:text-slate-100">
                                          {formatInteger(row.uncachedInputTokens)}
                                        </span>
                                      </div>
                                      <div className="flex items-center justify-between gap-4 border-t border-gray-200 dark:border-slate-700 pt-1 mt-0.5">
                                        <span className="text-slate-600 dark:text-slate-300">Total Prompt:</span>
                                        <span className="font-bold text-slate-800 dark:text-slate-100">
                                          {formatInteger(row.totalPromptTokens)}
                                        </span>
                                      </div>
                                    </div>
                                    <div className="mt-1.5 pt-1 border-t border-gray-100 dark:border-slate-800 text-[10px] font-sans text-slate-400 dark:text-slate-500">
                                      Click to open Chat
                                    </div>
                                  </div>
                                );
                              }}
                            />
                            {selectedRequestIndex !== null && (
                              <ReferenceLine
                                yAxisId="tokens"
                                x={selectedRequestIndex}
                                stroke="#3b82f6"
                                strokeWidth={1.5}
                                strokeDasharray="4 4"
                              />
                            )}
                            <Legend wrapperStyle={{ fontSize: 11 }} />
                            <Bar
                              yAxisId="tokens"
                              dataKey="cacheReadTokens"
                              name="Cache Read"
                              stackId="prompt"
                              fill="#10b981"
                              maxBarSize={MAX_BAR_SIZE}
                              cursor="pointer"
                              isAnimationActive={false}
                            />
                            <Bar
                              yAxisId="tokens"
                              dataKey="cacheWriteTokens"
                              name="Cache Write"
                              stackId="prompt"
                              fill="#f59e0b"
                              maxBarSize={MAX_BAR_SIZE}
                              cursor="pointer"
                              isAnimationActive={false}
                            />
                            <Bar
                              yAxisId="tokens"
                              dataKey="uncachedInputTokens"
                              name="Uncached Input"
                              stackId="prompt"
                              fill="#94a3b8"
                              maxBarSize={MAX_BAR_SIZE}
                              cursor="pointer"
                              isAnimationActive={false}
                            />
                            <Line
                              yAxisId="rate"
                              type="linear"
                              dataKey="cacheHitRate"
                              name="Hit Rate (%)"
                              stroke="#06b6d4"
                              strokeWidth={2}
                              dot={{ r: 2.5, strokeWidth: 1, fill: '#06b6d4', cursor: 'pointer' }}
                              activeDot={{ r: 4, cursor: 'pointer' }}
                              isAnimationActive={false}
                            />
                            {cacheBrushRange && (
                              <Brush
                                dataKey="requestIndex"
                                height={30}
                                travellerWidth={10}
                                stroke="#10b981"
                                startIndex={cacheBrushRange.startIndex}
                                endIndex={cacheBrushRange.endIndex}
                                onChange={handleCacheBrushChange}
                              />
                            )}
                          </ComposedChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <div className="rounded-lg border border-dashed border-gray-200 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/20 text-sm text-slate-500 italic text-center py-8">
                        No cache token data reported by the provider in this session.
                      </div>
                    )}
                  </div>

                  {hasAnyCacheData && (
                    <div className="grid grid-cols-4 gap-3 mt-5">
                      <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                        <p className="text-xs text-slate-500 dark:text-slate-400">Cache Hit Rate</p>
                        <p className={`text-lg font-semibold ${cacheSummary.cacheHitRate > 0 ? 'text-emerald-600 dark:text-emerald-400' : 'text-slate-800 dark:text-slate-100'}`}>
                          {formatPercent(cacheSummary.cacheHitRate, 1)}
                        </p>
                      </div>
                      <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                        <p className="text-xs text-slate-500 dark:text-slate-400">Cache Read</p>
                        <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                          {formatInteger(cacheSummary.totalCacheRead)}
                        </p>
                      </div>
                      <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                        <p className="text-xs text-slate-500 dark:text-slate-400">Cache Write</p>
                        <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                          {formatInteger(cacheSummary.totalCacheWrite)}
                        </p>
                      </div>
                      <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                        <p className="text-xs text-slate-500 dark:text-slate-400">Uncached Input</p>
                        <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                          {formatInteger(cacheSummary.totalUncachedInput)}
                        </p>
                      </div>
                    </div>
                  )}

                  <div className="mt-6">
                    <div className="flex items-center justify-between mb-4 gap-3">
                      <div className="flex items-center gap-2 min-w-0">
                        <h3 className="text-sm font-bold text-slate-700 dark:text-slate-200 flex items-center gap-2 shrink-0">
                          <Wrench size={16} className="text-orange-500" />
                          Tool Calls per Request
                        </h3>
                        {activeToolFilter && (
                          <button
                            type="button"
                            onClick={() => setSelectedToolFilter(null)}
                            className="inline-flex items-center gap-1.5 rounded-full border border-orange-200 dark:border-orange-800/70 bg-orange-50 dark:bg-orange-950/50 px-2 py-0.5 text-[11px] font-mono text-orange-700 dark:text-orange-300 hover:bg-orange-100 dark:hover:bg-orange-900/60 transition truncate"
                            title="Clear tool filter"
                          >
                            <span
                              className="w-2 h-2 rounded-full shrink-0"
                              style={{ backgroundColor: activeToolFilterColor ?? '#f97316' }}
                            />
                            <span className="truncate">{activeToolFilter}</span>
                            <span className="font-sans text-orange-500 dark:text-orange-400">×</span>
                          </button>
                        )}
                      </div>
                      <span className="text-xs text-slate-500 dark:text-slate-400 shrink-0">
                        Y: Tool Name · X: Request #
                      </span>
                    </div>

                    {toolStats.summary.totalToolCalls > 0 ? (
                      <div className="rounded-lg border border-gray-100 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/30 p-3 h-[360px]">
                        <ResponsiveContainer width="100%" height="100%">
                          <ComposedChart
                            data={toolLineChartData}
                            onClick={handleToolChartClick}
                            style={{ cursor: 'pointer' }}
                            margin={{ top: 14, right: 20, left: 8, bottom: 12 }}
                          >
                            <CartesianGrid strokeDasharray="3 3" stroke="#94a3b8" strokeOpacity={0.3} />
                            <XAxis
                              dataKey="requestIndex"
                              type="number"
                              domain={visibleToolDomain}
                              allowDataOverflow
                              allowDecimals={false}
                              tick={{ fontSize: 11, fill: '#64748b' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              minTickGap={20}
                              padding={getLowCountXAxisPadding(toolStats.chartData.length)}
                            />
                            <YAxis
                              dataKey="primaryToolIndex"
                              type="number"
                              domain={[0, Math.max(toolStats.toolNames.length - 1, 0)]}
                              ticks={toolStats.toolNames.map((_, idx) => idx)}
                              allowDecimals={false}
                              tick={{ fontSize: 11, fill: '#64748b' }}
                              tickLine={false}
                              axisLine={{ stroke: '#94a3b8', strokeOpacity: 0.3 }}
                              tickFormatter={(value: number) => {
                                const name = toolStats.toolNames[value] ?? `tool-${value}`;
                                return name.length > 22 ? `${name.slice(0, 21)}…` : name;
                              }}
                              width={toolYAxisWidth}
                              padding={{ top: 12, bottom: 12 }}
                            />
                            <Tooltip
                              content={({ active, payload }) => {
                                if (!active || !payload || payload.length === 0) {
                                  return null;
                                }
                                const rawPayload = payload[0]?.payload as {
                                  id?: string;
                                  requestIndex?: number;
                                  sequenceId?: string;
                                };
                                if (!rawPayload || typeof rawPayload.requestIndex !== 'number') {
                                  return null;
                                }
                                const row = toolStats.chartData.find(
                                  (item) => item.requestIndex === rawPayload.requestIndex
                                );
                                if (!row) return null;
                                const toolEntries = Object.entries(row.countsByTool).sort(
                                  (a, b) => b[1] - a[1] || a[0].localeCompare(b[0])
                                );
                                return (
                                  <div className="rounded-lg border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-900 px-3 py-2.5 shadow-lg text-xs font-mono">
                                    <div className="font-semibold text-slate-700 dark:text-slate-200 mb-1.5">
                                      {formatRequestHeading(row.requestIndex, row.sequenceId)}
                                    </div>
                                    {toolEntries.length > 0 ? (
                                      <div className="flex flex-col gap-1">
                                        {toolEntries.map(([name, count]) => (
                                          <div
                                            key={name}
                                            className={`flex items-center justify-between gap-4 ${
                                              activeToolFilter && activeToolFilter !== name
                                                ? 'opacity-45'
                                                : ''
                                            }`}
                                          >
                                            <span className="flex items-center gap-1.5 text-slate-600 dark:text-slate-300">
                                              <span
                                                className="w-2 h-2 rounded-full shrink-0"
                                                style={{
                                                  backgroundColor: toolColorMap.get(name) ?? '#94a3b8',
                                                }}
                                              />
                                              {name}
                                            </span>
                                            <span className="font-semibold text-slate-800 dark:text-slate-100">
                                              {formatInteger(count)}
                                            </span>
                                          </div>
                                        ))}
                                        <div className="flex items-center justify-between gap-4 border-t border-gray-200 dark:border-slate-700 pt-1 mt-0.5">
                                          <span className="text-slate-600 dark:text-slate-300">Total:</span>
                                          <span className="font-bold text-slate-800 dark:text-slate-100">
                                            {formatInteger(row.totalCalls)}
                                          </span>
                                        </div>
                                      </div>
                                    ) : (
                                      <div className="text-slate-400 dark:text-slate-500 font-sans italic">
                                        No tool calls
                                      </div>
                                    )}
                                    <div className="mt-1.5 pt-1 border-t border-gray-100 dark:border-slate-800 text-[10px] font-sans text-slate-400 dark:text-slate-500">
                                      Click to open Chat
                                    </div>
                                  </div>
                                );
                              }}
                            />
                            {selectedRequestIndex !== null && (
                              <ReferenceLine
                                x={selectedRequestIndex}
                                stroke="#3b82f6"
                                strokeWidth={1.5}
                                strokeDasharray="4 4"
                              />
                            )}
                            <Line
                              type="linear"
                              dataKey="primaryToolIndex"
                              name="Tool Sequence"
                              stroke={activeToolFilterColor ?? '#f97316'}
                              strokeWidth={1.75}
                              dot={false}
                              activeDot={false}
                              connectNulls={false}
                              isAnimationActive={false}
                            />
                            <Scatter
                              data={visibleToolPoints}
                              dataKey="toolIndex"
                              name="Tool Calls"
                              fill={activeToolFilterColor ?? '#ea580c'}
                              cursor="pointer"
                              isAnimationActive={false}
                              onClick={(point: unknown) => {
                                if (typeof point !== 'object' || point === null) return;
                                const record = point as Record<string, unknown>;
                                const payload =
                                  typeof record.payload === 'object' && record.payload !== null
                                    ? (record.payload as Record<string, unknown>)
                                    : record;
                                if (typeof payload.id === 'string') {
                                  handleOpenExchangeFromChart(payload.id);
                                }
                              }}
                            />
                            {toolBrushRange && (
                              <Brush
                                dataKey="requestIndex"
                                height={30}
                                travellerWidth={10}
                                stroke="#f97316"
                                startIndex={toolBrushRange.startIndex}
                                endIndex={toolBrushRange.endIndex}
                                onChange={handleToolBrushChange}
                              />
                            )}
                          </ComposedChart>
                        </ResponsiveContainer>
                      </div>
                    ) : (
                      <div className="rounded-lg border border-dashed border-gray-200 dark:border-slate-800 bg-gray-50 dark:bg-slate-900/20 text-sm text-slate-500 italic text-center py-8">
                        No tool call data available for statistics.
                      </div>
                    )}
                  </div>

                  <div className="grid grid-cols-4 gap-3 mt-5">
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Total Tool Calls</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(toolStats.summary.totalToolCalls)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Unique Tools</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(toolStats.summary.uniqueTools)}
                      </p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Avg Calls / Request</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {toolStats.summary.averageToolCallsPerRequest.toLocaleString(undefined, {
                          minimumFractionDigits: 2,
                          maximumFractionDigits: 2,
                        })}
                      </p>
                    </div>
                    <div className="rounded-lg border border-gray-200 dark:border-slate-700 p-3 bg-white dark:bg-slate-900/40">
                      <p className="text-xs text-slate-500 dark:text-slate-400">Peak Calls / Request</p>
                      <p className="text-lg font-semibold text-slate-800 dark:text-slate-100">
                        {formatInteger(toolStats.summary.maxToolCallsInRequest)}
                      </p>
                    </div>
                  </div>

                  <div className="mt-5 rounded-lg border border-gray-200 dark:border-slate-700 overflow-hidden bg-white dark:bg-slate-900/40">
                    <div className="px-4 py-3 border-b border-gray-200 dark:border-slate-700 bg-gray-50 dark:bg-slate-900/70 flex items-center justify-between gap-2">
                      <h4 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
                        Tool Call Counts
                      </h4>
                      <span className="text-[11px] text-slate-500 dark:text-slate-400">
                        {activeToolFilter ? (
                          <button
                            type="button"
                            onClick={() => setSelectedToolFilter(null)}
                            className="text-orange-600 dark:text-orange-400 hover:underline font-medium"
                          >
                            Clear filter
                          </button>
                        ) : toolStats.counts.length > 0 ? (
                          'Click a row to filter chart'
                        ) : null}
                      </span>
                    </div>
                    {toolStats.counts.length > 0 ? (
                      <div className="max-h-[280px] overflow-auto custom-scrollbar">
                        <table className="w-full text-sm">
                          <thead className="sticky top-0 bg-white dark:bg-slate-900/95">
                            <tr className="text-left border-b border-gray-200 dark:border-slate-700">
                              <th className="px-4 py-2 font-semibold text-slate-600 dark:text-slate-300">
                                Tool Name
                              </th>
                              <th className="px-4 py-2 font-semibold text-slate-600 dark:text-slate-300 text-right w-24">
                                Calls
                              </th>
                              <th className="px-4 py-2 font-semibold text-slate-600 dark:text-slate-300 text-right w-48">
                                Share
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            {toolStats.counts.map((row) => {
                              const isActive = activeToolFilter === row.toolName;
                              const isDimmed = Boolean(activeToolFilter && !isActive);
                              return (
                                <tr
                                  key={row.toolName}
                                  className={`border-b border-gray-100 dark:border-slate-800 last:border-b-0 transition-colors ${
                                    isActive
                                      ? 'bg-orange-50/80 dark:bg-orange-950/40'
                                      : 'hover:bg-gray-50 dark:hover:bg-slate-800/50'
                                  } ${isDimmed ? 'opacity-60' : ''}`}
                                >
                                  <td className="px-4 py-2 font-mono text-slate-700 dark:text-slate-200">
                                    <button
                                      type="button"
                                      aria-pressed={isActive}
                                      onClick={() => handleToggleToolFilter(row.toolName)}
                                      className="flex w-full items-center gap-2 min-w-0 text-left rounded cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-orange-500/70"
                                    >
                                      <span
                                        className="w-2.5 h-2.5 rounded-sm shrink-0"
                                        style={{ backgroundColor: row.color }}
                                      />
                                      <span className="truncate">{row.toolName}</span>
                                      {row.isOther && (
                                        <span className="text-[10px] font-sans px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-500 dark:text-slate-400 shrink-0">
                                          Other
                                        </span>
                                      )}
                                    </button>
                                  </td>
                                  <td className="px-4 py-2 text-right font-mono text-slate-700 dark:text-slate-200">
                                    {formatInteger(row.count)}
                                  </td>
                                  <td className="px-4 py-2">
                                    <div className="flex items-center justify-end gap-2">
                                      <div className="w-24 h-2 rounded-full bg-gray-100 dark:bg-slate-800 overflow-hidden">
                                        <div
                                          className="h-full rounded-full transition-all"
                                          style={{
                                            width: `${Math.min(100, Math.max(0, row.sharePercent))}%`,
                                            backgroundColor: row.color,
                                          }}
                                        />
                                      </div>
                                      <span className="text-xs font-mono text-slate-600 dark:text-slate-300 w-12 text-right">
                                        {formatPercent(row.sharePercent, 1)}
                                      </span>
                                    </div>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    ) : (
                      <div className="px-4 py-6 text-sm text-slate-500 italic text-center">
                        No tool calls were found in this session.
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* Raw JSON View */}
            {activeTab === 'raw' && (
              isExchangeReady ? (
              <div className="flex flex-col h-full">
                <div className="flex justify-end mb-4">
                  <button
                    onClick={() => setIsJsonWrapped((prev) => !prev)}
                    className="inline-flex items-center gap-2 px-3 py-1.5 text-xs font-medium rounded-md border border-gray-200 dark:border-slate-700 bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-200 hover:bg-gray-100 dark:hover:bg-slate-800 transition"
                    type="button"
                  >
                    <WrapText size={14} />
                    {isJsonWrapped ? '关闭换行' : '自动换行'}
                  </button>
                </div>
                <div className="grid grid-cols-2 gap-6 h-full">
                  <div className="flex flex-col h-full overflow-hidden">
                    <div className="text-xs font-bold text-slate-500 dark:text-slate-400 mb-3 flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2">
                        <div className="w-2 h-2 rounded-full bg-blue-500"></div>
                        Request Body
                      </div>
                      {requestBodyText && (
                        <CopyButton
                          content={requestBodyText}
                          className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700"
                        />
                      )}
                    </div>
                    <div className="flex-1 overflow-hidden rounded-lg shadow-inner border border-gray-200 dark:border-transparent">
                      <JSONViewer data={currentExchange.rawRequest} wrap={isJsonWrapped} />
                    </div>
                  </div>
                  <div className="flex flex-col h-full overflow-hidden">
                    <div className="text-xs font-bold text-slate-500 dark:text-slate-400 mb-3 flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2">
                        <div className="w-2 h-2 rounded-full bg-green-500"></div>
                        Response Body
                      </div>
                      {responseBodyText && (
                        <CopyButton
                          content={responseBodyText}
                          className="bg-white dark:bg-slate-800 border border-gray-200 dark:border-slate-700"
                        />
                      )}
                    </div>
                    <div className="flex-1 overflow-hidden rounded-lg shadow-inner border border-gray-200 dark:border-transparent">
                      {currentExchange.rawResponse ? (
                        <JSONViewer data={currentExchange.rawResponse} wrap={isJsonWrapped} />
                      ) : (
                        <div className="h-full p-4 bg-gray-50 dark:bg-slate-900/30 border border-gray-200 dark:border-slate-800 rounded text-slate-500 text-xs font-mono flex items-center justify-center">
                          Response file missing or corrupt
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
              ) : (
                <DetailsLoadingState label="Loading raw request/response payloads..." />
              )
            )}
          </div>

          {activeTab === 'chat' && (
            <div className="absolute bottom-6 right-6 flex flex-col gap-3 z-30">
              <button
                onClick={() => scrollChatTo('top')}
                className={`p-3 rounded-full border border-gray-200 dark:border-slate-700 shadow-lg bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-200 transition hover:-translate-y-0.5 hover:bg-blue-50 dark:hover:bg-slate-800/80 ${
                  chatScrollEdges.atTop
                    ? 'opacity-40 cursor-not-allowed hover:translate-y-0 hover:bg-white dark:hover:bg-slate-900'
                    : ''
                }`}
                aria-label="Scroll to top"
                disabled={chatScrollEdges.atTop}
                type="button"
              >
                <ArrowUp size={16} />
              </button>
              <button
                onClick={() => scrollChatTo('bottom')}
                className={`p-3 rounded-full border border-gray-200 dark:border-slate-700 shadow-lg bg-white dark:bg-slate-900 text-slate-600 dark:text-slate-200 transition hover:translate-y-0.5 hover:bg-blue-50 dark:hover:bg-slate-800/80 ${
                  chatScrollEdges.atBottom
                    ? 'opacity-40 cursor-not-allowed hover:translate-y-0 hover:bg-white dark:hover:bg-slate-900'
                    : ''
                }`}
                aria-label="Scroll to bottom"
                disabled={chatScrollEdges.atBottom}
                type="button"
              >
                <ArrowDown size={16} />
              </button>
            </div>
          )}
        </>
      ) : (
        <div className="flex-1 flex items-center justify-center text-slate-400 dark:text-slate-600 flex-col gap-6 bg-white dark:bg-[#0f172a]">
          <div className="w-20 h-20 bg-gray-100 dark:bg-slate-800/50 rounded-full flex items-center justify-center animate-pulse">
            <Activity size={32} className="opacity-40" />
          </div>
          <p className="text-sm font-medium tracking-wide uppercase opacity-70">
            {isLoadingSession ? 'Loading session details' : 'Select a request to inspect details'}
          </p>
        </div>
      )}
    </div>
  );
};
