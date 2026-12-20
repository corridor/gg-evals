import type { CatalogEntry, FoundAgent, RunResult } from '../shared/api';
import { percent, share, shortDate } from './format';

const formatCount = (n: number): string => n.toLocaleString('en-US');

/** Every run of one agent on one eval, newest first. */
export interface Pair {
  agent: string;
  evalId: string;
  runs: RunResult[];
}

export const pairKey = (agent: string, evalId: string): string => JSON.stringify([agent, evalId]);

/** The runs by agent and eval, each newest first, and the pairs in the order of their newest runs. */
export function pairsOf(results: RunResult[]): Pair[] {
  const byKey = new Map<string, Pair>();
  const newestFirst = [...results].sort((a, b) => time(b) - time(a));
  for (const r of newestFirst) {
    const k = pairKey(r.agent, r.evalId);
    const pair = byKey.get(k) ?? { agent: r.agent, evalId: r.evalId, runs: [] };
    pair.runs.push(r);
    byKey.set(k, pair);
  }
  return [...byKey.values()];
}

const time = (r: RunResult): number => Date.parse(r.when) || 0;

export const overlaps = (a: [number, number], b: [number, number]): boolean =>
  a[0] <= b[1] && b[0] <= a[1];

/**
 * How `newer` compares with `older`: up or down only when their likely ranges don't overlap, since overlapping ones
 * can't tell the two apart. Null when either has no score.
 */
export function movement(newer: RunResult, older: RunResult): 'up' | 'down' | 'noise' | null {
  if (!newer.likely || !older.likely) return null;
  if (overlaps(newer.likely, older.likely)) return 'noise';
  return newer.likely[0] > older.likely[1] ? 'up' : 'down';
}

/** "up 25 points from 40% on Dec 16", or "within the noise of 40% on Dec 16" when the ranges overlap. */
export function changeText(newer: RunResult, older: RunResult): string | null {
  const moved = movement(newer, older);
  const now = share(newer);
  const before = share(older);
  if (moved === null || now === null || before === null) return null;
  const then = `${percent(before)} on ${shortDate(older.when)}`;
  if (moved === 'noise') return `within the noise of ${then}`;
  // From the percents shown, so that 67% after 33% reads "up 34 points".
  const points = Math.abs(Number.parseInt(percent(now), 10) - Number.parseInt(percent(before), 10));
  return `${moved} ${String(points)} ${points === 1 ? 'point' : 'points'} from ${then}`;
}

/** Why a run has no score, in a sentence: every task failed, with the first failure, or nothing was graded. */
export function noScoreText(r: RunResult): string {
  const n = r.errors.length;
  if (n === 0) return 'No task was graded, so there is no score.';
  const all = n === 1 ? 'The one task failed' : `All ${formatCount(n)} tasks failed`;
  return `${all}, so there is no score. The first said: ${firstLine(r.errors[0] ?? '')}`;
}

/** A short reason for a list: "all 3 tasks failed". */
export function noScoreShort(r: RunResult): string {
  const n = r.errors.length;
  if (n === 0) return 'nothing graded';
  return n === 1 ? 'its one task failed' : `all ${formatCount(n)} tasks failed`;
}

const firstLine = (text: string): string => {
  const line = text.split('\n')[0]?.trim() ?? '';
  return line.length > 160 ? `${line.slice(0, 159)}…` : line;
};

/** What two runs side by side are called: their agents when they differ, else their dates. */
export function namesOf(a: RunResult, b: RunResult): [string, string] {
  if (a.agent !== b.agent) return [a.agent, b.agent];
  const [da, db] = [shortDate(a.when), shortDate(b.when)];
  if (da !== db) return [`the ${da} run`, `the ${db} run`];
  return time(a) >= time(b)
    ? ['the newer run', 'the older run']
    : ['the older run', 'the newer run'];
}

/** What two runs side by side say, in one plain sentence. */
export function comparisonText(a: RunResult, b: RunResult): string {
  const [na, nb] = namesOf(a, b);
  if (!a.likely || !b.likely) {
    if (!a.likely && !b.likely)
      return 'Neither run has a score, so there is nothing to compare yet.';
    return `${cap(a.likely ? nb : na)} has no score, so there is nothing to compare yet.`;
  }
  if (overlaps(a.likely, b.likely)) {
    return `The ranges overlap, so these runs can't tell ${na} and ${nb} apart. More tasks would narrow both.`;
  }
  const [high, low] = a.likely[0] > b.likely[1] ? [na, nb] : [nb, na];
  const sameAgent = a.agent === b.agent;
  return sameAgent
    ? `The ranges don't overlap, so the difference is likely real: ${high} did better than ${low}.`
    : `The ranges don't overlap, so ${high} likely does better than ${low} on the whole eval.`;
}

const cap = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1);

export type Ability = 'yes' | 'no' | 'maybe';

export interface CanRun {
  kind: string;
  ability: Ability;
  /** Why, in a few words. */
  why: string;
}

const KINDS = ['question', 'tools', 'container'] as const;

/**
 * What kinds of eval an agent can run, from what the app knows: its type, its runs, and the catalog. Whether a Python
 * or LangGraph agent has `with_tools` isn't in what the engine lists, so a tools eval it hasn't run is a maybe.
 */
export function canRun(agent: FoundAgent, runs: RunResult[], catalog: CatalogEntry[]): CanRun[] {
  const kindOf = (evalId: string) => catalog.find((e) => e.id === evalId)?.kind;
  const ran = (kind: string) =>
    runs.some((r) => r.agent === agent.name && r.graded > 0 && kindOf(r.evalId) === kind);
  return KINDS.map((kind): CanRun => {
    const evals = catalog.filter((e) => e.kind === kind);
    if (evals.length > 0 && evals.every((e) => e.cantRun !== null)) {
      return { kind, ability: 'no', why: "gg-eval can't run these yet" };
    }
    if (kind === 'question') return { kind, ability: 'yes', why: 'any agent can answer' };
    if (ran(kind)) return { kind, ability: 'yes', why: 'it has run one' };
    if (kind === 'tools') {
      if (agent.type === 'claude-code') {
        return { kind, ability: 'no', why: "Claude Code can't be given an eval's tools" };
      }
      return { kind, ability: 'maybe', why: 'needs with_tools in gg-eval.yaml' };
    }
    return { kind, ability: 'maybe', why: 'not tried yet' };
  });
}

const FRAMEWORKS: Record<string, string> = {
  langgraph: 'LangGraph',
  python: 'Python',
  'claude-code': 'Claude Code',
};

export const frameworkName = (type: string): string => FRAMEWORKS[type] ?? type;

/**
 * What a run is compared with first: the run before it of the same agent, or else the newest of another agent on the
 * same eval. Null when there is neither.
 */
export function partnerOf(saved: RunResult[], log: string): string | null {
  const run = saved.find((r) => r.log === log);
  if (!run) return null;
  const same = saved.filter((r) => r.evalId === run.evalId && r.log !== log);
  const older = same
    .filter((r) => r.agent === run.agent && Date.parse(r.when) < Date.parse(run.when))
    .sort((a, b) => Date.parse(b.when) - Date.parse(a.when))[0];
  const other = same
    .filter((r) => r.agent !== run.agent)
    .sort((a, b) => Date.parse(b.when) - Date.parse(a.when))[0];
  return (older ?? other ?? same[0])?.log ?? null;
}
