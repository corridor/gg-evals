import path from 'node:path';
import {
  AGENT_ON,
  type AgentOn,
  agentModelProblem,
  customerModelProblem,
  graderModelProblem,
  MAX_QUESTION,
  MAX_TASKS,
  RUN_HOW,
  RUN_ON,
  type RunHow,
  type RunOn,
  type ShareOptions,
  type TaskCount,
  type TaskKey,
} from '../shared/api';
import { agentOnProblem } from '../shared/other-model';

export class InvalidArgument extends Error {}

/** A preview's token, as the main process made it. */
export function shareToken(value: unknown): string {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{32}$/.test(value))
    throw new InvalidArgument('That is not a preview this app made.');
  return value;
}

/** What the person chose to put in a shared result: only the known choices, each true or false. */
export function shareOptions(value: unknown): ShareOptions {
  if (typeof value !== 'object' || value === null || Array.isArray(value))
    throw new InvalidArgument('The choices for sharing are missing.');
  const keys = Object.keys(value);
  const o = value as Record<string, unknown>;
  if (keys.length !== 1 || typeof o.repository !== 'boolean')
    throw new InvalidArgument('The choices for sharing are not the ones the app has.');
  return { repository: o.repository };
}

/** An id as the engine makes them. */
function engineId(value: unknown, problem: string): string {
  if (typeof value !== 'string' || !/^[0-9a-f]{64}$/.test(value))
    throw new InvalidArgument(problem);
  return value;
}

export const proposalId = (value: unknown): string =>
  engineId(value, 'That is not a proposal the engine made.');

const MAX_NAME = 200;
// biome-ignore lint/suspicious/noControlCharactersInRegex: it finds control characters.
const CONTROL = /[\u0000-\u001f\u007f]/;

/**
 * An eval id or agent name. A name like "-x" is fine: every command puts names after `--` or in `--agent=`,
 * where the engine can't read them as options.
 */
export function plainName(value: unknown, what: string): string {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new InvalidArgument(`The ${what} is missing.`);
  }
  if (value.length > MAX_NAME || CONTROL.test(value)) {
    throw new InvalidArgument(`The ${what} isn't a plain name.`);
  }
  return value;
}

export function plainNames(value: unknown, what: string): string[] {
  if (!Array.isArray(value) || value.length === 0 || value.length > 100) {
    throw new InvalidArgument(`Choose at least one ${what}.`);
  }
  return value.map((v) => plainName(v, what));
}

/** Agents to save, each a name and the id that the engine found it with. */
function meantAgents(value: unknown): { names: string[]; ids: string[] } {
  const agents = (Array.isArray(value) ? value : []) as unknown[];
  const field = (key: 'name' | 'id') =>
    agents.map((a) =>
      typeof a === 'object' && a !== null ? (a as Record<string, unknown>)[key] : a,
    );
  return {
    names: plainNames(field('name'), 'agent'),
    ids: field('id').map((id) => engineId(id, 'That is not an agent the engine found.')),
  };
}

export function absolutePath(value: unknown): string {
  if (typeof value !== 'string' || !path.isAbsolute(value) || CONTROL.test(value)) {
    throw new InvalidArgument('The repository folder is not a full path.');
  }
  return value;
}

export function taskCount(value: unknown): TaskCount {
  if (value === 'all') return 'all';
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 1 || value > MAX_TASKS) {
    throw new InvalidArgument('The number of tasks must be a whole number of 1 or more.');
  }
  return value;
}

/** The model that plays the customer, or null for an eval without one. */
export function customerModel(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== 'string') throw new InvalidArgument('The customer model is not a name.');
  const problem = customerModelProblem(value);
  if (problem) throw new InvalidArgument(problem);
  return value;
}

/**
 * The model that grades, or null for the engine's own choice. An eval with a customer checks the work itself, and the
 * engine refuses a grader for it.
 */
