import { useContext, useState } from 'react';
import type { CatalogEntry, FoundAgent, Outcome, Proposal } from '../../shared/api';
import type { ComposerProps } from '../Composer';
import { canSave } from '../finding';
import { AddHelpContext } from '../proposal';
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

export interface FirstProps extends ComposerProps {
  /** To the screen with every choice, for this agent. */
  onEveryChoice: (agent: string) => void;
  /** The agent just saved, until the folder is read with it. */
  kept: FoundAgent | null;
}

/** Where the person is on the way to a first run, and what takes them on. */
export interface First {
  props: FirstProps;
  moment: Moment;
  /** The agent it is about: the one picked, or the likeliest. */
  agent: FoundAgent | null;
  saved: boolean;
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
  canSave: boolean;
  canStart: boolean;
  pick: (name: string) => void;
  /** Back to choosing an agent. */
  chooseAgain: () => void;
  /** On with the agent it is about, saved first if it isn't yet. */
  goOn: () => void;
  /** On with what Claude Code proposed, once that is saved. */
  onProposalSaved: (proposal: Proposal) => void;
  start: () => void;
}

export function useFirst(props: FirstProps): First {
  const { repo, found, finding, catalog, status, kept } = props;
  const { looked } = useContext(AddHelpContext);
  const [picked, setPicked] = useState<string | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<Outcome<null> | null>(null);

  const result = found?.ok ? found.value : null;
  const likely = result ? likelyAgents(result) : [];
  const every = [...(result?.listed ?? []), ...(result?.found ?? []), ...(kept ? [kept] : [])];
  const byName = (name: string | null) => every.find((a) => a.name === name) ?? null;
  const agent =
    byName(picked) ?? byName(props.choice.agent) ?? result?.listed[0] ?? kept ?? likely[0] ?? null;
  const saved = agent !== null && (agent.name === kept?.name || isListed(found, agent.name));
  const options = agent && !likely.some((a) => a.name === agent.name) ? [agent, ...likely] : likely;

  const entries = catalog?.ok ? catalog.value : [];
  const chosen = entries.find((e) => e.id === props.choice.evalId && e.cantRun === null) ?? null;
  const entry = chosen ?? starterEval(entries);
  const run =
    agent && entry && firstRun(agent, entry, status?.ok ? status.value : null, props.draft.tasks);
  const moment = momentOf({
    ...{ starting: props.starting, repo, found, finding, looked: looked.at, agent, kept },
    choosing,
  });

  const goOnWith = (name: string) => {
    setPicked(name);
    setChoosing(false);
  };
  const goOn = async () => {
    if (!agent || saving) return;
    setProblem(null);
    if (saved) {
      goOnWith(agent.name);
      props.onChoice({ agent: agent.name });
      return;
    }
    setSaving(true);
    const outcome = await props.onAdd([agent.name]);
    setSaving(false);
    if (outcome?.ok) goOnWith(agent.name);
    else setProblem(outcome);
  };

  const canStart = moment === 'ready' && run !== null && !run.blocked && !props.running;
  const start = () => {
    if (agent && run && canStart)
      props.onStart(run.entry.id, agent.name, run.tasks, null, run.grader, run.how);
  };
  useStart(canStart, start, props.onCanStart);

  return {
    ...{
      props,
      moment,
      agent,
      saved,
      options,
      chosen,
      entry,
      run,
      saving,
      problem,
      canStart,
      start,
    },
    others: (result?.found ?? []).filter((a) => !options.some((o) => o.name === a.name)),
    canSave: !saving && canSave(finding),
    pick: (name) => {
      setPicked(name);
      setProblem(null);
      setChoosing(true);
    },
    chooseAgain: () => {
      setProblem(null);
      setChoosing(true);
    },
    goOn: () => void goOn(),
    onProposalSaved: (proposal) => {
      const name = proposal.agents[0]?.name;
      if (name === undefined) return;
      goOnWith(name);
      props.onChoice({ agent: name });
    },
  };
}
