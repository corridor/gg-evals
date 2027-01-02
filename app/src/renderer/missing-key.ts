import type { MissingKey, RunOn, Status } from '../shared/api';
import { canChangeModel } from './agent-model';

type Agent = { type: string; model: string | null; missingKey?: MissingKey };

/** Whether it surely can't run. Without a model's key it may, as its code can have one that gg-eval didn't find. */
export const surelyFails = (agent: Agent | null): boolean => agent?.missingKey?.provider === null;

/** Whether another model gets it around the key it lacks. The engine takes no calls in Google's own format. */
export const canGoAround = (agent: Agent): boolean =>
  canChangeModel(agent) && agent.missingKey?.provider !== 'Google';

/**
 * The agent's own model on the key that the person added here, as gg-eval can ask it for the agent. It is what such an
 * agent runs on until they choose, as the key is of no use to its own code.
 */
export function ownModelOnKey(
  agent: Agent,
  status: Status | null,
  runOn: RunOn | null = null,
): string | null {
  const { missingKey } = agent;
  if (!missingKey?.model || !canGoAround(agent) || runOn === 'local') return null;
  const key = status?.keys.find((k) => k.variable === missingKey.variable);
  return key?.set && key.from === 'app' && key.problem === null && key.payer !== 'plan'
    ? `${key.provider}/${missingKey.model}`
    : null;
}

/** Whether a key that the person adds here would run it on its own model. See `ownModelOnKey`. */
export const canAddKey = (
  agent: Agent,
  status: Status | null,
  runOn: RunOn | null = null,
): boolean =>
  Boolean(agent.missingKey?.model) &&
  canGoAround(agent) &&
  runOn !== 'local' &&
  status !== null &&
  !status.keys.some((k) => k.variable === agent.missingKey?.variable && k.set);

export function missingKeyText(
  { provider, variable, model }: MissingKey,
  status: Status | null,
  /** `trying` for one question, which is always on the agent's own model. */
  { trying = false, runOn = null }: { trying?: boolean; runOn?: RunOn | null } = {},
): string {
  const setIt = `set ${variable} and open gg-eval again.`;
  if (provider === null) return `This agent can't run without ${variable}. To fix that, ${setIt}`;
  const added = status?.keys.some((k) => k.variable === variable && k.set && k.from === 'app');
  const lacks = added
    ? `This agent's own code can't use the ${provider} key you added here.`
    : `This agent needs ${provider === 'Google' ? 'a' : 'an'} ${provider} API key, and gg-eval didn't find one.`;
  if (trying)
    return `${lacks} It most likely can't answer. To fix that, ${model && !added && provider !== 'Google' ? 'add one in gg-eval, or ' : ''}${setIt}`;
  return `${lacks} The run will most likely fail. ${
    provider === 'Google'
      ? `To fix that, ${setIt}`
      : runOn === 'local'
        ? 'Choose a model on this computer.'
        : added
          ? 'Choose another model to run it on your key.'
          : model
            ? 'Add one, or choose another model.'
            : `Choose another model, or ${setIt}`
  }`;
}
