import type { RunResult, TaskOutcomeName } from '../shared/api';
import type { Progress } from './progress';

/** How one task ended. `ungraded` is a task that ended with neither a grade nor a failure. */
export type Tile = 'correct' | 'wrong' | 'skipped' | 'failed' | 'ungraded';

export const TILE_ORDER: readonly Tile[] = ['correct', 'wrong', 'skipped', 'failed', 'ungraded'];

/** Past this many tasks, tiles are too small to read, and a bar in segments takes their place. */
export const MAX_TILES = 150;

/** Columns that fill the width with even rows: one row of up to 24, then rows of up to 30. */
export const tileColumns = (tasks: number): number =>
  tasks <= 24 ? tasks : Math.ceil(tasks / Math.ceil(tasks / 30));

export type TileCounts = Record<Tile, number>;

export function countsOf(p: Progress): TileCounts {
  const skipped = p.notAttempted ?? 0;
  return {
    correct: p.correct,
    wrong: p.incorrect,
    skipped,
    failed: p.errors,
    ungraded: Math.max(0, p.done - p.correct - p.incorrect - skipped - p.errors),
  };
}

/**
 * The tiles after an event. Events carry totals, not which task ended, so each new end is put after the last tile. A
 * total that went down is a task run again: its tile, the latest of that kind, changes where it is.
 */
export function nextTiles(before: readonly Tile[], counts: TileCounts): Tile[] {
  const spare = { ...counts };
  const tiles: (Tile | null)[] = before.map((tile) => {
    if (spare[tile] === 0) return null;
    spare[tile] -= 1;
    return tile;
  });
  const missing = TILE_ORDER.flatMap((tile) => Array<Tile>(spare[tile]).fill(tile));
  const placed = tiles.map((tile) => tile ?? missing.shift() ?? null);
  return [...placed.filter((tile) => tile !== null), ...missing];
}

/**
 * A finished run's totals: what the result says. A task that ended with neither a grade nor a failure is in neither
 * its scores nor its errors: its tasks count it, and for a result kept before them, `ran`, how many ended by the run's
 * last event, counts it when the run was watched here.
 */
export function resultCounts(r: RunResult, ran = 0): TileCounts {
  const counts: TileCounts = {
    correct: 0,
    wrong: 0,
    skipped: 0,
    failed: r.errors.length,
    ungraded: 0,
  };
  for (const s of r.scores) {
    if (s.name === 'correct') counts.correct += s.count;
    else if (s.name === 'incorrect') counts.wrong += s.count;
    else if (s.name === 'not_attempted') counts.skipped += s.count;
    else counts.ungraded += s.count;
  }
  counts.ungraded += r.tasks?.filter((t) => t.outcome === 'not_graded').length ?? 0;
  counts.ungraded += Math.max(0, ran - total(counts));
  return counts;
}

const TILE_OF: Record<TaskOutcomeName, Tile> = {
  correct: 'correct',
  incorrect: 'wrong',
  not_attempted: 'skipped',
  error: 'failed',
  not_graded: 'ungraded',
};

/** A finished run's tiles, in the order of its tasks, so it looks the same just finished as read from its log. */
export function resultTiles(r: RunResult, counts: TileCounts): Tile[] {
  if (r.tasks === null || r.tasks.length !== total(counts)) return nextTiles([], counts);
  return r.tasks.map((t) => TILE_OF[t.outcome]);
}

export const total = (counts: TileCounts): number =>
  TILE_ORDER.reduce((sum, tile) => sum + counts[tile], 0);
