import React from 'react';
import type { UsageMetrics } from '../../types';
import { computeCacheBreakdown } from '../../utils/cache';

export const TokenBadge: React.FC<{
  usage?: UsageMetrics;
  provider?: string;
}> = ({ usage, provider }) => {
  if (!usage) return null;
  const inputTokens = typeof usage.input_tokens === 'number' ? usage.input_tokens : 0;
  const outputTokens =
    typeof usage.output_tokens === 'number' ? usage.output_tokens : 0;
  const totalTokens = typeof usage.total_tokens === 'number' ? usage.total_tokens : (inputTokens + outputTokens);
  const cache = computeCacheBreakdown(usage, provider);
  const showCache = cache.cacheReadTokens > 0 || cache.cacheWriteTokens > 0;

  return (
    <div className="flex gap-3 text-xs font-mono text-gray-500 dark:text-gray-400 bg-gray-100 dark:bg-gray-800 px-2 py-1 rounded border border-gray-200 dark:border-gray-700">
      <span className="flex items-center gap-1">
        <span className="text-blue-600 dark:text-blue-400">In:</span>{' '}
        {inputTokens.toLocaleString()}
      </span>
      <span className="flex items-center gap-1">
        <span className="text-purple-600 dark:text-purple-400">Out:</span>{' '}
        {outputTokens.toLocaleString()}
      </span>
      {showCache && (
        <span className="flex items-center gap-1 border-l border-gray-300 dark:border-gray-600 pl-2">
          <span className="text-emerald-600 dark:text-emerald-400">Cache:</span>{' '}
          {cache.cacheReadTokens.toLocaleString()}
          {cache.totalPromptTokens > 0 && (
            <span className="text-cyan-600 dark:text-cyan-400">
              ({cache.cacheHitRate.toFixed(0)}%)
            </span>
          )}
        </span>
      )}
      <span className="flex items-center gap-1 text-gray-400 border-l border-gray-300 dark:border-gray-600 pl-2">
        Total: {totalTokens.toLocaleString()}
      </span>
    </div>
  );
};
