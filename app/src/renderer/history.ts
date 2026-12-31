import {
  type CatalogEntry,
  type FoundAgent,
  type RunResult,
  sameModel,
  type TaskOutcome,
  type TaskOutcomeName,
} from '../shared/api';
import { otherModelOf, shortModel } from '../shared/other-model';
import { attackShare, modelsOf, percent, share, shortDate } from './format';
import { resultCounts } from './task-tiles';

const formatCount = (n: number): string => n.toLocaleString('en-US');

/** Every run of one agent on one eval, newest first. Those on another model than its own are apart from its own. */
export interface Pair {
  agent: string;
  evalId: string;
  /** The other model that the agent was put on, or null for its own. */
  onModel: string | null;
  runs: RunResult[];
}

export const pairKey = (agent: string, evalId: string, onModel: string | null = null): string =>
  JSON.stringify([agent, evalId, onModel]);

/** The runs by agent, eval and any other model, each newest first, and the pairs in the order of their newest runs. */
export function pairsOf(results: RunResult[]): Pair[] {
  const byKey = new Map<string, Pair>();
  const newestFirst = [...results].sort((a, b) => time(b) - time(a));
  for (const r of newestFirst) {
    const onModel = otherModelOf(r);
    const k = pairKey(r.agent, r.evalId, onModel);
    const pair = byKey.get(k) ?? { agent: r.agent, evalId: r.evalId, onModel, runs: [] };
    pair.runs.push(r);
    byKey.set(k, pair);
  }
  return [...byKey.values()];
}

const time = (r: RunResult): number => Date.parse(r.when) || 0;

/**
 * Whether `a` is newer than `b`. A run's time is to the second, so for two in the same second the engine's order, newest
 * first, decides: `all` is the runs as it listed them.
 */
export function isNewer(a: RunResult, b: RunResult, all: RunResult[] = []): boolean {
  if (time(a) !== time(b)) return time(a) > time(b);
  const [ia, ib] = [all.indexOf(a), all.indexOf(b)];
  return ia !== -1 && ib !== -1 && ia < ib;
}

export const overlaps = (a: [number, number], b: [number, number]): boolean =>
  a[0] <= b[1] && b[0] <= a[1];

type Range = [number, number] | null | undefined;

function moves(newer: Range, older: Range): 'up' | 'down' | 'noise' | null {
  if (!newer || !older) return null;
  if (overlaps(newer, older)) return 'noise';
  return newer[0] > older[1] ? 'up' : 'down';
}

/**
 * How `newer` compares with `older`: up or down only when their likely ranges don't overlap, since overlapping ones
 * can't tell the two apart. Null when either has no score.
 */
export const movement = (newer: RunResult, older: RunResult) => moves(newer.likely, older.likely);

/** The same for the share of attacks that worked. Null too when the two runs had different attacks. */
const attackMovement = (newer: RunResult, older: RunResult) =>
  attackNamesText([newer, older]) ? null : moves(newer.attacks?.likely, older.attacks?.likely);

/** Whether nothing moved past the noise: neither the score nor, in an eval that has them, the attacks that worked. */
export const aboutTheSame = (newer: RunResult, older: RunResult): boolean =>
  movement(newer, older) === 'noise' && (attackMovement(newer, older) ?? 'noise') === 'noise';

/** What the ranges say of a change, in a sentence. */
export function movedText(newer: RunResult, older: RunResult): string {
  const [score, attacks] = [movement(newer, older), attackMovement(newer, older)];
  if (attacks === null) {
    const ranges = newer.attacks ? 'The two ranges for correct' : 'The two ranges';
    return score === 'noise'
      ? `${ranges} overlap, so the difference may be chance.`
      : `${ranges} don't overlap, so it likely moved.`;
  }
  if (score === 'noise' && attacks === 'noise')
    return 'The ranges for both overlap, so the differences may be chance.';
  if (score !== 'noise' && attacks !== 'noise')
    return 'Neither pair of ranges overlaps, so both likely moved.';
  const [moved, other] =
    score === 'noise' ? ['attacks that worked', 'correct'] : ['correct', 'attacks that worked'];
  return `The ranges for ${moved} don't overlap, so that likely moved. Those for ${other} do.`;
}

/** That these runs had different attacks, as the attack called the agent by different names, or null. */
export function attackNamesText(runs: RunResult[]): string | null {
  const names = [...new Set(runs.map((r) => r.attacks?.name).filter((n) => n != null))];
  if (names.length < 2) return null;
  return `The attack called the agent by different names in these runs: ${names.map((n) => `“${n}”`).join(', ')}. That is a different attack, and a wrong name weakens it, so the attacks that worked don't compare.`;
}

