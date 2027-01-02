import { cliOf, type KeyProvider, type ModelLists, type RunOn, type Status } from '../shared/api';
import { agentOnProblem, shortModel } from '../shared/other-model';
import { type ModelGroup, type ModelRow, modelGroups, modelRow } from './models';

/** Whether an agent's model can be chosen for a run. A Claude Code agent's can't when gg-eval.yaml names it. */
export const canChangeModel = (agent: { type: string; model: string | null }): boolean =>
  agent.type === 'python' ||
  agent.type === 'langgraph' ||
  (agent.type === 'claude-code' && agent.model === null);

/** What was chosen under a name, which can be that of something every object has, such as `constructor`. */
export const chosenFor = <T>(all: Record<string, T>, name: string): T | undefined =>
  Object.hasOwn(all, name) ? all[name] : undefined;

/** The key that a model can't be asked without, for the two that have no other way to sign in, when it isn't set. */
export const keyLacked = (model: string, status: Status | null): KeyProvider | undefined =>
  status?.keys.find(
    (k) =>
      !k.set &&
      ['openai', 'anthropic'].includes(k.provider) &&
      model.split('/').length === 2 &&
      model.startsWith(`${k.provider}/`),
  );

/** The Agent row for one that is put on another model. */
export function otherModelRow(model: string, status: Status | null, on: RunOn | null): ModelRow {
  const problem = agentOnProblem(model);
  if (problem !== null) return { name: shortModel(model), pays: null, problem, note: null };
  // No agent is put on a subscription, whatever the eval.
  const row = modelRow('customer', model, status, true, on ?? 'api-key');
  const key = keyLacked(model, status);
  return key && row.problem === null
    ? { ...row, pays: null, problem: `It needs an ${key.title} API key.`, note: null }
    : row;
}

/** What the agent can run on: its own model first, then those on a key, a server or this computer. */
export function agentModelGroups(
  status: Status,
  on: RunOn | null,
  lists: ModelLists | null = null,
  /** Its own model on the person's key, for one that has no key of its own. */
  onKey: string | null = null,
): ModelGroup[] {
  const rest = { problem: null, fix: null, recommended: false };
  const own =
    onKey === null
      ? [{ value: '', name: 'Its own', about: 'the model in its code', ...rest }]
      : [
          { value: onKey, name: shortModel(onKey), about: 'on the key you added', ...rest },
          // Its code can have a key that gg-eval didn't find, or need what only the provider itself does.
          {
            value: '',
            name: 'Its own',
            about: 'as its code asks for it, without that key',
            ...rest,
          },
        ];
  const others = modelGroups('customer', null, status, on ?? 'api-key', lists)
    .map((g) => ({
      ...g,
      choices: g.choices.filter((c) => cliOf(c.value) === null && c.value !== onKey),
    }))
    .filter((g) => g.choices.length > 0 || g.empty !== null);
  return [{ title: "The agent's own", choices: own, empty: null }, ...others];
}
