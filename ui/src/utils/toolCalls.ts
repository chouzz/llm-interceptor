import type { NormalizedExchange } from '../types';

export const MAX_TOP_TOOLS = 6;
export const OTHER_TOOL_LABEL = 'Other';
export const OTHER_TOOL_COLOR = '#94a3b8';

export const TOOL_SERIES_COLORS = [
  '#f97316', // orange-500
  '#3b82f6', // blue-500
  '#10b981', // emerald-500
  '#8b5cf6', // violet-500
  '#ec4899', // pink-500
  '#14b8a6', // teal-500
] as const;

export interface ToolCallSeries {
  key: string;
  label: string;
  color: string;
  isOther: boolean;
}

export interface ToolCallCountRow {
  toolName: string;
  count: number;
  sharePercent: number;
  color: string;
  isOther: boolean;
}

export interface ToolCallChartRow {
  id: string;
  sequenceId?: string;
  requestIndex: number;
  totalCalls: number;
  primaryToolIndex: number | null;
  primaryToolName: string | null;
  countsByTool: Record<string, number>;
  seriesCounts: Record<string, number>;
}

export interface ToolCallPoint {
  id: string;
  sequenceId?: string;
  requestIndex: number;
  toolName: string;
  toolIndex: number;
  count: number;
}

export interface ToolCallSummary {
  totalToolCalls: number;
  uniqueTools: number;
  averageToolCallsPerRequest: number;
  maxToolCallsInRequest: number;
  requestsWithToolCalls: number;
  totalRequests: number;
}

export interface ToolCallStats {
  chartData: ToolCallChartRow[];
  toolNames: string[];
  points: ToolCallPoint[];
  series: ToolCallSeries[];
  counts: ToolCallCountRow[];
  summary: ToolCallSummary;
}

type ToolCallExchangeInput = Pick<
  NormalizedExchange,
  'id' | 'sequenceId' | 'responseToolCalls' | 'responseContent'
>;

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null;

const normalizeToolName = (value: unknown): string =>
  typeof value === 'string' && value.trim().length > 0 ? value.trim() : 'unknown';

/**
 * Extract tool calls initiated by the model in a single exchange.
 *
 * Uses `responseToolCalls` from the lightweight session overview first so stats
 * are complete even before full request bodies are lazily loaded. Falls back to
 * `tool_use` blocks in `responseContent` when overview metadata is empty.
 * Intentionally never scans `exchange.messages`, which contains historical turns
 * and would duplicate earlier tool calls across later requests.
 */
export function extractExchangeToolNames(
  exchange: Pick<NormalizedExchange, 'responseToolCalls' | 'responseContent'>
): string[] {
  if (Array.isArray(exchange.responseToolCalls) && exchange.responseToolCalls.length > 0) {
    return exchange.responseToolCalls.map((call) => normalizeToolName(call?.name));
  }

  if (!Array.isArray(exchange.responseContent)) {
    return [];
  }

  const names: string[] = [];
  for (const block of exchange.responseContent) {
    if (isRecord(block) && block.type === 'tool_use') {
      names.push(normalizeToolName(block.name));
    }
  }
  return names;
}

/**
 * Aggregate per-request tool call counts for a stacked bar chart and summary table.
 */
