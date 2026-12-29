import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import {
  getNextSessionIdAfterRemoval,
  orderSessionIds,
} from '../src/utils/sessionSelection.ts';

describe('orderSessionIds', () => {
  it('keeps oldest-first order when isNewestFirst is false', () => {
    assert.deepEqual(orderSessionIds(['a', 'b', 'c'], false), ['a', 'b', 'c']);
  });

  it('reverses order when isNewestFirst is true without mutating input', () => {
    const input = ['a', 'b', 'c'];
    assert.deepEqual(orderSessionIds(input, true), ['c', 'b', 'a']);
    assert.deepEqual(input, ['a', 'b', 'c']);
  });
});

describe('getNextSessionIdAfterRemoval', () => {
  it('selects the next session when deleting a middle item', () => {
    assert.equal(getNextSessionIdAfterRemoval(['a', 'b', 'c', 'd'], 'b'), 'c');
  });

  it('selects the next session when deleting the first item', () => {
    assert.equal(getNextSessionIdAfterRemoval(['a', 'b', 'c'], 'a'), 'b');
  });

  it('falls back to the previous session when deleting the last item', () => {
    assert.equal(getNextSessionIdAfterRemoval(['a', 'b', 'c'], 'c'), 'b');
  });

  it('returns null when deleting the only remaining session', () => {
    assert.equal(getNextSessionIdAfterRemoval(['a'], 'a'), null);
  });

  it('respects visually reversed order (newest first)', () => {
    const newestFirst = orderSessionIds(['s1', 's2', 's3', 's4'], true); // ['s4', 's3', 's2', 's1']
    assert.equal(getNextSessionIdAfterRemoval(newestFirst, 's3'), 's2');
    assert.equal(getNextSessionIdAfterRemoval(newestFirst, 's1'), 's2');
    assert.equal(getNextSessionIdAfterRemoval(newestFirst, 's4'), 's3');
  });

  it('skips unavailable items when multiple sessions disappear externally', () => {
    assert.equal(
      getNextSessionIdAfterRemoval(['a', 'b', 'c', 'd'], 'b', new Set(['a', 'd'])),
      'd'
    );
    assert.equal(
      getNextSessionIdAfterRemoval(['a', 'b', 'c', 'd'], 'c', new Set(['a', 'b'])),
      'b'
    );
    assert.equal(
      getNextSessionIdAfterRemoval(['a', 'b'], 'a', new Set()),
      null
    );
  });

  it('falls back to first available item when removedId is not in orderedIds', () => {
    assert.equal(getNextSessionIdAfterRemoval(['a', 'b', 'c'], 'missing'), 'a');
  });
});
