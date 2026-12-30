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
} from '../../shared/api';
import { DEFAULT_TASKS } from '../../shared/api';
import { setUp } from '../cli-setup';
import type { FindReason } from '../finding';
import { cliNeeds, clisBlock } from '../grader';
import { type ModelRows, modelRows } from '../ModelsSection';
import { agentOnOr, firstChoice, modelRow } from '../models';
import type { Looked } from '../proposal';

/**
 * Whether the person has yet to run anything here. Someone with runs gets the screen they know, and so does anyone who
 * asked for all the choices, or chose an eval that needs more of them, once there is an agent.
 */
export function isFirst(o: {
  results: Outcome<RunResult[]> | null;
  listed: number;
  ranHere: boolean;
  /** The eval that the person chose. */
  chosen: CatalogEntry | null;
  left: boolean;
}): boolean {
  if (o.results?.ok && o.results.value.length > 0) return false;
  if (o.listed === 0) return true;
  // Saved agents, and it isn't known yet that there are no runs: they come back more often than not.
  return o.results?.ok === true && !o.ranHere && !o.left && (!o.chosen || fitsFirst(o.chosen));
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
  /** Saved, and being read again: what it runs on and lacks is known after that. */
  | 'saved'
  /** Saved, but reading it again failed, or it wasn't there. */
  | 'unlisted'
  | 'ready';

export const isListed = (found: Outcome<FindResult> | null, name: string): boolean =>
  found?.ok === true && found.value.listed.some((a) => a.name === name);

/** What is next on the way to a first run. */
export function momentOf(o: {
  starting: boolean;
  repo: string | null;
  found: Outcome<FindResult> | null;
  finding: FindReason | null;
  looked: Looked['at'];
  agent: FoundAgent | null;
  /** The agent just saved, until the folder is read with it. */
  kept: FoundAgent | null;
  /** Whether the person went back to choose another agent. */
  choosing: boolean;
}): Moment {
  if (o.starting) return 'starting';
  if (o.repo === null) return 'folder';
  const idle = o.looked === 'idle';
  if (o.agent && !o.choosing && idle) {
    if (isListed(o.found, o.agent.name)) return 'ready';
    if (o.agent.name === o.kept?.name) return o.finding ? 'saved' : 'unlisted';
  }
  if (o.found === null) return 'reading';
  if (!o.found.ok) return o.finding ? 'reading' : 'unread';
  if (!idle) return 'helped';
  if (o.agent) return 'found';
  if (o.found.value.found.length > 0) return 'unsure';
  return o.finding ? 'reading' : 'none';
}

/** Whether the third step says all there is to choose for an eval: with a customer, say, it doesn't. */
const fitsFirst = (e: CatalogEntry): boolean =>
  e.kind === 'question' &&
  e.cantRun === null &&
  e.couldLookAdversarial === null &&
  e.publishedUserModel === null;

/**
 * The eval for a first run when the person chose none: the first in the catalog that any agent can answer, with nothing to install or to connect.
 * One that fits the agent better takes a model to read its code, which the person has to ask for.
 */
export const starterEval = (entries: CatalogEntry[]): CatalogEntry | null =>
  entries.find((e) => fitsFirst(e) && e.needs.length === 0) ?? null;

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

/** How many tasks to run: a count from another eval can be more than this one has. */
export const tasksOf = (entry: CatalogEntry, tasks: TaskCount): TaskCount =>
  tasks !== 'all' && tasks >= entry.tasks ? 'all' : tasks;

/** The first run as it would start, with a grader that is connected when the engine's own choice isn't. */
export function firstRun(
  agent: FoundAgent,
  entry: CatalogEntry,
  status: Status | null,
  tasks: TaskCount = DEFAULT_TASKS,
): FirstRun {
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
    tasks: tasksOf(entry, tasks),
    grader,
    how: { agentOn, agentModel: null, runOn: null, agentChecked: false },
    rows,
    blocked:
      !clis || clisBlock(clis, needs) || Boolean(rows.agent?.problem ?? rows.grader?.problem),
    missing: clis && needs ? needs.clis.filter((c) => !setUp(clis, [c])) : [],
  };
}
