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
import type { Draft } from '../Composer';
import { setUp } from '../cli-setup';
import type { FindReason } from '../finding';
import { cliNeeds, clisBlock, connectNeeded } from '../grader';
import { type ModelRows, modelRows } from '../ModelsSection';
import { agentOnOr, firstChoice, modelRow } from '../models';
import { afterFinding, type Looked } from '../proposal';

/**
 * Which Run screen to show: the first, until the person has run anything here, or the one with every choice, also for
 * someone who asked for that, or chose an eval that needs more of them, once there is an agent. It waits for the folder's
 * runs to be read, so that neither takes the other's place under the person, and no run does that to the first either.
 */
export function runScreen(o: {
  repo: string | null;
  results: Outcome<RunResult[]> | null;
  listed: number;
  ranHere: boolean;
  /** The eval that the person chose. */
  chosen: CatalogEntry | null;
  every: boolean;
  /** Whether the first is the one that the person is on. */
  up: boolean;
}): 'wait' | 'first' | 'every' {
  if (o.repo !== null && o.results === null) return 'wait';
  const ran = !o.results?.ok || o.results.value.length > 0 || o.ranHere;
  if (!o.up && o.results?.ok && o.results.value.length > 0) return 'every';
  if (o.listed === 0) return 'first';
  const fits = o.chosen === null || fitsFirst(o.chosen);
  return (o.up || !ran) && !o.every && fits ? 'first' : 'every';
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
  /** The folder is read again with the agent saved: what it runs on and lacks is known after that. */
  | 'saved'
  /** That failed. */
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
  looked: Looked;
  /** The agent that the person said it is, by its name, saved or not. */
  chosen: string | null;
  /** The agent it is about: that one, or the likeliest. */
  agent: FoundAgent | null;
  /** Whether the person went back to choose another agent. */
  choosing: boolean;
}): Moment {
  const { found, finding, chosen, agent, choosing } = o;
  if (o.starting) return 'starting';
  if (o.repo === null) return 'folder';
  if (found === null) return 'reading';
  if (chosen !== null && !choosing && isListed(found, chosen)) return 'ready';
  // A look that failed or found nothing is said beside the agents, which are still there to choose from.
  if (afterFinding(o.looked).at !== 'idle') return 'helped';
  if (chosen !== null && !choosing) {
    if (finding === 'saved' || (finding && !found.ok)) return 'saved';
    if (!found.ok) return 'unlisted';
  }
  if (!found.ok) return finding ? 'reading' : 'unread';
  if (agent) return !choosing && isListed(found, agent.name) ? 'ready' : 'found';
  if (found.value.found.length > 0) return 'unsure';
  return finding ? 'reading' : 'none';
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
  /** Whether something about its models is in the way. */
  blocked: boolean;
  /** Whether that takes connecting one, or else choosing one, and which CLIs in particular. */
  connect: boolean;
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
  const problem = Boolean(rows.agent?.problem ?? rows.grader?.problem);
  return {
    entry,
    tasks: tasksOf(entry, tasks),
    grader,
    how: { agentOn, agentModel: null, runOn: null, agentChecked: false },
    rows,
    blocked: !clis || clisBlock(clis, needs) || problem,
    connect: status !== null && connectNeeded(status, needs, problem),
    missing: clis && needs ? needs.clis.filter((c) => !setUp(clis, [c])) : [],
  };
}

/** What the screen with every choice has to be told of a grader that only this one chose. */
export const gradedAs = ({ entry, grader }: FirstRun, draft: Draft): Partial<Draft> =>
  grader === null ? {} : { graders: { ...draft.graders, [entry.id]: grader } };
