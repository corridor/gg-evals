// The parts of a popover list that don't need a page: which row a key moves to, what a search leaves, and where the
// popover goes.

/** The row a key moves to, or null for a key that doesn't move. -1 is no row. */
/** The row a list marks as active: the one with that value, or the first when it is gone. */
export const activeIndex = (values: string[], value: string | null): number =>
  Math.max(0, value === null ? 0 : values.indexOf(value));

export function moveActive(key: string, active: number, count: number): number | null {
  if (count === 0) return null;
  switch (key) {
    case 'ArrowDown':
      return active >= count - 1 ? 0 : active + 1;
    case 'ArrowUp':
      return active <= 0 ? count - 1 : active - 1;
    case 'Home':
      return 0;
    case 'End':
      return count - 1;
    default:
      return null;
  }
}

export const wordsOf = (query: string): string[] =>
  query.toLowerCase().split(/\s+/).filter(Boolean);

/** Whether every word of the search is in the text. */
export function matches(text: string, query: string): boolean {
  const hay = text.toLowerCase();
  return wordsOf(query).every((w) => hay.includes(w));
}

export interface Box {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

export interface Place {
  side: 'below' | 'above';
  left: number;
  /** From the top of the window when below, from its bottom when above, so it grows away from its button. */
  offset: number;
  maxHeight: number;
}

/**
 * Where a popover goes: under its button, or above when it doesn't fit under and there is more room there. It is never
 * taller than the room, so it scrolls, and never past the window's sides.
 */
export function placePopover(
  anchor: Box,
  size: { width: number; height: number },
  window: { width: number; height: number },
  gap = 6,
  margin = 10,
): Place {
  const below = window.height - anchor.bottom - gap - margin;
  const above = anchor.top - gap - margin;
  const side = size.height <= below || below >= above ? 'below' : 'above';
  const left = Math.max(margin, Math.min(anchor.left, window.width - margin - size.width));
  return side === 'below'
    ? { side, left, offset: anchor.bottom + gap, maxHeight: Math.max(0, below) }
    : { side, left, offset: window.height - anchor.top + gap, maxHeight: Math.max(0, above) };
}