export function graderModel(value: unknown, customer: string | null): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== 'string') throw new InvalidArgument('The grader is not a name.');
  if (customer !== null)
    throw new InvalidArgument('An eval with a customer checks the work itself, without a grader.');
  const problem = graderModelProblem(value);
  if (problem) throw new InvalidArgument(problem);
  return value;
}

function modelOfAgent(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== 'string') throw new InvalidArgument("The agent's model is not a name.");
  const problem = agentModelProblem(value) && agentOnProblem(value);
  if (problem) throw new InvalidArgument(problem);
  return value;
}

/** How the run is to be made, each part one that the engine knows. */
export function runHow(value: unknown): RunHow {
  if (value === null || value === undefined) return RUN_HOW;
  if (typeof value !== 'object') throw new InvalidArgument('Not a way to run an eval.');
  const o = value as Record<string, unknown>;
  const { agentOn = null, agentModel = null, runOn = null, agentChecked = false } = o;
  if (agentOn !== null && !AGENT_ON.includes(agentOn as AgentOn))
    throw new InvalidArgument("The agent can't run on that.");
  const model = modelOfAgent(agentModel);
  if (runOn !== null && !RUN_ON.includes(runOn as RunOn))
    throw new InvalidArgument("The eval can't run on that.");
  return {
    agentOn: agentOn as AgentOn | null,
    ...(model === null ? {} : { agentModel: model }),
    runOn: runOn as RunOn | null,
    agentChecked: flag(agentChecked),
  };
}

/** What to ask an agent to try it, or null for the engine's own question. */
export function question(value: unknown): string | null {
  if (typeof value !== 'string' || value.includes('\0'))
    throw new InvalidArgument("The question isn't text.");
  if ([...value].length > MAX_QUESTION)
    throw new InvalidArgument('The question is too long. Ask something shorter.');
  return value.trim() === '' ? null : value;
}

const MAX_TASK_ID = 1000;
const MAX_EPOCH = 100_000;

/** A task of a run by its id and epoch, or null for all of them. */
export function taskKey(value: unknown): TaskKey | null {
  if (value === null || value === undefined) return null;
  if (typeof value !== 'object' || Array.isArray(value)) throw new InvalidArgument('Not a task.');
  const { id, epoch } = value as Record<string, unknown>;
  if (Object.keys(value).some((k) => k !== 'id' && k !== 'epoch'))
    throw new InvalidArgument('Not a task.');
  if (typeof id !== 'string' || id === '' || [...id].length > MAX_TASK_ID || CONTROL.test(id))
    throw new InvalidArgument("The task's id isn't plain.");
  if (typeof epoch !== 'number' || !Number.isInteger(epoch) || epoch < 1 || epoch > MAX_EPOCH)
    throw new InvalidArgument("The task's epoch isn't a whole number from 1.");
  return { id, epoch };
}

export function flag(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new InvalidArgument('Expected true or false.');
  return value;
}

export function httpsUrl(value: unknown): string {
  if (typeof value !== 'string') throw new InvalidArgument('Not a link.');
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new InvalidArgument('Not a link.');
  }
  if (url.protocol !== 'https:') throw new InvalidArgument('Only https links open.');
  return url.href;
}

/*
 * The engine's arguments. Values go in `--option=value` form and names after `--`, so nothing a
 * name or path holds is read as an option even if it got past validation.
 */
