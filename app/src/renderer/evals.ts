import type { CatalogEntry, RunResult, SuggestResult, TaskCount } from '../shared/api';
import { otherModelOf } from '../shared/other-model';
import { shortDate } from './format';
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
  [
    e.id,
    e.title,
    e.description,
    e.kind,
    kindName(e.kind),
    ...e.tags,
    ...e.needs,
    ...e.licenses,
  ].join(' ');

export function searchEvals(entries: CatalogEntry[], query: string): CatalogEntry[] {
  return entries.filter((e) => matches(textOf(e), query));
}

const compare: Record<EvalSort, (a: CatalogEntry, b: CatalogEntry) => number> = {
  catalog: () => 0,
  name: (a, b) => a.title.localeCompare(b.title),
  short: (a, b) => a.tasks - b.tasks,
  published: (a, b) => b.published.length - a.published.length,
};

const byItself = (e: CatalogEntry): boolean => e.cantRun === null;

/** Ones that gg-eval can run come first in every order. `canRun`: which the person can, with what is connected. */
export function listEvals(
  entries: CatalogEntry[],
  filter: EvalFilter,
  canRun = byItself,
): CatalogEntry[] {
  return searchEvals(entries, filter.query)
    .filter((e) => filter.kind === null || e.kind === filter.kind)
    .filter((e) => !filter.runnable || canRun(e))
    .sort(
      (a, b) =>
        Number(a.cantRun !== null) - Number(b.cantRun !== null) || compare[filter.sort](a, b),
    );
}

/** Each kind and how many evals it would show with the rest of the filter as it is, in the catalog's order. */
export function kindCounts(
  entries: CatalogEntry[],
  filter: EvalFilter,
  canRun = byItself,
): { kind: string; count: number }[] {
  const shown = listEvals(entries, { ...filter, kind: null }, canRun);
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

/** How many tasks a run was asked for, from its result: those that ended, and those that gg-eval didn't start. */
export function askedFor(r: Pick<RunResult, 'evalTasks' | 'notRun'>, ran: number): TaskCount {
  const asked = ran + (r.notRun ?? 0);
  return asked >= r.evalTasks ? 'all' : asked;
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
  /** Whether it counted the customer's, for an eval that has one. */
  withCustomer: boolean;
  /** Whether it is the newest run of the eval on the agent. */
  latest: boolean;
  when: string;
}

const tokensOf = (r: RunResult): number =>
  (r.graderTokens ?? 0) + (r.agentTokens ?? 0) + (r.userTokens ?? 0);

/**
 * Tokens for each task, from the newest run of the eval on the agent with something to go by: as the engine works out
 * what the whole eval would take, the tokens over the tasks graded, from a run with no failed task. Results are newest
 * first.
 */
export function tokensPerTask(
  results: RunResult[],
  evalId: string,
  agent: string | null,
  hasCustomer = false,
  /** The other model that the agent is to be put on, whose runs then count and not its own. */
  onModel: string | null = null,
): TokenEstimate | null {
  const mine = results.filter(
    (r) => r.evalId === evalId && r.agent === agent && otherModelOf(r) === onModel,
  );
  const run = mine.find((r) => r.errors.length === 0 && r.graded > 0 && tokensOf(r) > 0);
  if (!run) return null;
  return {
    perTask: tokensOf(run) / run.graded,
    withAgent: run.agentTokens !== null,
    withCustomer: !hasCustomer || run.userTokens !== null,
    latest: run === mine[0],
    when: run.when,
  };
}

/** Which run the estimate goes by, and what it leaves out. */
export function tokenSource(e: TokenEstimate): string {
  const by = e.latest ? 'by your last run' : `by your run on ${shortDate(e.when)}`;
  const without = [
    ...(e.withAgent ? [] : ["the agent's own"]),
    ...(e.withCustomer ? [] : ["the customer's"]),
  ];
  return without.length ? `${by}, without ${without.join(' or ')}` : `going ${by}`;
}

/** The sizes of run offered for an eval, and how many points either way each leaves the score. */
export function taskOptions(tasks: number | null): { tasks: TaskCount; points: number }[] {
  return [
    ...taskSteps(tasks).map((n) => ({ tasks: n, points: pointsEitherWay(n) })),
    // Unknown until an eval is chosen.
    { tasks: 'all' as const, points: tasks === null ? 0 : pointsEitherWay(tasks) },
  ];
}

/** The eval whose details are open, while it is still in the list. */
export function openEval(
  entries: CatalogEntry[],
  filter: EvalFilter,
  openId: string | null,
  canRun = byItself,
): CatalogEntry | null {
  return listEvals(entries, filter, canRun).find((e) => e.id === openId) ?? null;
}

/** The first sentence, for a row that has room for one. */
export function firstSentence(text: string): string {
  const [first] = new Intl.Segmenter('en', { granularity: 'sentence' }).segment(text.trim());
  return first?.segment.trim() ?? '';
}

export interface EvalRow {
  id: string;
  title: string;
  text: string;
  cantRun: string | null;
  entry: CatalogEntry | null;
}

/**
 * What the eval search lists: the evals suggested for the agent until the person searches, or the ones that can run
 * that match. While suggestions are being asked for, it says so in place of the list.
 */
export function evalRows(
  entries: CatalogEntry[] | null,
  query: string,
  fits: SuggestResult | null,
  asking: boolean,
): { suggesting: boolean; thinking: boolean; rows: EvalRow[] } {
  const suggesting = query.trim() === '' && (asking || fits !== null);
  const rows: EvalRow[] =
    suggesting && fits
      ? fits.suggestions.map((s) => ({
          id: s.evalId,
          title: s.title,
          text: firstSentence(s.reason),
          cantRun: s.cantRun,
          entry: entries?.find((e) => e.id === s.evalId) ?? null,
        }))
      : searchEvals(entries ?? [], query)
          .filter((e) => e.cantRun === null)
          .map((e) => ({ id: e.id, title: e.title, text: e.description, cantRun: null, entry: e }));
  const thinking = suggesting && asking;
  // Nothing shows while it thinks, so there is nothing to pick.
  return { suggesting, thinking, rows: thinking ? [] : rows };
}

/** Two figures, as an estimate deserves: 210K, 4.8M. */
export function roughTokens(n: number): string {
  return new Intl.NumberFormat('en-US', {
    notation: 'compact',
    maximumSignificantDigits: 2,
  }).format(n);
}
