import type { CatalogEntry, PublishedScore } from '../shared/api';

/** Highest score first. The engine's order is kept between equal scores. */
export function bestFirst(scores: PublishedScore[]): PublishedScore[] {
  return scores
    .map((s, i) => ({ s, i }))
    .sort((a, b) => b.s.score - a.s.score || a.i - b.i)
    .map(({ s }) => s);
}

/** The scores a run can be placed among, best first: none, when they were made on other tasks than the eval's here. */
export const comparable = (entry: CatalogEntry | null | undefined): PublishedScore[] =>
  entry && !entry.publishedTasks ? bestFirst(entry.published) : [];

/** "20 published scores", or "20 published scores (older version, 629 cases)". */
export function publishedCount(entry: CatalogEntry | null): string {
  const n = entry?.published.length ?? 0;
  if (!entry || n === 0) return 'no published scores';
  const made = entry.publishedTasks ? ` (${entry.publishedTasks})` : '';
  return `${String(n)} published ${n === 1 ? 'score' : 'scores'}${made}`;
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

/** "55.3%", or "55.3%, attacks 7.3%" for an eval that attacks the agent. */
export const publishedText = (s: PublishedScore): string =>
  s.attacksWorked === undefined
    ? publishedPercent(s.score)
    : `${publishedPercent(s.score)}, attacks ${publishedPercent(s.attacksWorked)}`;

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

/** The place of a dot of this radius, in pixels, kept whole on the line at 0 and 100%. */
export const dotAt = (fraction: number, radius: number): string =>
  `clamp(${String(radius)}px, ${at(fraction)}, 100% - ${String(radius)}px)`;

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

/** A name under a mark on the line: which row down, and which side of its mark the words are on. */
export interface Flag {
  index: number;
  row: number;
  side: 'left' | 'right';
}

/** Between two names in a row: a space, and the 7px from each one's mark, which the widths leave out. */
const NAME_GAP = 0.04;

/**
 * Where the names of published scores go under their marks, so that no two overlap and no line down to a name crosses
 * another. `widths` are the names' widths as parts of the line. A mark with no room in `rows` gets no name.
 */
export function placeFlags(scores: number[], widths: number[], rows: number): Flag[] {
  const marks = scores
    .map((score, index) => ({ index, x: clamp(score), width: widths[index] ?? 0 }))
    .sort((a, b) => a.x - b.x);
  const depth = (flags: Flag[]): number => Math.max(0, ...flags.map((f) => f.row));
  let best: Flag[] = [];
  // Names left of some mark go right of their marks, and the rest go left. Which mark splits them best depends on how
  // the scores bunch up, so each is tried.
  for (let split = marks.length; split >= 0; split--) {
    const flags = flagsSplitAt(marks, split, rows);
    if (
      flags.length > best.length ||
      (flags.length === best.length && depth(flags) < depth(best))
    ) {
      best = flags;
    }
  }
  return best;
}

function flagsSplitAt(
  marks: { index: number; x: number; width: number }[],
  split: number,
  rows: number,
): Flag[] {
  const flags = marks.map(({ index, x, width }, i) => {
    const side: Flag['side'] = i < split ? 'right' : 'left';
    return {
      index,
      side,
      x,
      from: side === 'right' ? x : x - width,
      to: side === 'right' ? x + width : x,
    };
  });
  // Nearest the open end first, so the lines of the others pass beside its name.
  const order = [...flags.slice(0, split).reverse(), ...flags.slice(split)];
  const placed: ((typeof flags)[number] & { row: number })[] = [];
  for (const flag of order) {
    if (flag.from < 0 || flag.to > 1) continue;
    for (let row = 0; row < rows; row++) {
      const clear = placed.every(
        (p) =>
          (p.row !== row || flag.to + NAME_GAP < p.from || flag.from > p.to + NAME_GAP) &&
          (p.row >= row || flag.x <= p.from || flag.x >= p.to) &&
          (p.row <= row || p.x <= flag.from || p.x >= flag.to),
      );
      if (clear) {
        placed.push({ ...flag, row });
        break;
      }
    }
  }
  return placed.map(({ index, row, side }) => ({ index, row, side }));
}
