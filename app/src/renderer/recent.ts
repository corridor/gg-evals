import {
  type CatalogEntry,
  CLAUDE_NAMES,
  cliOf,
  customerModelProblem,
  DEFAULT_TASKS,
  type FoundAgent,
  graderModelProblem,
  type Outcome,
  type RunHow,
  type RunResult,
  type Status,
  type TaskCount,
} from '../shared/api';
import { goingOn, shortModel } from '../shared/other-model';
import type { RunChoice, Section } from './App';
import { canChangeModel } from './agent-model';
import type { Draft } from './Composer';
import { cliNeeds, clisBlock, hasGrader } from './grader';
import type { Progress } from './progress';
import type { Tile } from './task-tiles';
import type { Timing } from './time-left';

export interface SessionRun {
  id: number;
  evalId: string;
  agent: string;
  /** The model that a Claude Code agent was started with, or another was put on. Its result has the exact one. */
  agentModel: string | null;
  /** Which agent the name meant then, as the engine has it. */
  agentId?: string | null;
  tasks: TaskCount;
  userModel: string | null;
  /** The grader chosen for it; null for the engine's own choice. */
  grader: string | null;
  how: RunHow;
  repo: string;
  startedAt: number;
  finishedAt: number | null;
  outcome: Outcome<RunResult> | null;
  /** How far it has got, while it runs. Each run starts from nothing. */
  progress: Progress;
  tiles: Tile[];
  timing: Timing;
  /** The seconds it may take, by an earlier run, or null without one. */
  expected: number | null;
}

/** A run to show: one of this session by its id, or a saved one by its log. */
export type ShownRun = { id: number } | { log: string };

export interface RecentRun {
  key: string;
  open: ShownRun;
  evalId: string;
  agent: string;
  when: number;
  state: 'running' | 'done' | 'stopped' | 'failed';
  result: RunResult | null;
  run: SessionRun | null;
}

const logOf = (run: SessionRun): string | null => (run.outcome?.ok ? run.outcome.value.log : null);

function stateOf(run: SessionRun): RecentRun['state'] {
  if (run.outcome === null) return 'running';
  if (run.outcome.ok) return 'done';
  return run.outcome.reason === 'cancelled' ? 'stopped' : 'failed';
}

/** The runs once one has ended. One that the person said no to never was. */
export const ended = (
  runs: SessionRun[],
  id: number,
  outcome: Outcome<RunResult>,
  at: number,
): SessionRun[] =>
  !outcome.ok && outcome.reason === 'declined'
    ? runs.filter((r) => r.id !== id)
    : runs.map((r) => (r.id === id ? { ...r, outcome, finishedAt: at } : r));

/** Whether anything ran in a folder in this session. Until its tasks start, the person can still say no to a run. */
export const ranIn = (runs: SessionRun[], repo: string | null): boolean =>
  runs.some((r) => r.repo === repo && (r.outcome !== null || r.progress.tasks !== null));

export interface Where {
  section: Section;
  shown: ShownRun | null;
}

/** Where to be once a run is gone that the person said no to: `before` it, unless they went elsewhere meanwhile. */
export const backFrom = (now: Where, id: number, before: Where): Where =>
  now.shown === null || !('id' in now.shown) || now.shown.id !== id
    ? now
    : { section: now.section === 'run' ? before.section : now.section, shown: before.shown };

/**
 * This session's runs and the repository's saved ones, newest first and each once: a run that finished here is also
 * in the saved ones as soon as they are read again.
 */
export function recentRuns(runs: SessionRun[], saved: RunResult[]): RecentRun[] {
  const here = new Set(runs.map(logOf));
  return [
    ...runs.map(
      (run): RecentRun => ({
        key: `run-${String(run.id)}`,
        open: { id: run.id },
        evalId: run.evalId,
        agent: run.agent,
        when: run.startedAt,
        state: stateOf(run),
        result: run.outcome?.ok ? run.outcome.value : null,
        run,
      }),
    ),
    ...saved
      .filter((r) => !here.has(r.log))
      .map(
        (r): RecentRun => ({
          key: r.log,
          open: { log: r.log },
          evalId: r.evalId,
          agent: r.agent,
          when: Date.parse(r.when) || 0,
          state: 'done',
          result: r,
          run: null,
        }),
      ),
  ].sort((a, b) => b.when - a.when);
}

export const isShown = (recent: RecentRun, shown: ShownRun | null): boolean => {
  if (shown === null) return false;
  if ('id' in shown) return recent.run?.id === shown.id;
  return recent.result?.log === shown.log;
};

