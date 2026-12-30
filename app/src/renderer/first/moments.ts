import type {
  CatalogEntry,
  CliName,
  FindResult,
  FoundAgent,
  Outcome,
  RunHow,
  RunResult,
  Status,
  TaskCount,
  Tried,
} from '../../shared/api';
import { DEFAULT_TASKS } from '../../shared/api';
import { setUp } from '../cli-setup';
import type { FindReason } from '../finding';
import { cliNeeds, clisBlock } from '../grader';
import { type ModelRows, modelRows } from '../ModelsSection';
import { agentOnOr, firstChoice, modelRow } from '../models';
import type { Looked } from '../proposal';

/** A question an agent was asked before its first run, empty for the engine's own, and how that went. */
export interface Asked {
  question: string;
  outcome: Outcome<Tried>;
}

export const answered = (asked: Asked | null): boolean =>
  asked?.outcome.ok === true && asked.outcome.value.answer !== null;

/**
 * Whether the person has yet to run anything here. Someone with runs gets the screen they know, and so does anyone who
 * chose an eval or asked for all the choices.
 */
export function isFirst(o: {
  results: Outcome<RunResult[]> | null;
  listed: number;
  ranHere: boolean;
  evalId: string | null;
  left: boolean;
}): boolean {
  if (o.results?.ok && o.results.value.length > 0) return false;
  if (o.listed === 0) return true;
  // Saved agents, and it isn't known yet that there are no runs: they come back more often than not.
  return o.results?.ok === true && !o.ranHere && o.evalId === null && !o.left;
}

/** The agents that the first run is likely for: those saved, then those that gg-eval is sure of. */
export const likelyAgents = ({ listed, found }: FindResult): FoundAgent[] => [
  ...listed,
  ...found.filter((a) => a.sure !== false),
];

export type Moment =
  | 'starting'
  | 'folder'
  | 'reading'
  | 'unread'
  | 'none'
  | 'unsure'
  | 'helped'
  | 'found'
  | 'ask'
  | 'ready';

/** What is next on the way to a first run. */
export function momentOf(o: {
  starting: boolean;
  repo: string | null;
  found: Outcome<FindResult> | null;
  finding: FindReason | null;
  looked: Looked['at'];
  agent: FoundAgent | null;
  saved: boolean;
  /** Whether the person went back to choose another agent. */
  choosing: boolean;
  /** Whether it answered, or the person went on without. */
  asked: boolean;
}): Moment {
  if (o.starting) return 'starting';
  if (o.repo === null) return 'folder';
  const idle = o.looked === 'idle';
  if (o.agent && o.saved && !o.choosing && idle) return o.asked ? 'ready' : 'ask';
  if (o.found === null) return 'reading';
  if (!o.found.ok) return o.finding ? 'reading' : 'unread';
  if (!idle) return 'helped';
  if (o.agent) return 'found';
  if (o.found.value.found.length > 0) return 'unsure';
  return o.finding ? 'reading' : 'none';
}

export type Step = 'save' | 'ask' | 'run';

/** What is left to do, in order, up to and with `until`. A question that was answered isn't asked again. */
export function stepsLeft(saved: boolean, asked: boolean, until: Step = 'run'): Step[] {
  const left: Step[] = [...(saved ? [] : ['save' as const])];
  if (until !== 'save' && !(asked && until === 'run')) left.push('ask');
  if (until === 'run') left.push('run');
  return left;
}

/**
 * The eval for a first run: the first in the catalog that any agent can answer, with nothing to install or to connect.
 * One that fits the agent better takes a model to read its code, which the person has to ask for.
 */
export const starterEval = (entries: CatalogEntry[]): CatalogEntry | null =>
  entries.find(
    (e) =>
      e.kind === 'question' &&
      e.cantRun === null &&
      e.needs.length === 0 &&
      e.couldLookAdversarial === null &&
      e.publishedUserModel === null,
  ) ?? null;

export interface FirstRun {
  entry: CatalogEntry;
  tasks: TaskCount;
  /** Null for the engine's own choice. */
  grader: string | null;
  how: RunHow;
  rows: ModelRows;
  /** Whether a model has to be connected before it can start, and which CLIs in particular. */
  blocked: boolean;
  missing: CliName[];
}

/** The first run as it would start, with a grader that is connected when the engine's own choice isn't. */
export function firstRun(agent: FoundAgent, entry: CatalogEntry, status: Status | null): FirstRun {
  const agentOn = agent.type === 'claude-code' ? agentOnOr(undefined, null) : null;
  const other =
    status && modelRow('grader', '', status).problem
      ? firstChoice('grader', entry.publishedGrader, status)
      : null;
  const grader = other?.value ?? null;
  const rows = modelRows({
    ...{ entry, agent, agentOn, status, runOn: null },
    ...{ grader: grader ?? '', graderChosen: grader !== null },
    ...{ customer: '', customerChosen: false },
  });
  const needs = cliNeeds(entry, grader, agent.type, agentOn);
  const clis = status?.clis;
  return {
    entry,
    tasks: entry.tasks <= DEFAULT_TASKS ? 'all' : DEFAULT_TASKS,
    grader,
    how: { agentOn, agentModel: null, runOn: null, agentChecked: false },
    rows,
    blocked:
      !clis || clisBlock(clis, needs) || Boolean(rows.agent?.problem ?? rows.grader?.problem),
    missing: clis && needs ? needs.clis.filter((c) => !setUp(clis, [c])) : [],
  };
}
