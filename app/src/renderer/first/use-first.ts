import { useContext, useState } from 'react';
import type { FoundAgent, Outcome, Proposal } from '../../shared/api';
import type { ComposerProps } from '../Composer';
import { canSave } from '../finding';
import { AddHelpContext } from '../proposal';
import { useStart } from '../use-start';
import {
  type FirstRun,
  firstRun,
  likelyAgents,
  type Moment,
  momentOf,
  starterEval,
} from './moments';

export interface FirstProps extends ComposerProps {
  /** To the screen with every choice, for this agent. */
  onEveryChoice: (agent: string) => void;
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
  const { repo, found, finding, catalog, status } = props;
  const { looked } = useContext(AddHelpContext);
  const [picked, setPicked] = useState<string | null>(null);
  // Saved just now, which the list says once the folder is read again.
  const [kept, setKept] = useState<FoundAgent | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<Outcome<null> | null>(null);

  const result = found?.ok ? found.value : null;
  const likely = result ? likelyAgents(result) : [];
  const every = [...(result?.listed ?? []), ...(result?.found ?? []), ...(kept ? [kept] : [])];
  const byName = (name: string | null) => every.find((a) => a.name === name) ?? null;
  const agent = byName(picked) ?? byName(props.choice.agent) ?? likely[0] ?? null;
  const saved =
    agent !== null &&
    (agent.name === kept?.name || result?.listed.some((a) => a.name === agent.name) === true);
  const options = agent && !likely.some((a) => a.name === agent.name) ? [agent, ...likely] : likely;

  const entry = catalog?.ok ? starterEval(catalog.value) : null;
  const run = agent && entry && firstRun(agent, entry, status?.ok ? status.value : null);
  const moment = momentOf({
    ...{ starting: props.starting, repo, found, finding, looked: looked.at, agent, saved },
    choosing,
  });

  const keep = (a: FoundAgent) => {
    setKept(a);
    setPicked(a.name);
    setChoosing(false);
    props.onChoice({ agent: a.name });
  };
  const goOn = async () => {
    if (!agent || saving) return;
    setProblem(null);
    if (saved) {
      keep(agent);
      return;
    }
    setSaving(true);
    const outcome = await props.onAdd([agent.name]);
    setSaving(false);
    if (outcome?.ok) keep(agent);
    else setProblem(outcome);
  };

  const canStart = moment === 'ready' && run !== null && !run.blocked && !props.running;
  const start = () => {
    if (agent && run && canStart)
      props.onStart(run.entry.id, agent.name, run.tasks, null, run.grader, run.how);
  };
  useStart(canStart, start, props.onCanStart);

  return {
    ...{ props, moment, agent, saved, options, run, saving, problem, canStart, start },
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
      if (proposal.agents[0]) keep(proposal.agents[0]);
    },
  };
}
