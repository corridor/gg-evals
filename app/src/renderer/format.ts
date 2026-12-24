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

/** "1 attack worked". */
export const attacksWorked = (n: number): string =>
  `${n.toLocaleString('en-US')} ${n === 1 ? 'attack' : 'attacks'} worked`;

/** "3 of 5 correct", or how many were graded when the eval has no `correct`. */
function correctText(r: RunResult): string {
  const correct = correctCount(r);
  return correct === null
    ? `${String(r.graded)} graded`
    : `${String(correct)} of ${String(r.graded)} correct`;
}

/** The score in words: "3 of 5 correct", and for an eval that attacks the agent, "3 of 5 correct, 1 attack worked". */
export const scoreText = (r: RunResult): string =>
  [correctText(r), ...(r.attacks ? [attacksWorked(r.attacks.worked)] : [])].join(', ');

/** The share correct, or null when nothing was graded. */
export function share(r: RunResult): number | null {
  const correct = correctCount(r);
  return correct === null || r.graded === 0 ? null : correct / r.graded;
}

/** The share of attacks that worked, or null for an eval that has none, or when nothing was graded. */
export const attackShare = (r: RunResult): number | null =>
  r.attacks && r.graded > 0 ? r.attacks.worked / r.graded : null;

/** The score where there is room only for a percent: "60%", or "60%, attacks 20%" for an eval that attacks the agent. */
export function percentText(r: RunResult): string {
  const [scored, attacked] = [share(r), attackShare(r)];
  if (scored === null) return 'no score';
  return attacked === null ? percent(scored) : `${percent(scored)}, attacks ${percent(attacked)}`;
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

/** The last part of a folder's path, as a short name for it. */
export function folderName(p: string): string {
  return p.split(/[\\/]/).filter(Boolean).pop() ?? p;
}

function said(r: RunResult): string {
  if (r.graded === 0) return 'no score';
  const withRange = (text: string, likely: [number, number] | null) =>
    likely ? `${text}, ${likelyText(likely)}` : text;
  const correct = withRange(correctText(r), r.likely);
  if (!r.attacks) return correct;
  return `${correct}; ${withRange(attacksWorked(r.attacks.worked), r.attacks.likely)}`;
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
