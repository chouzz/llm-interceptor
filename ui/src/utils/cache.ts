import type { UsageMetrics } from '../types';

export interface CacheBreakdown {
  hasCacheData: boolean;
  cacheReadTokens: number;
  cacheWriteTokens: number;
  uncachedInputTokens: number;
  totalPromptTokens: number;
  cacheHitRate: number; // 0 to 100
}

/**
 * Compute provider-aware cache token breakdown and hit rate percentage.
 *
 * - Anthropic: `input_tokens` only counts uncached input tokens;
 *   `cache_read_tokens` and `cache_write_tokens` are additive.
 * - OpenAI / Gemini: `input_tokens` (prompt_tokens / promptTokenCount)
 *   already includes cached tokens.
 */
export function computeCacheBreakdown(
  usage: UsageMetrics | undefined,
  provider?: string
): CacheBreakdown {
  if (!usage) {
    return {
      hasCacheData: false,
      cacheReadTokens: 0,
      cacheWriteTokens: 0,
      uncachedInputTokens: 0,
      totalPromptTokens: 0,
      cacheHitRate: 0,
    };
  }

  const hasCacheData =
    usage.cache_read_tokens != null || usage.cache_write_tokens != null;
  const cacheReadTokens = Math.max(usage.cache_read_tokens ?? 0, 0);
  const cacheWriteTokens = Math.max(usage.cache_write_tokens ?? 0, 0);
  const rawInput = Math.max(usage.input_tokens ?? 0, 0);

  let uncachedInputTokens: number;
  let totalPromptTokens: number;

  if (provider === 'anthropic') {
    uncachedInputTokens = rawInput;
    totalPromptTokens = rawInput + cacheReadTokens + cacheWriteTokens;
  } else {
    totalPromptTokens = Math.max(rawInput, cacheReadTokens + cacheWriteTokens);
    uncachedInputTokens = Math.max(
      totalPromptTokens - cacheReadTokens - cacheWriteTokens,
      0
    );
  }

  const cacheHitRate =
    totalPromptTokens > 0 ? (cacheReadTokens / totalPromptTokens) * 100 : 0;

  return {
    hasCacheData,
    cacheReadTokens,
    cacheWriteTokens,
    uncachedInputTokens,
    totalPromptTokens,
    cacheHitRate,
  };
}
