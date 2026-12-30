import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  OTHER_TOOL_COLOR,
  OTHER_TOOL_LABEL,
  buildToolLineChartData,
  computeToolCallStats,
  extractExchangeToolNames,
  filterVisibleToolPoints,
  getVisibleToolDomain,
  resolveToolChartClickExchangeId,
  resolveToolDotClickExchangeId,
} from '../src/utils/toolCalls.ts';

describe('extractExchangeToolNames', () => {
  it('prefers responseToolCalls and ignores responseContent when metadata is present', () => {
    const names = extractExchangeToolNames({
      responseToolCalls: [{ name: 'Read' }, { name: 'Bash' }],
      responseContent: [{ type: 'tool_use', name: 'OldTool' }],
    });

    assert.deepEqual(names, ['Read', 'Bash']);
  });

  it('falls back to responseContent tool_use blocks when responseToolCalls is empty', () => {
    const names = extractExchangeToolNames({
      responseToolCalls: [],
      responseContent: [
        { type: 'text', text: 'thinking' },
        { type: 'tool_use', name: 'Edit' },
        { type: 'tool_result', content: 'ignored' },
        { type: 'tool_use', name: '  ' },
      ],
    });

    assert.deepEqual(names, ['Edit', 'unknown']);
  });
});

describe('computeToolCallStats', () => {
  it('returns empty stats for an empty session', () => {
    const stats = computeToolCallStats([]);
    assert.deepEqual(stats.chartData, []);
    assert.deepEqual(stats.toolNames, []);
    assert.deepEqual(stats.points, []);
    assert.deepEqual(stats.series, []);
    assert.deepEqual(stats.counts, []);
    assert.deepEqual(stats.summary, {
      totalToolCalls: 0,
      uniqueTools: 0,
      averageToolCallsPerRequest: 0,
      maxToolCallsInRequest: 0,
      requestsWithToolCalls: 0,
      totalRequests: 0,
    });
  });

  it('keeps zero-call requests on the X axis and computes accurate summary metrics', () => {
    const stats = computeToolCallStats([
      {
        id: 'ex-1',
        sequenceId: '001',
        responseToolCalls: [{ name: 'Read' }, { name: 'Read' }, { name: 'Grep' }],
        responseContent: [],
      },
      {
        id: 'ex-2',
        sequenceId: '002',
        responseToolCalls: [],
        responseContent: [{ type: 'text', text: 'final answer' }],
      },
      {
        id: 'ex-3',
        sequenceId: '003',
        responseToolCalls: [{ name: 'Edit' }],
        responseContent: [],
      },
    ]);

    assert.equal(stats.chartData.length, 3);
    assert.deepEqual(
      stats.chartData.map((row) => ({
        requestIndex: row.requestIndex,
        totalCalls: row.totalCalls,
        primaryToolName: row.primaryToolName,
        primaryToolIndex: row.primaryToolIndex,
      })),
      [
        { requestIndex: 1, totalCalls: 3, primaryToolName: 'Read', primaryToolIndex: 0 },
        { requestIndex: 2, totalCalls: 0, primaryToolName: null, primaryToolIndex: null },
        { requestIndex: 3, totalCalls: 1, primaryToolName: 'Edit', primaryToolIndex: 1 },
      ]
    );
    assert.deepEqual(stats.toolNames, ['Read', 'Edit', 'Grep']);
    assert.deepEqual(
      stats.points.map((p) => ({
        requestIndex: p.requestIndex,
        toolName: p.toolName,
        toolIndex: p.toolIndex,
        count: p.count,
      })),
      [
        { requestIndex: 1, toolName: 'Read', toolIndex: 0, count: 2 },
        { requestIndex: 1, toolName: 'Grep', toolIndex: 2, count: 1 },
        { requestIndex: 3, toolName: 'Edit', toolIndex: 1, count: 1 },
      ]
    );

    assert.deepEqual(stats.summary, {
      totalToolCalls: 4,
      uniqueTools: 3,
      averageToolCallsPerRequest: 4 / 3,
      maxToolCallsInRequest: 3,
      requestsWithToolCalls: 2,
      totalRequests: 3,
    });

    assert.deepEqual(
      stats.counts.map((c) => ({ toolName: c.toolName, count: c.count, sharePercent: c.sharePercent })),
      [
        { toolName: 'Read', count: 2, sharePercent: 50 },
        { toolName: 'Edit', count: 1, sharePercent: 25 },
        { toolName: 'Grep', count: 1, sharePercent: 25 },
      ]
    );
  });

  it('groups tools beyond maxTopTools into Other without colliding with a tool named Other', () => {
    const stats = computeToolCallStats(
      [
        {
          id: 'ex-1',
          sequenceId: '001',
          responseToolCalls: [
            { name: 'Other' },
            { name: 'Other' },
            { name: 'Other' },
            { name: 'Read' },
            { name: 'Read' },
            { name: 'Bash' },
          ],
          responseContent: [],
        },
      ],
      1
    );

    assert.equal(stats.series.length, 2);
    assert.equal(stats.series[0].label, 'Other');
    assert.equal(stats.series[0].isOther, false);
    assert.equal(stats.series[1].label, `${OTHER_TOOL_LABEL} tools`);
    assert.equal(stats.series[1].isOther, true);
    assert.equal(stats.series[1].color, OTHER_TOOL_COLOR);

    assert.equal(stats.chartData[0].seriesCounts[stats.series[0].key], 3);
    assert.equal(stats.chartData[0].seriesCounts[stats.series[1].key], 3);
    assert.equal(stats.counts[0].toolName, 'Other');
    assert.equal(stats.counts[0].isOther, false);
    assert.equal(stats.counts[1].toolName, 'Read');
    assert.equal(stats.counts[1].isOther, true);
    assert.equal(stats.counts[2].toolName, 'Bash');
    assert.equal(stats.counts[2].isOther, true);
  });
});

