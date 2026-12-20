import type { PublishedScore } from '../shared/api';

/** Highest score first. The engine's order is kept between equal scores. */
export function bestFirst(scores: PublishedScore[]): PublishedScore[] {
  return scores
    .map((s, i) => ({ s, i }))
    .sort((a, b) => b.s.score - a.s.score || a.i - b.i)
    .map(({ s }) => s);
}

/** Marks close enough on the bar to share one place to point at. */
export interface MarkGroup {
  /** The lowest and highest score in it, from 0 to 1. */
  low: number;
  high: number;
  /** Indexes into the best-first list, highest first. */
  members: number[];
}

/**
 * Ticks closer than `gap` of the bar can't each be pointed at, so they are grouped: each tick is still drawn at its
 * own score, and the group is one place to hover that lists them all. A group spans at most `gap`, so a long run of
 * close scores becomes several groups, not one across the bar.
 */
export function groupMarks(sorted: PublishedScore[], gap = 0.03): MarkGroup[] {
  const groups: MarkGroup[] = [];
  // From the lowest score up.
  for (let i = sorted.length - 1; i >= 0; i--) {
    const score = clamp(sorted[i]?.score ?? 0);
    const last = groups.at(-1);
    if (last && score - last.low <= gap) {
      last.high = score;
      last.members.unshift(i);
    } else {
      groups.push({ low: score, high: score, members: [i] });
    }
  }
  return groups.reverse();
}

/**
 * Where a group's place to point at may reach, from 0 to 1: halfway to the groups beside it, so that on a short bar
 * no two overlap. `groups` is highest first, as `groupMarks` gives it.
 */
export function reach(groups: MarkGroup[], index: number): { from: number; to: number } {
  const group = groups[index];
  const below = groups[index + 1];
  const above = groups[index - 1];
  return {
    from: group && below ? (below.high + group.low) / 2 : 0,
    to: group && above ? (group.high + above.low) / 2 : 1,
  };
}

export const clamp = (n: number): number => Math.min(1, Math.max(0, n));

/** A published score as a percent, to a tenth where it has one: 0.6%, 55.3%, 75%. */
export function publishedPercent(score: number): string {
  const tenths = Math.round(clamp(score) * 1000);
  return `${String(tenths / 10)}%`;
}

/** "Read Dec 20, 2026", from the engine's YYYY-MM-DD. */
export function readOnText(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  if (Number.isNaN(d.getTime())) return `Read ${day}`;
  const shown = d.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    timeZone: 'UTC',
  });
  return `Read ${shown}`;
}

/** The host a source link goes to, to say where it opens. */
export function sourceHost(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

/** A place on a line from 0 to 100%. */
export const at = (fraction: number): string => `${String(clamp(fraction) * 100)}%`;

export const band = ([low, high]: [number, number]): { left: string; width: string } => ({
  left: at(low),
  width: at(high - low),
});

/** Where a score goes in a best-first list: before the first that isn't above it. */
export function placeAmong(sorted: PublishedScore[], score: number): number {
  const below = sorted.findIndex((s) => s.score <= score);
  return below === -1 ? sorted.length : below;
}

/** How many of the scores are inside a range. */
export const countWithin = (scores: PublishedScore[], [low, high]: [number, number]): number =>
  scores.filter((s) => s.score >= low && s.score <= high).length;