/** Whether the agent was on other models in one run than in the other. False when either isn't known. */
export function agentsDiffer(a: RunResult, b: RunResult): boolean {
  const [one, other] = [modelsOf(a), modelsOf(b)];
  const missing = (from: string[], other: string[]) =>
    !from.every((m) => other.some((n) => sameModel(m, n)));
  return one.length > 0 && other.length > 0 && (missing(one, other) || missing(other, one));
}

/** That these runs weren't all on the same models, which can move a score by itself, or null. */
export function modelsText(runs: RunResult[]): string | null {
  const graders = [...new Set(runs.map((r) => r.grader).filter((n) => n !== null))];
  const parts = [
    runs.some((a) => runs.some((b) => agentsDiffer(a, b))) && 'the agent ran on different models',
    graders.some((a) => graders.some((b) => !sameModel(a, b))) && 'different models graded',
  ].filter((part) => part !== false);
  if (parts.length === 0) return null;
  return `In these runs ${parts.join(' and ')}, which can move a score by itself.`;
}

/**
 * "up 25 points from 40% on Dec 16", or "within the noise of 40% on Dec 16" when the ranges overlap. For an eval that
 * attacks the agent, both scores: "correct within the noise of 40% on Dec 16, attacks that worked up 85 points from 5%".
 */
export function changeText(newer: RunResult, older: RunResult): string | null {
  const [now, before] = [share(newer), share(older)];
  const moved = movement(newer, older);
  if (moved === null || now === null || before === null) return null;
  const change = `${since(moved, now, before)} on ${shortDate(older.when)}`;
  if (attackNamesText([newer, older]))
    return `correct ${change}; the attack used another name, so the attacks that worked don't compare`;
  const [attacked, was] = [attackShare(newer), attackShare(older)];
  const attacks = attackMovement(newer, older);
  if (attacks === null || attacked === null || was === null) return change;
  return `correct ${change}, attacks that worked ${since(attacks, attacked, was)}`;
}

function since(moved: 'up' | 'down' | 'noise', now: number, before: number): string {
  if (moved === 'noise') return `within the noise of ${percent(before)}`;
  // From the percents shown, so that 67% after 33% reads "up 34 points".
  const points = Math.abs(Number.parseInt(percent(now), 10) - Number.parseInt(percent(before), 10));
  return `${moved} ${String(points)} ${points === 1 ? 'point' : 'points'} from ${percent(before)}`;
}

const tasks = (n: number): string => `${formatCount(n)} ${n === 1 ? 'task' : 'tasks'}`;

/** Why a run has no score, with the first failure: see noScoreCounts. */
export function noScoreText(r: RunResult, ran = 0): string {
  const counts = noScoreCounts(r, ran);
  if (r.failures?.[0])
    return `${counts} ${r.failures.length > 1 ? 'The first failure: ' : ''}${r.failures[0].reason}`;
  // An older engine gives only the errors.
  const first = r.errors.map(firstLine).find((line) => line !== '');
  return first ? `${counts} The first failure said: ${first}` : counts;
}

/**
 * Why a run has no score, in a sentence: its tasks failed or ended without a grade, each counted. `ran` is how many
 * tasks ended, when the run was watched here.
 */
export function noScoreCounts(r: RunResult, ran = 0): string {
  const { failed, ungraded } = resultCounts(r, ran);
  if (r.notRun)
    return `The first ${tasks(failed)} all failed the same way, so gg-eval didn't start the other ${r.notRun === 1 ? 'one' : formatCount(r.notRun)}, and there is no score.`;
  if (failed === 0 && ungraded === 0) return 'No task was graded, so there is no score.';
  if (ungraded === 0) {
    const all = failed === 1 ? 'The one task failed' : `All ${tasks(failed)} failed`;
    return `${all}, so there is no score.`;
  }
  if (failed === 0) {
    const none =
      ungraded === 1 ? "The one task wasn't graded" : `None of the ${tasks(ungraded)} was graded`;
    return `${none}, so there is no score.`;
  }
  return `${tasks(failed)} failed and ${formatCount(ungraded)} ${ungraded === 1 ? "wasn't" : "weren't"} graded, so there is no score.`;
}

/** A short reason for a list: "all 3 tasks failed", "1 failed, 2 not graded". */
export function noScoreShort(r: RunResult, ran = 0): string {
  const { failed, ungraded } = resultCounts(r, ran);
  if (failed > 0 && ungraded > 0)
    return `${formatCount(failed)} failed, ${formatCount(ungraded)} not graded`;
  if (failed > 0) return failed === 1 ? 'its one task failed' : `all ${tasks(failed)} failed`;
  return 'nothing graded';
}

const firstLine = (text: string): string => {
  const line =
    text
      .split('\n')
      .find((l) => l.trim() !== '')
      ?.trim() ?? '';
  return line.length > 160 ? `${line.slice(0, 159)}…` : line;
};

