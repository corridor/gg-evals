import type { ModelLists, RunOn, RunResult, Status } from '../shared/api';
import { agentOnProblem, goingOnText, otherModelText } from '../shared/other-model';
import { agentModelGroups } from './agent-model';
import { ModelPicker } from './ModelPicker';

/** That a run's score isn't the agent's usual one, beside the score. Nothing for a run on the agent's own model. */
export function OtherModelNote({
  result,
  going = null,
}: {
  result: RunResult | null;
  /** The model that was asked for, for a run without a result. */
  going?: string | null | undefined;
}) {
  const text = result
    ? result.otherModel && otherModelText(result.otherModel)
    : going && goingOnText(going);
  return text ? <p className="other-model">{text}</p> : null;
}

/** Chooses what an agent runs on that has its model in its own code. Its own is first, and what it has until then. */
export function AgentModelPicker({
  status,
  runOn,
  model,
  lists,
  say,
  onKey,
  ...rest
}: {
  status: Status;
  runOn: RunOn | null;
  model: string;
  /** The models there are now, or null until each provider has said. */
  lists: ModelLists | null;
  onPick: (model: string) => void;
  onOpen: () => void;
  onConnect: () => void;
  note: string | null;
  say: string;
  /** The agent's own model on the person's key, or null when it runs on its own. */
  onKey: string | null;
}) {
  return (
    <ModelPicker
      name="agent's model"
      say={say}
      groups={agentModelGroups(status, runOn, lists, onKey)}
      selected={model}
      check={agentOnProblem}
      {...rest}
    />
  );
}