export function computeToolCallStats(
  exchanges: ToolCallExchangeInput[],
  maxTopTools = MAX_TOP_TOOLS
): ToolCallStats {
  const safeMaxTop = Math.max(0, Math.floor(maxTopTools));
  const totalCounts = new Map<string, number>();
  const perRequestMaps: Array<{
    exchange: ToolCallExchangeInput;
    requestIndex: number;
    totalCalls: number;
    map: Map<string, number>;
  }> = [];

  let totalToolCalls = 0;
  let maxToolCallsInRequest = 0;
  let requestsWithToolCalls = 0;

  exchanges.forEach((exchange, idx) => {
    const names = extractExchangeToolNames(exchange);
    const map = new Map<string, number>();
    for (const name of names) {
      map.set(name, (map.get(name) ?? 0) + 1);
      totalCounts.set(name, (totalCounts.get(name) ?? 0) + 1);
    }

    const reqTotal = names.length;
    totalToolCalls += reqTotal;
    if (reqTotal > 0) {
      requestsWithToolCalls += 1;
    }
    if (reqTotal > maxToolCallsInRequest) {
      maxToolCallsInRequest = reqTotal;
    }

    perRequestMaps.push({
      exchange,
      requestIndex: idx + 1,
      totalCalls: reqTotal,
      map,
    });
  });

  const sortedTools = Array.from(totalCounts.entries()).sort(
    (a, b) => b[1] - a[1] || a[0].localeCompare(b[0])
  );
  const toolNames = sortedTools.map(([toolName]) => toolName);
  const toolToIndex = new Map<string, number>(
    toolNames.map((toolName, idx) => [toolName, idx])
  );

  const topTools = sortedTools.slice(0, safeMaxTop);
  const hasOther = sortedTools.length > safeMaxTop;
  const toolToSeriesKey = new Map<string, string>();
  const toolToColor = new Map<string, string>();
  const toolIsOther = new Map<string, boolean>();
  const series: ToolCallSeries[] = [];

  topTools.forEach(([toolName], idx) => {
    const key = `series_${idx}`;
    const color = TOOL_SERIES_COLORS[idx % TOOL_SERIES_COLORS.length];
    toolToSeriesKey.set(toolName, key);
    toolToColor.set(toolName, color);
    toolIsOther.set(toolName, false);
    series.push({
      key,
      label: toolName,
      color,
      isOther: false,
    });
  });

  const otherKey = 'series_other';
  if (hasOther) {
    series.push({
      key: otherKey,
      label: topTools.some(([toolName]) => toolName === OTHER_TOOL_LABEL)
        ? `${OTHER_TOOL_LABEL} tools`
        : OTHER_TOOL_LABEL,
      color: OTHER_TOOL_COLOR,
      isOther: true,
    });
    for (const [toolName] of sortedTools.slice(safeMaxTop)) {
      toolToSeriesKey.set(toolName, otherKey);
      toolToColor.set(toolName, OTHER_TOOL_COLOR);
      toolIsOther.set(toolName, true);
    }
  }

  const points: ToolCallPoint[] = [];
  const chartData: ToolCallChartRow[] = perRequestMaps.map(
    ({ exchange, requestIndex, totalCalls, map }) => {
      const countsByTool: Record<string, number> = Object.create(null);
      const seriesCounts: Record<string, number> = Object.create(null);

      for (const item of series) {
        seriesCounts[item.key] = 0;
      }

      let primaryToolName: string | null = null;
      let primaryToolCount = -1;

      for (const [toolName, count] of map.entries()) {
        countsByTool[toolName] = count;
        const seriesKey = toolToSeriesKey.get(toolName);
        if (seriesKey) {
          seriesCounts[seriesKey] = (seriesCounts[seriesKey] ?? 0) + count;
        }
        const toolIndex = toolToIndex.get(toolName);
        if (typeof toolIndex === 'number') {
          points.push({
            id: exchange.id,
            sequenceId: exchange.sequenceId,
            requestIndex,
            toolName,
            toolIndex,
            count,
          });
        }
        if (count > primaryToolCount) {
          primaryToolCount = count;
          primaryToolName = toolName;
        }
      }

      const primaryToolIndex =
        primaryToolName !== null ? (toolToIndex.get(primaryToolName) ?? null) : null;

      return {
        id: exchange.id,
        sequenceId: exchange.sequenceId,
        requestIndex,
        totalCalls,
        primaryToolIndex,
        primaryToolName,
        countsByTool,
        seriesCounts,
      };
    }
  );

  const counts: ToolCallCountRow[] = sortedTools.map(([toolName, count]) => ({
    toolName,
    count,
    sharePercent: totalToolCalls > 0 ? (count / totalToolCalls) * 100 : 0,
    color: toolToColor.get(toolName) ?? OTHER_TOOL_COLOR,
    isOther: toolIsOther.get(toolName) ?? true,
  }));

  return {
    chartData,
    toolNames,
    points,
    series,
    counts,
    summary: {
      totalToolCalls,
      uniqueTools: sortedTools.length,
      averageToolCallsPerRequest:
        exchanges.length > 0 ? totalToolCalls / exchanges.length : 0,
      maxToolCallsInRequest,
      requestsWithToolCalls,
      totalRequests: exchanges.length,
    },
  };
}

export interface ToolBrushRange {
  startIndex: number;
  endIndex: number;
}

export function getVisibleToolDomain(
  chartData: ToolCallChartRow[],
  brushRange: ToolBrushRange | null
): [number, number] {
  const total = chartData.length;
  if (total === 0) {
    return [1, 1];
  }
  const startIdx = brushRange ? Math.max(0, Math.min(total - 1, brushRange.startIndex)) : 0;
  const endIdx = brushRange ? Math.max(startIdx, Math.min(total - 1, brushRange.endIndex)) : total - 1;
  const startReq = chartData[startIdx]?.requestIndex ?? 1;
  const endReq = chartData[endIdx]?.requestIndex ?? total;
  return [startReq, endReq];
}

export function filterVisibleToolPoints(
  points: ToolCallPoint[],
  domain: [number, number],
  activeToolFilter: string | null
): ToolCallPoint[] {
  const [startReq, endReq] = domain;
  return points.filter((point) => {
    if (point.requestIndex < startReq || point.requestIndex > endReq) {
      return false;
    }
    if (activeToolFilter && point.toolName !== activeToolFilter) {
      return false;
    }
    return true;
  });
}

export function buildToolLineChartData(
  chartData: ToolCallChartRow[],
  toolNames: string[],
  activeToolFilter: string | null
): ToolCallChartRow[] {
  if (!activeToolFilter) {
    return chartData;
  }
  const filteredIndex = toolNames.indexOf(activeToolFilter);
  return chartData.map((row) => ({
    ...row,
    primaryToolIndex:
      filteredIndex >= 0 && (row.countsByTool[activeToolFilter] ?? 0) > 0
        ? filteredIndex
        : null,
  }));
}

export function resolveToolChartClickExchangeId(
  chartData: ToolCallChartRow[],
  state: { activeTooltipIndex?: number | string | null; activeLabel?: number | string | null } | null | undefined
): string | null {
  const activeLabel = state?.activeLabel;
  if (typeof activeLabel === 'number' && Number.isInteger(activeLabel)) {
    const match = chartData.find((row) => row.requestIndex === activeLabel);
    if (match) {
      return match.id;
    }
  }
  const rawIndex = state?.activeTooltipIndex;
  const index =
    typeof rawIndex === 'number'
      ? rawIndex
      : typeof rawIndex === 'string' && rawIndex.trim().length > 0
        ? Number(rawIndex)
        : -1;
  if (Number.isInteger(index) && index >= 0 && index < chartData.length) {
    return chartData[index].id;
  }
  return null;
}

export function resolveToolDotClickExchangeId(point: unknown): string | null {
  if (typeof point !== 'object' || point === null) {
    return null;
  }
  const record = point as Record<string, unknown>;
  const payload =
    typeof record.payload === 'object' && record.payload !== null
      ? (record.payload as Record<string, unknown>)
      : record;
  return typeof payload.id === 'string' ? payload.id : null;
}