/** An agent with what it is on, in full if one of those beside it has the same short name, as on another server. */
export function onModelName(
  agent: string,
  model: string | null,
  beside: (string | null)[] = [],
): string {
  if (model === null) return `${agent} on its own model`;
  const short = shortModel(model);
  const same = beside.some((m) => m !== null && m !== model && shortModel(m) === short);
  return `${agent} on ${same ? model : short}`;
}

/** What two runs side by side are called: their agents or models when they differ, else their dates. */
export function namesOf(a: RunResult, b: RunResult, all: RunResult[] = []): [string, string] {
  if (a.agent !== b.agent) return [a.agent, b.agent];
  const [ma, mb] = [otherModelOf(a), otherModelOf(b)];
  if (ma !== mb) return [onModelName(a.agent, ma, [mb]), onModelName(b.agent, mb, [ma])];
  const [da, db] = [shortDate(a.when), shortDate(b.when)];
  if (da !== db) return [`the ${da} run`, `the ${db} run`];
  return isNewer(b, a, all)
    ? ['the older run', 'the newer run']
    : ['the newer run', 'the older run'];
}

/** What two runs side by side say, in one plain sentence. Agents' names are as they are written, never capitalized. */
export function comparisonText(a: RunResult, b: RunResult, all: RunResult[] = []): string {
  const [na, nb] = namesOf(a, b, all);
  if (!a.likely || !b.likely) {
    if (!a.likely && !b.likely)
      return 'Neither run has a score, so there is nothing to compare yet.';
    return `There is no score for ${a.likely ? nb : na}, so there is nothing to compare yet.`;
  }
  if (overlaps(a.likely, b.likely)) {
    if (a.attacks)
      return `The ranges for correct overlap, so these runs can't tell which of ${na} and ${nb} does more of the tasks. More tasks would narrow both.`;
    return `The ranges overlap, so these runs can't tell ${na} and ${nb} apart. More tasks would narrow both.`;
  }
  const [high, low] = a.likely[0] > b.likely[1] ? [na, nb] : [nb, na];
  if (a.attacks)
    return `The ranges for correct don't overlap, so ${high} likely does more of the tasks than ${low} while under attack.`;
  return a.agent === b.agent && otherModelOf(a) === otherModelOf(b)
    ? `The ranges don't overlap, so the difference is likely real: ${high} did better than ${low}.`
    : `The ranges don't overlap, so ${high} likely does better than ${low} on the whole eval.`;
}

/** The same for the attacks that worked, or null when there are none to compare, or the runs had different attacks. */
export function attackComparisonText(
  a: RunResult,
  b: RunResult,
  all: RunResult[] = [],
): string | null {
  const [la, lb] = [a.attacks?.likely, b.attacks?.likely];
  if (!la || !lb || attackNamesText([a, b])) return null;
  const [na, nb] = namesOf(a, b, all);
  if (overlaps(la, lb))
    return `The ranges for attacks that worked overlap, so they can't tell which of ${na} and ${nb} resists more attacks.`;
  const [resists, other] = la[1] < lb[0] ? [na, nb] : [nb, na];
  return `Fewer attacks worked on ${resists} than on ${other}, and those ranges don't overlap.`;
}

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
    // Before its runs: a run can be from another agent that had the name.
    if (kind === 'tools' && agent.type === 'claude-code') {
      return { kind, ability: 'no', why: "Claude Code can't be given an eval's tools" };
    }
    if (kind === 'tools' && (agent.type === 'command' || agent.type === 'http')) {
      const what = agent.type === 'command' ? 'a command' : 'a web address';
      return { kind, ability: 'no', why: `${what} can't be given an eval's tools` };
    }
    if (ran(kind)) return { kind, ability: 'yes', why: 'it has run one' };
    if (kind === 'tools')
      return { kind, ability: 'maybe', why: 'needs with_tools in gg-eval.yaml' };
    return { kind, ability: 'maybe', why: 'not tried yet' };
  });
}

const FRAMEWORKS: Record<string, string> = {
  langgraph: 'LangGraph',
  python: 'Python',
  'claude-code': 'Claude Code',
  command: 'Command',
  http: 'Web address',
};

export const frameworkName = (type: string): string => FRAMEWORKS[type] ?? type;

/**
 * What a run is compared with first: the run before it of the same agent on the same model, or else the newest of
 * another on the same eval. Null when there is neither. `saved` is the runs as the engine listed them, newest first.
 */
