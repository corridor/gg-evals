import type { CatalogEntry, RunResult, TaskCount } from '../shared/api';
import { matches } from './popover-list';

export type EvalSort = 'catalog' | 'name' | 'short' | 'published';

export interface EvalFilter {
  query: string;
  kind: string | null;
  runnable: boolean;
  sort: EvalSort;
}

const KIND_NAMES: Record<string, string> = {
  question: 'Questions',
  tools: 'Tool use',
  container: 'In a container',
};

export const kindName = (kind: string): string => KIND_NAMES[kind] ?? kind;

const textOf = (e: CatalogEntry): string =>
  [e.id, e.title, e.description, kindName(e.kind), ...e.tags, ...e.needs, ...e.licenses].join(' ');

export function searchEvals(entries: CatalogEntry[], query: string): CatalogEntry[] {
  return entries.filter((e) => matches(textOf(e), query));
}

const compare: Record<EvalSort, (a: CatalogEntry, b: CatalogEntry) => number> = {
  catalog: () => 0,
  name: (a, b) => a.title.localeCompare(b.title),
  short: (a, b) => a.tasks - b.tasks,
  published: (a, b) => b.published.length - a.published.length,
};

/** Ones that can run come first in every order. */
export function listEvals(entries: CatalogEntry[], filter: EvalFilter): CatalogEntry[] {
  return searchEvals(entries, filter.query)
    .filter((e) => filter.kind === null || e.kind === filter.kind)
    .filter((e) => !filter.runnable || e.cantRun === null)
    .sort(
      (a, b) =>
        Number(a.cantRun !== null) - Number(b.cantRun !== null) || compare[filter.sort](a, b),
    );
}

/** Each kind and how many evals it would show with the rest of the filter as it is, in the catalog's order. */
export function kindCounts(
  entries: CatalogEntry[],
  filter: EvalFilter,
): { kind: string; count: number }[] {
  const shown = listEvals(entries, { ...filter, kind: null });
  return [...new Set(entries.map((e) => e.kind))].map((kind) => ({
    kind,
    count: shown.filter((e) => e.kind === kind).length,
  }));
}

/** The task counts offered for an eval: the usual ones that are fewer than all of them. */
export const taskSteps = (tasks: number | null): number[] =>
  [5, 20, 100].filter((n) => tasks === null || n < tasks);

/** The next size up from a run, or null after all of them. */
export function moreTasks(ran: number, tasks: number): TaskCount | null {
  if (ran >= tasks) return null;
  return taskSteps(tasks).find((n) => n > ran) ?? 'all';
}

/**
 * How far from the score shown the whole eval's could be, in points either way, from this many tasks. The engine's 95%
 * range, at its widest: a score near half.
 */
export function pointsEitherWay(n: number): number {
  const z = 1.96;
  const half = (z * Math.sqrt(0.25 / n + (z * z) / (4 * n * n))) / (1 + (z * z) / n);
  return Math.round(half * 100);
}

export interface TokenEstimate {
  perTask: number;
  /** Whether the run it is worked out from counted the agent's own tokens. */
  withAgent: boolean;
}

/** Tokens for each task, from the newest run of the eval on the agent that says what the whole eval would take. */
export function tokensPerTask(
  results: RunResult[],
  evalId: string,
  agent: string | null,
): TokenEstimate | null {
  const run = results.find(
    (r) =>
      r.evalId === evalId &&
      r.agent === agent &&
      r.fullRunTokens !== null &&
      r.fullRunTokens > 0 &&
      r.evalTasks > 0,
  );
  return run?.fullRunTokens
    ? { perTask: run.fullRunTokens / run.evalTasks, withAgent: run.agentTokens !== null }
    : null;
}

/** Two figures, as an estimate deserves: 210K, 4.8M. */
export function roughTokens(n: number): string {
  return new Intl.NumberFormat('en-US', {
    notation: 'compact',
    maximumSignificantDigits: 2,
  }).format(n);
}
