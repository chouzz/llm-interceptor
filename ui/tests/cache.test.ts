import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { computeCacheBreakdown } from '../src/utils/cache.ts';

describe('computeCacheBreakdown', () => {
  it('returns zeroed breakdown when usage is undefined', () => {
    assert.deepEqual(computeCacheBreakdown(undefined, 'anthropic'), {
      hasCacheData: false,
      cacheReadTokens: 0,
      cacheWriteTokens: 0,
      uncachedInputTokens: 0,
      totalPromptTokens: 0,
      cacheHitRate: 0,
    });
  });

  it('distinguishes missing cache fields from explicit zero cache fields', () => {
    const missing = computeCacheBreakdown(
      { input_tokens: 1000, output_tokens: 100, total_tokens: 1100 },
      'openai'
    );
    assert.equal(missing.hasCacheData, false);
    assert.equal(missing.totalPromptTokens, 1000);
    assert.equal(missing.uncachedInputTokens, 1000);
    assert.equal(missing.cacheHitRate, 0);

    const nullFields = computeCacheBreakdown(
      {
        input_tokens: 1000,
        output_tokens: 100,
        total_tokens: 1100,
        cache_read_tokens: null,
        cache_write_tokens: null,
      },
      'anthropic'
    );
    assert.equal(nullFields.hasCacheData, false);

    const explicitZeroRead = computeCacheBreakdown(
      {
        input_tokens: 1000,
        output_tokens: 100,
        total_tokens: 1100,
        cache_read_tokens: 0,
      },
      'openai'
    );
    assert.equal(explicitZeroRead.hasCacheData, true);
    assert.equal(explicitZeroRead.cacheReadTokens, 0);
    assert.equal(explicitZeroRead.uncachedInputTokens, 1000);
    assert.equal(explicitZeroRead.cacheHitRate, 0);

    const explicitZeroWrite = computeCacheBreakdown(
      {
        input_tokens: 1000,
        output_tokens: 100,
        total_tokens: 1100,
        cache_write_tokens: 0,
      },
      'anthropic'
    );
    assert.equal(explicitZeroWrite.hasCacheData, true);
  });

  it('treats Anthropic cache read and write tokens as additive to input_tokens', () => {
    const result = computeCacheBreakdown(
      {
        input_tokens: 100,
        output_tokens: 25,
        total_tokens: 175,
        cache_read_tokens: 300,
        cache_write_tokens: 100,
      },
      'anthropic'
    );

    assert.equal(result.hasCacheData, true);
    assert.equal(result.uncachedInputTokens, 100);
    assert.equal(result.cacheReadTokens, 300);
    assert.equal(result.cacheWriteTokens, 100);
    assert.equal(result.totalPromptTokens, 500);
    assert.equal(result.cacheHitRate, 60);
  });

  it('treats OpenAI and Gemini input_tokens as inclusive of cached tokens', () => {
    const openaiResult = computeCacheBreakdown(
      {
        input_tokens: 1000,
        output_tokens: 50,
        total_tokens: 1050,
        cache_read_tokens: 800,
      },
      'openai'
    );
    assert.equal(openaiResult.hasCacheData, true);
    assert.equal(openaiResult.totalPromptTokens, 1000);
    assert.equal(openaiResult.cacheReadTokens, 800);
    assert.equal(openaiResult.cacheWriteTokens, 0);
    assert.equal(openaiResult.uncachedInputTokens, 200);
    assert.equal(openaiResult.cacheHitRate, 80);

    const geminiResult = computeCacheBreakdown(
      {
        input_tokens: 16314,
        output_tokens: 488,
        total_tokens: 16802,
        cache_read_tokens: 13760,
      },
      'gemini'
    );
    assert.equal(geminiResult.hasCacheData, true);
    assert.equal(geminiResult.totalPromptTokens, 16314);
    assert.equal(geminiResult.uncachedInputTokens, 2554);
    assert.ok(geminiResult.cacheHitRate > 84.3 && geminiResult.cacheHitRate < 84.4);
  });

  it('handles vLLM prompt_tokens_details.created_cache_tokens shape', () => {
    const result = computeCacheBreakdown(
      {
        input_tokens: 17126,
        output_tokens: 16480,
        total_tokens: 33606,
        cache_read_tokens: 0,
        cache_write_tokens: 16640,
      },
      'openai'
    );

    assert.equal(result.hasCacheData, true);
    assert.equal(result.totalPromptTokens, 17126);
    assert.equal(result.cacheReadTokens, 0);
    assert.equal(result.cacheWriteTokens, 16640);
    assert.equal(result.uncachedInputTokens, 486);
    assert.equal(result.cacheHitRate, 0);
  });

  it('keeps uncached tokens non-negative and hit rate bounded to 0-100%', () => {
    const overflow = computeCacheBreakdown(
      {
        input_tokens: 500,
        output_tokens: 10,
        total_tokens: 510,
        cache_read_tokens: 600,
        cache_write_tokens: 100,
      },
      'openai'
    );
    assert.equal(overflow.totalPromptTokens, 700);
    assert.equal(overflow.uncachedInputTokens, 0);
    assert.ok(overflow.cacheHitRate >= 0 && overflow.cacheHitRate <= 100);

    const allCached = computeCacheBreakdown(
      {
        input_tokens: 0,
        output_tokens: 10,
        total_tokens: 510,
        cache_read_tokens: 500,
      },
      'anthropic'
    );
    assert.equal(allCached.totalPromptTokens, 500);
    assert.equal(allCached.cacheHitRate, 100);

    const zeroPrompt = computeCacheBreakdown(
      {
        input_tokens: 0,
        output_tokens: 0,
        total_tokens: 0,
        cache_read_tokens: 0,
      },
      'openai'
    );
    assert.equal(zeroPrompt.totalPromptTokens, 0);
    assert.equal(zeroPrompt.cacheHitRate, 0);

    const negativeValues = computeCacheBreakdown(
      {
        input_tokens: -10,
        output_tokens: 0,
        total_tokens: 0,
        cache_read_tokens: -5,
        cache_write_tokens: -2,
      },
      'anthropic'
    );
    assert.equal(negativeValues.uncachedInputTokens, 0);
    assert.equal(negativeValues.cacheReadTokens, 0);
    assert.equal(negativeValues.cacheWriteTokens, 0);
    assert.equal(negativeValues.totalPromptTokens, 0);
    assert.equal(negativeValues.cacheHitRate, 0);
  });
});
