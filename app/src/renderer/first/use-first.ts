import { useContext, useState } from 'react';
import type { CatalogEntry, FoundAgent, Outcome } from '../../shared/api';
import type { ComposerProps } from '../Composer';
import { canSave } from '../finding';
import { AddHelpContext } from '../proposal';
import type { Adding } from '../saving';
import { useStart } from '../use-start';
import {
  type FirstRun,
  firstRun,
  isListed,
  likelyAgents,
  type Moment,
  momentOf,
  starterEval,
} from './moments';

/** Its choice has the agent that the person said it is from when they say so, before it is saved. */
export interface FirstProps extends ComposerProps {
  /** The last save of agents in the open folder, under way or done. */
  adding: Adding | null;
  /** To the screen with every choice, for this agent and eval. */
  onEveryChoice: (agent: string, evalId: string | null) => void;
}

/** Where the person is on the way to a first run, and what takes them on. */
export interface First {
  props: FirstProps;
  moment: Moment;
  /** The agent it is about: the one chosen, or the likeliest. */
  agent: FoundAgent | null;
  name: string | null;
  saved: boolean;
  /** Whether the person typed it, as gg-eval finds none of its kind. */
  typed: boolean;
  /** The agents to choose from: the likely ones, and with them one picked from the others. */
  options: FoundAgent[];
  /** The ones found that may not be the person's own. */
  others: FoundAgent[];
  /** The eval that the person chose. Without one, the run is of the starter. */
  chosen: CatalogEntry | null;
  /** The one chosen, or the starter. */
  entry: CatalogEntry | null;
  run: FirstRun | null;
  saving: boolean;
  /** Why it couldn't be saved. */
  problem: Outcome<null> | null;
  /** Whether it was saved, and yet isn't in gg-eval.yaml. */
  notKept: boolean;
  canSave: boolean;
  canStart: boolean;
  pick: (name: string) => void;
  /** Back to choosing an agent. */
  chooseAgain: () => void;
  /** On with the agent it is about, saved first if it isn't yet. */
  goOn: () => void;
  /** On with what Claude Code proposed, which is being saved, or with a command or address that was. */
  onAccept: (name: string) => void;
  start: () => void;
}

export function useFirst(props: FirstProps): First {
  const { repo, found, finding, catalog, status, adding, onChoice } = props;
  const { looked } = useContext(AddHelpContext);
  const [choosing, setChoosing] = useState(false);

  const result = found?.ok ? found.value : null;
  const likely = result ? likelyAgents(result) : [];
  const every = result ? [...result.listed, ...result.found] : [];
  const chosen = every.find((a) => a.name === props.choice.agent) ?? null;
  const about = chosen ?? likely[0] ?? null;
  const moment = momentOf({
    ...{ starting: props.starting, repo, found, finding, looked, agent: about, choosing },
    chosen: props.choice.agent,
  });
  // One that Claude Code proposed isn't among those found until the folder is read again.
  const read = moment === 'saved' || moment === 'unlisted';
  const agent = read ? chosen : about;
  const name = read ? props.choice.agent : (agent?.name ?? null);
  const saved = name !== null && (read || isListed(found, name));
  const options = agent && !likely.some((a) => a.name === agent.name) ? [agent, ...likely] : likely;
  const mine = adding && !saved && name !== null && adding.names.includes(name) ? adding : null;
  const saving =
    mine !== null && (mine.outcome === null || (mine.outcome.ok && finding === 'saved'));

  const entries = catalog?.ok ? catalog.value : [];
  const chosenEval =
    entries.find((e) => e.id === props.choice.evalId && e.cantRun === null) ?? null;
  const entry = chosenEval ?? starterEval(entries);
  const run =
    agent && entry && firstRun(agent, entry, status?.ok ? status.value : null, props.draft.tasks);
  const goOnWith = (next: string) => {
    onChoice({ agent: next });
    setChoosing(false);
  };

  const canStart = moment === 'ready' && run !== null && !run.blocked && !props.running;
  const start = () => {
    if (agent && run && canStart)
      props.onStart(run.entry.id, agent.name, run.tasks, null, run.grader, run.how);
  };
  useStart(canStart, start, props.onCanStart);

  return {
    ...{ props, moment, agent, name, saved, options, entry, run, saving, canStart, start },
    typed: agent
      ? agent.type === 'command' || agent.type === 'http'
      : adding?.typed === true && name !== null && adding.names.includes(name),
    chosen: chosenEval,
    others: (result?.found ?? []).filter((a) => !options.some((o) => o.name === a.name)),
    problem: mine?.outcome && !mine.outcome.ok ? mine.outcome : null,
    notKept: mine?.outcome?.ok === true && finding === null,
    canSave: !saving && canSave(finding),
    pick: (next) => {
      onChoice({ agent: next });
      setChoosing(true);
    },
    chooseAgain: () => {
      setChoosing(true);
    },
    goOn: () => {
      if (!agent || saving) return;
      goOnWith(agent.name);
      if (!saved) void props.onAdd([agent.name]);
    },
    onAccept: goOnWith,
  };
}