export const engineArgs = {
  // With the repository that is open, if any, so that the engine doesn't take a CLI in it for the person's own.
  status: (repo: string | null = null): string[] => [
    'status',
    ...(repo === null ? [] : [`--repo=${absolutePath(repo)}`]),
    '--json',
  ],
  models: (repo: string | null = null): string[] => [
    'models',
    ...(repo === null ? [] : [`--repo=${absolutePath(repo)}`]),
    '--json',
  ],
  catalog: (): string[] => ['catalog', '--json'],
  find: (repo: string): string[] => ['find', `--repo=${absolutePath(repo)}`, '--json'],
  results: (repo: string): string[] => ['results', `--repo=${absolutePath(repo)}`, '--json'],
  show: (repo: string, log: string, task: unknown): string[] => {
    const key = taskKey(task);
    return [
      'show',
      `--repo=${absolutePath(repo)}`,
      '--json',
      ...(key ? [`--task=${key.id}`, `--epoch=${String(key.epoch)}`] : []),
      '--',
      log,
    ];
  },
  add: (repo: string, agents: unknown): string[] => {
    const { names, ids } = meantAgents(agents);
    return [
      'add',
      `--repo=${absolutePath(repo)}`,
      ...ids.map((id) => `--id=${id}`),
      '--',
      ...names,
    ];
  },
  remove: (repo: string, names: unknown): string[] => [
    'remove',
    `--repo=${absolutePath(repo)}`,
    '--',
    ...plainNames(names, 'agent'),
  ],
  // With --progress, stdout is a line of JSON for each event and last the result.
  propose: (repo: string): string[] => [
    'propose',
    `--repo=${absolutePath(repo)}`,
    '--json',
    '--progress',
  ],
  accept: (repo: string, id: unknown): string[] => [
    'accept',
    `--repo=${absolutePath(repo)}`,
    '--',
    proposalId(id),
  ],
  /** `agree` is the engine's own, once the person agreed to what it says the agent does. Never the window's. */
  tryAgent: (
    repo: string,
    agent: unknown,
    asked: unknown,
    agree: string | null = null,
    on: unknown = null,
  ): string[] => {
    const ask = question(asked);
    const model = modelOfAgent(on);
    return [
      'try',
      `--agent=${plainName(agent, 'agent')}`,
      `--repo=${absolutePath(repo)}`,
      ...(ask === null ? [] : [`--question=${ask}`]),
      ...(model === null ? [] : [`--agent-model=${model}`]),
      ...(agree === null ? [] : [`--agree=${agree}`]),
      '--json',
      '--progress',
    ];
  },
  suggest: (repo: string, agent: unknown, again: unknown, model: unknown = null): string[] => {
    const reads = graderModel(model, null);
    return [
      'suggest',
      `--repo=${absolutePath(repo)}`,
      '--json',
      ...(flag(again) ? ['--again'] : []),
      ...(reads === null ? [] : [`--model=${reads}`]),
      '--',
      plainName(agent, 'agent'),
    ];
  },
  checkModel: (name: string): string[] => ['check-model', '--json', '--', name],
  // With --progress, stdout is a line of JSON for each event and last the result.
  run: (
    repo: string,
    evalId: unknown,
    agent: unknown,
    tasks: unknown,
    userModel: unknown = null,
    grader: unknown = null,
    how: unknown = null,
    // From the engine, for what the person was shown and agreed to. The main process never takes it from the window.
    agree: string | null = null,
  ): string[] => {
    const count = taskCount(tasks);
    const customer = customerModel(userModel);
    const grading = graderModel(grader, customer);
    const { agentOn, agentModel, runOn, agentChecked } = runHow(how);
    return [
      'run',
      `--agent=${plainName(agent, 'agent')}`,
      `--repo=${absolutePath(repo)}`,
      count === 'all' ? '--full' : `--limit=${String(count)}`,
      ...(customer === null ? [] : [`--user-model=${customer}`]),
      ...(grading === null ? [] : [`--grader=${grading}`]),
      ...(agentOn === null ? [] : [`--agent-on=${agentOn}`]),
      ...(agentModel == null ? [] : [`--agent-model=${agentModel}`]),
      ...(runOn === null ? [] : [`--run-on=${runOn}`]),
      ...(agentChecked ? ['--agent-checked'] : []),
      ...(agree === null ? [] : [`--agree=${agree}`]),
      '--json',
      '--progress',
      '--',
      plainName(evalId, 'eval'),
    ];
  },
};