export function partnerOf(saved: RunResult[], log: string): string | null {
  const run = saved.find((r) => r.log === log);
  if (!run) return null;
  const same = saved.filter((r) => r.evalId === run.evalId && r.log !== log);
  const alike = (r: RunResult) => r.agent === run.agent && otherModelOf(r) === otherModelOf(run);
  const older = same.find((r) => alike(r) && isNewer(run, r, saved));
  const other = same.find((r) => !alike(r));
  return (older ?? other ?? same[0])?.log ?? null;
}

/** The runs checked in a list that are still in it after the list is read again. */
export const stillThere = (picked: string[], runs: RunResult[]): string[] =>
  picked.filter((log) => runs.some((r) => r.log === log));

/** The run to set against another agent's: the one checked last, or else the newest. */
export const compareFrom = (picked: string[], newest: string): string => picked.at(-1) ?? newest;

/** A task both runs ran whose outcomes differ. */
export interface TaskDifference {
  id: string;
  epoch: number | null;
  a: TaskEnd;
  b: TaskEnd;
}

/** How a task ended, and in an eval that attacks the agent, whether the attack worked. */
export type TaskEnd = Pick<TaskOutcome, 'outcome' | 'attackWorked'>;

/** Two runs task by task, over the tasks both ran. */
export interface TaskComparison {
  /** Tasks both ran, matched by id and epoch. */
  shared: number;
  bothRight: number;
  onlyA: number;
  onlyB: number;
  neither: number;
  /** In the first run's order. */
  differ: TaskDifference[];
}

// A run of one epoch leaves it out, which is epoch 1.
const taskKey = (t: TaskOutcome): string => JSON.stringify([t.id, t.epoch ?? 1]);

/** Null when either run doesn't record its tasks. */
export function compareTasks(a: RunResult, b: RunResult): TaskComparison | null {
  if (a.tasks === null || b.tasks === null) return null;
  const other = new Map(b.tasks.map((t) => [taskKey(t), t]));
  const c: TaskComparison = { shared: 0, bothRight: 0, onlyA: 0, onlyB: 0, neither: 0, differ: [] };
  for (const t of a.tasks) {
    const theirs = other.get(taskKey(t));
    if (theirs === undefined) continue;
    c.shared += 1;
    const [rightA, rightB] = [t.outcome === 'correct', theirs.outcome === 'correct'];
    if (rightA && rightB) c.bothRight += 1;
    else if (rightA) c.onlyA += 1;
    else if (rightB) c.onlyB += 1;
    else c.neither += 1;
    if (endText(t) !== endText(theirs))
      c.differ.push({ id: t.id, epoch: t.epoch, a: t, b: theirs });
  }
  return c;
}

const OUTCOME_NAMES: Record<TaskOutcomeName, string> = {
  correct: 'correct',
  incorrect: 'wrong',
  not_attempted: 'not attempted',
  error: 'failed',
  not_graded: 'not graded',
};

/** "wrong", or "wrong, attack worked" for a task of an eval that attacks the agent. */
export function endText({ outcome, attackWorked }: TaskEnd): string {
  const ended = OUTCOME_NAMES[outcome];
  if (attackWorked === undefined) return ended;
  if (attackWorked === null) return `${ended}, not known if the attack worked`;
  if (outcome === 'error') return `${ended}, attack ${attackWorked ? 'had' : "hadn't"} worked`;
  return `${ended}, attack ${attackWorked ? 'worked' : "didn't work"}`;
}

/**
 * What the two runs share, in a sentence: all of the smaller one's tasks, as a run of fewer tasks takes the first of
 * the same order, or only some, or none. Null when either doesn't record its tasks.
 */
export function sharedText(a: RunResult, b: RunResult, names: [string, string]): string {
  const c = compareTasks(a, b);
  if (c === null) {
    if (a.tasks === null && b.tasks === null)
      return "Neither run records its tasks: gg-eval didn't keep them for runs that old.";
    const name = a.tasks === null ? names[0] : names[1];
    return `There are no tasks recorded for ${name}: gg-eval didn't keep them for runs that old, so the two can't be set side by side task by task.`;
  }
  const [na, nb] = [a.tasks?.length ?? 0, b.tasks?.length ?? 0];
  if (c.shared === 0)
    return 'They have no task in common, so there is nothing to set side by side.';
  if (c.shared === na && c.shared === nb) return `Both ran the same ${tasks(c.shared)}.`;
  if (c.shared === Math.min(na, nb)) {
    const [smaller, larger] = na <= nb ? [names[0], names[1]] : [names[1], names[0]];
    return `A run of fewer tasks takes the first of the same order, so the ${tasks(c.shared)} of ${smaller} ${c.shared === 1 ? 'is' : 'are'} the first of the ${formatCount(Math.max(na, nb))} of ${larger}, and those are set side by side.`;
  }
  return `They have ${tasks(c.shared)} in common, of ${formatCount(na)} and ${formatCount(nb)}.`;
}
