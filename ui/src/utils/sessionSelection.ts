/**
 * Return session IDs in the same visual order rendered by the sidebar.
 * The API returns sessions oldest-first; `isNewestFirst` reverses that order.
 */
export function orderSessionIds(sessionIds: string[], isNewestFirst: boolean): string[] {
  return isNewestFirst ? [...sessionIds].reverse() : sessionIds;
}

/**
 * Pick the session ID to select after `removedId` is removed from `orderedIds`.
 *
 * - Prefers the visually next available session (below the removed item).
 * - Falls back to the visually previous available session (above the removed item)
 *   when no following session remains.
 * - Returns `null` when no available sessions remain.
 */
export function getNextSessionIdAfterRemoval(
  orderedIds: string[],
  removedId: string,
  availableIds?: ReadonlySet<string>
): string | null {
  const isAvailable = (id: string) => !availableIds || availableIds.has(id);
  const removedIndex = orderedIds.indexOf(removedId);

  if (removedIndex === -1) {
    return orderedIds.find(isAvailable) ?? null;
  }

  for (let i = removedIndex + 1; i < orderedIds.length; i += 1) {
    if (isAvailable(orderedIds[i])) {
      return orderedIds[i];
    }
  }

  for (let i = removedIndex - 1; i >= 0; i -= 1) {
    if (isAvailable(orderedIds[i])) {
      return orderedIds[i];
    }
  }

  return null;
}
