import type { RunResult } from '../shared/api';

/**
 * A share as a whole percent, the same as the engine's Python `f"{share:.0%}"`: the share times 100, rounded half
 * to even on that number's exact value, so 0.625 is 62%, not Math.round's 63%.
 */
function wholePercent(share: number): number {
  const value = share * 100;
  const below = Math.floor(value);
  const rest = value - below;
  if (rest !== 0.5) return rest < 0.5 ? below : below + 1;
  return below % 2 === 0 ? below : below + 1;
}

export const percent = (share: number): string => `${String(wholePercent(share))}%`;

export const likelyText = ([low, high]: [number, number]): string =>
  `likely ${percent(low)} to ${percent(high)}`;

export function correctCount(r: RunResult): number | null {
  return r.scores.find((s) => s.name === 'correct')?.count ?? null;
}

/** "3 of 5 correct", or how many were graded when the eval has no `correct`. */
export function scoreText(r: RunResult): string {
  const correct = correctCount(r);
  return correct === null
    ? `${String(r.graded)} graded`
    : `${String(correct)} of ${String(r.graded)} correct`;
}

/** "3 of 5", for a score shown large. */
export function shortScore(r: RunResult): string {
  const correct = correctCount(r);
  return correct === null
    ? `${String(r.graded)} graded`
    : `${String(correct)} of ${String(r.graded)}`;
}

/** The share correct, or null when nothing was graded. */
export function share(r: RunResult): number | null {
  const correct = correctCount(r);
  return correct === null || r.graded === 0 ? null : correct / r.graded;
}

function parsed(iso: string): Date | null {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : d;
}

export function shortDate(iso: string): string {
  const d = parsed(iso);
  if (!d) return iso;
  const sameYear = d.getFullYear() === new Date().getFullYear();
  return d.toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    ...(sameYear ? {} : { year: 'numeric' }),
  });
}

export function dateTime(iso: string): string {
  const d = parsed(iso);
  return d ? d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : iso;
}

/** How a run's share correct differs from the run before it, in percentage points. */
export function change(newer: RunResult, older: RunResult): string | null {
  const now = share(newer);
  const before = share(older);
  if (now === null || before === null) return null;
  // From the percents shown, so that 67% after 33% reads "up 34 points".
  const points = wholePercent(now) - wholePercent(before);
  const then = `${percent(before)} on ${shortDate(older.when)}`;
  if (points === 0) return `the same as ${then}`;
  return `${points > 0 ? 'up' : 'down'} ${String(Math.abs(points))} ${Math.abs(points) === 1 ? 'point' : 'points'} from ${then}`;
}

/** The last part of a folder's path, as a short name for it. */
export function folderName(p: string): string {
  return p.split(/[\\/]/).filter(Boolean).pop() ?? p;
}

function said(r: RunResult): string {
  return r.likely ? `${scoreText(r)}, ${likelyText(r.likely)}` : scoreText(r);
}

/** A range bar in words: "3 of 5 correct, likely 23% to 88%", and the run before it when it's drawn too. */
export function rangeLabel(r: RunResult, before?: RunResult): string {
  return before ? `${said(r)}; the run before, ${said(before)}` : said(r);
}

const count = (n: number): string => n.toLocaleString('en-US');

/**
 * "Agent 1,234, grader 5,678", or the customer's tokens in place of the grader's for an eval with a customer. Only
 * what the engine reported: no grader and no customer leaves the agent alone.
 */
export function tokensText(r: RunResult): string {
  const parts = [`Agent ${r.agentTokens === null ? 'not reported' : count(r.agentTokens)}`];
  if (r.userTokens !== null) parts.push(`customer ${count(r.userTokens)}`);
  else if (r.graderTokens !== null) parts.push(`grader ${count(r.graderTokens)}`);
  else if (r.grader !== null) parts.push('grader 0');
  return parts.join(', ');
}
