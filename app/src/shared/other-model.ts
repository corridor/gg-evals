import { cliOf, graderModelProblem, type RunHow, type RunResult } from './api';

/** That a run's agent was put on another model than the one in its code. */
export interface OnOtherModel {
  /** The one that was used, as PROVIDER/MODEL. */
  model: string;
  /** Those that its code asked for, the most asked first. None when every task failed before that. */
  askedFor: string[];
  /** What its code set for its model that the other wasn't given, in the engine's words. */
  changed: string[];
}

const and = (names: string[]): string =>
  names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1) ?? ''}`;

/** A model without its provider or the server that it is on. */
export const shortModel = (name: string): string =>
  name.replace(/^(openai-api(-completions)?\/[^/]+|[^/]+)\/(?=.)/, '');

/** What is said wherever the run's score is, as the engine says it. */
export function otherModelText({ model, askedFor, changed }: OnOtherModel): string {
  const used = shortModel(model);
  if (askedFor.length === 0)
    return `Put on ${used}, but it failed before it asked its model anything.`;
  const own = askedFor.filter((name) => name !== used);
  const still = own.length > 1 ? 'its own models' : (own[0] ?? 'its own model');
  return [
    own.length > 0
      ? `Ran on ${used} instead of ${and(own)}.`
      : `Ran on ${used}, asked through gg-eval.`,
    `gg-eval can't see every call, so part of this score may still come from ${still}.`,
    ...(changed.length > 0 ? [`Not passed on to ${used}: ${and(changed)}.`] : []),
  ].join(' ');
}

/** For a run that has no result yet. */
export const goingOnText = (model: string): string => `On ${shortModel(model)}, not its own model.`;

/** The other model that a run's agent was on, or null for its own. Runs are only compared over time within one. */
export const otherModelOf = (r: Pick<RunResult, 'otherModel'>): string | null =>
  r.otherModel?.model ?? null;

/** The other model that a run was started on. The model of a Claude Code agent has no provider before it. */
export const goingOn = (how: Pick<RunHow, 'agentModel'> | undefined): string | null =>
  how?.agentModel?.includes('/') ? how.agentModel : null;

/**
 * Why an agent can't be put on this model, or null when it can, as far as its name tells. The engine has the whole
 * rule: never a Claude or ChatGPT subscription, nor an account that gg-eval can't keep from the agent.
 */
export function agentOnProblem(name: string): string | null {
  if (cliOf(name) !== null) return "An agent can't use a subscription.";
  if (/^gg-agent\//i.test(name)) return 'gg-agent is your agent itself.';
  if (/^[^/]+\/(azure|bedrock|vertex)\//.test(name) || /^(azureai|bedrock)\//.test(name))
    return "An agent can't use your cloud account.";
  return graderModelProblem(name);
}