describe('tool call line chart helpers', () => {
  it('scopes domain and visible dots (including secondary tools) to the brush window for >50 requests', () => {
    const exchanges = Array.from({ length: 60 }, (_, idx) => {
      const requestNumber = idx + 1;
      if (requestNumber === 5) {
        return {
          id: `ex-${requestNumber}`,
          sequenceId: String(requestNumber).padStart(3, '0'),
          responseToolCalls: [{ name: 'Read' }, { name: 'Bash' }],
          responseContent: [],
        };
      }
      if (requestNumber === 55) {
        return {
          id: `ex-${requestNumber}`,
          sequenceId: String(requestNumber).padStart(3, '0'),
          responseToolCalls: [{ name: 'Read' }, { name: 'Edit' }, { name: 'Grep' }],
          responseContent: [],
        };
      }
      return {
        id: `ex-${requestNumber}`,
        sequenceId: String(requestNumber).padStart(3, '0'),
        responseToolCalls: [],
        responseContent: [],
      };
    });

    const stats = computeToolCallStats(exchanges);
    const domain = getVisibleToolDomain(stats.chartData, { startIndex: 10, endIndex: 59 });
    assert.deepEqual(domain, [11, 60]);

    const visiblePoints = filterVisibleToolPoints(stats.points, domain, null);
    assert.deepEqual(
      visiblePoints.map((point) => ({ requestIndex: point.requestIndex, toolName: point.toolName })),
      [
        { requestIndex: 55, toolName: 'Read' },
        { requestIndex: 55, toolName: 'Edit' },
        { requestIndex: 55, toolName: 'Grep' },
      ]
    );

    const filteredPoints = filterVisibleToolPoints(stats.points, domain, 'Grep');
    assert.deepEqual(
      filteredPoints.map((point) => ({ requestIndex: point.requestIndex, toolName: point.toolName })),
      [{ requestIndex: 55, toolName: 'Grep' }]
    );

    const grepIndex = stats.toolNames.indexOf('Grep');
    const filteredLine = buildToolLineChartData(stats.chartData, stats.toolNames, 'Grep');
    assert.equal(filteredLine[54].primaryToolIndex, grepIndex);
    assert.equal(filteredLine[4].primaryToolIndex, null);
  });

  it('resolves clicks from both dots and zero-call requests', () => {
    const stats = computeToolCallStats([
      {
        id: 'ex-1',
        sequenceId: '001',
        responseToolCalls: [{ name: 'Read' }, { name: 'Bash' }],
        responseContent: [],
      },
      {
        id: 'ex-2',
        sequenceId: '002',
        responseToolCalls: [],
        responseContent: [{ type: 'text', text: 'no tool calls' }],
      },
      {
        id: 'ex-3',
        sequenceId: '003',
        responseToolCalls: [{ name: 'Edit' }],
        responseContent: [],
      },
    ]);

    assert.equal(resolveToolDotClickExchangeId({ payload: stats.points[1] }), 'ex-1');
    assert.equal(resolveToolDotClickExchangeId(stats.points[2]), 'ex-3');
    assert.equal(resolveToolChartClickExchangeId(stats.chartData, { activeLabel: 2 }), 'ex-2');
    assert.equal(
      resolveToolChartClickExchangeId(stats.chartData, { activeTooltipIndex: 1 }),
      'ex-2'
    );
    assert.equal(resolveToolChartClickExchangeId(stats.chartData, { activeLabel: 99 }), null);
    assert.equal(resolveToolDotClickExchangeId(null), null);
  });
});