/** Whether a run shown can be run again as it was: here, on an agent still saved, and nothing in the way. */
export function canRunAgain(o: {
  entry: CatalogEntry | null;
  userModel: string | null;
  grader: string | null;
  here: boolean;
  sameAgent: boolean;
  running: boolean;
  /** Claude Code and Codex as they are, or null when that isn't known. */
  clis: Status['clis'] | null;
  agentType: string | null;
  tasks: TaskCount;
  how: RunHow;
}): boolean {
  if (!o.here || !o.sameAgent || o.running || o.tasks === 0) return false;
  if (o.entry === null || o.entry.cantRun !== null) return false;
  const needs = cliNeeds(o.entry, o.grader, o.agentType, o.how.agentOn, o.userModel);
  if (o.clis !== null && clisBlock(o.clis, needs)) return false;
  if (o.grader !== null && graderModelProblem(o.grader) !== null) return false;
  // A run that is kept doesn't say that the person confirmed what its agent is on, so they are asked again.
  if (o.entry.couldLookAdversarial !== null) {
    if (o.how.runOn === null || (o.how.agentOn === null && !o.how.agentChecked)) return false;
    if (o.grader === null && o.entry.publishedUserModel === null && hasGrader(o.entry))
      return false;
  }
  // The engine refuses a customer it can't use, so the run would only fail.
  if (o.entry.publishedUserModel !== null)
    return (
      o.userModel !== null &&
      customerModelProblem(o.userModel) === null &&
      !(o.entry.customerHasTools && cliOf(o.userModel) !== null)
    );
  return true;
}

/** How to make a run again. What the person confirmed was about the agent that its name meant then, and no other. */
export const howAgain = (run: SessionRun, listed: Pick<FoundAgent, 'name' | 'id'>[]): RunHow => ({
  ...run.how,
  agentChecked:
    run.how.agentChecked &&
    typeof run.agentId === 'string' &&
    listed.some((a) => a.name === run.agent && a.id === run.agentId),
});

/** The composer's choices before the person makes any. */
export const NEW_DRAFT: Draft = {
  tasks: DEFAULT_TASKS,
  customers: {},
  graders: {},
  agentsOn: {},
  agentModels: {},
  runsOn: {},
  agentsChecked: {},
};

/** The model that a run starts its agent with, or null for the one in its own code. */
export const agentSetUpOn = (
  agent: { type: string; model: string | null } | null,
  how: RunHow,
): string | null => {
  if (agent?.type === 'claude-code') return agent.model ?? how.agentModel ?? CLAUDE_NAMES[0];
  const other = goingOn(how);
  return other && shortModel(other);
};

/**
 * The agents' chosen models for more tasks of a run: for its agent, when its model can be chosen, the one that `ran`, or
 * no choice when the run doesn't say or was on the agent's own. What was chosen since was for another run.
 */
export function modelsForMore(
  chosen: Draft['agentModels'],
  agent: { name: string; type: string; model: string | null } | null,
  ran: string | null,
): Draft['agentModels'] {
  if (agent === null || !canChangeModel(agent)) return chosen;
  const { [agent.name]: _, ...others } = chosen;
  return ran === null ? others : { ...others, [agent.name]: ran };
}

/** What is kept of the choices when a folder is opened: `first` is whether no run in the one left came of them yet. */
export function choiceInFolder(
  left: string | null,
  folder: string,
  choice: RunChoice,
  draft: Draft,
  first: boolean,
): { choice: RunChoice; draft: Draft } {
  if (left === folder) return { choice, draft };
  const { evalId } = choice;
  if (!first || evalId === null) return { choice: { agent: null, evalId: null }, draft: NEW_DRAFT };
  // By name, so that nothing about an agent goes along: what was confirmed of one is for the folder it is in.
  const grader = draft.graders[evalId];
  return {
    choice: { agent: null, evalId },
    draft: {
      ...NEW_DRAFT,
      tasks: draft.tasks,
      graders: grader === undefined ? {} : { [evalId]: grader },
    },
  };
}

/** The run shown after going to a section: on Run, the one still going if the composer was up, else the composer. */
export function shownAfter(
  section: Section,
  shown: ShownRun | null,
  running: SessionRun | null,
): ShownRun | null {
  if (section !== 'run') return shown;
  return running && shown === null ? { id: running.id } : null;
}

/** A saved run to show: by this session's run when it finished here, which knows more than its log, else by its log. */
export function shownFor(log: string, runs: SessionRun[]): ShownRun {
  const here = runs.find((r) => logOf(r) === log);
  return here ? { id: here.id } : { log };
}
