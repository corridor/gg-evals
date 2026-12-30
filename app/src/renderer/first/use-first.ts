import { useContext, useEffect, useRef, useState } from 'react';
import type { FoundAgent, Outcome, Proposal } from '../../shared/api';
import { useAsk } from '../ask';
import type { ComposerProps } from '../Composer';
import { canSave } from '../finding';
import { AddHelpContext } from '../proposal';
import { useStart } from '../use-start';
import {
  type Asked,
  answered,
  type FirstRun,
  firstRun,
  likelyAgents,
  type Moment,
  momentOf,
  type Step,
  starterEval,
  stepsLeft,
} from './moments';

export interface FirstProps extends ComposerProps {
  /** What each agent of this folder was asked before its first run, by its name. Kept when the person looks elsewhere. */
  asked: Record<string, Asked>;
  onAsked: (agent: string, asked: Asked) => void;
  /** To the screen with every choice, with this eval chosen, or none yet. */
  onEveryChoice: (agent: string, evalId: string | null) => void;
}

/** Everything the three versions share: where the person is on the way to a first run, and what takes them on. */
export interface First {
  props: FirstProps;
  moment: Moment;
  /** The agent it is about: the one picked, or the likeliest. */
  agent: FoundAgent | null;
  saved: boolean;
  /** The agents to choose from, the likely ones, and with them one picked from the others. */
  options: FoundAgent[];
  /** The ones found that may not be the person's own. */
  others: FoundAgent[];
  asked: Asked | null;
  run: FirstRun | null;
  /** The first run of another agent, such as one that isn't saved yet. */
  runOf: (agent: FoundAgent) => FirstRun | null;
  /** What is being done now. */
  doing: Exclude<Step, 'run'> | null;
  /** Why it couldn't be saved. */
  problem: Outcome<null> | null;
  canStart: boolean;
  /** Whether an agent can be saved now. */
  canSave: boolean;
  pick: (name: string) => void;
  /** Back to choosing an agent. */
  chooseAgain: () => void;
  /** Back to the question, to ask another. */
  askAgain: () => void;
  /** On to the run without an answer. */
  skip: () => void;
  /** Does what is left up to and with `until`, and stops at the first thing that goes wrong. */
  go: (until: Step, question?: string) => void;
  /** The same for an agent that Claude Code proposed, which this saves as it was shown. */
  goWith: (proposal: Proposal, until: Step) => void;
  cancel: () => void;
  start: () => void;
}

export function useFirst(props: FirstProps): First {
  const { repo, found, finding } = props;
  const { looked, onSave } = useContext(AddHelpContext);
  const { ask, cancel: stopAsking } = useAsk(repo);
  const [picked, setPicked] = useState<string | null>(null);
  // Saved just now, which the list says once the folder is read again.
  const [kept, setKept] = useState<FoundAgent | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [skipped, setSkipped] = useState<string | null>(null);
  const [asking, setAsking] = useState(false);
  const [doing, setDoing] = useState<First['doing']>(null);
  const [problem, setProblem] = useState<Outcome<null> | null>(null);
  // Counts what was started, so that nothing goes on once it was stopped or the person left the screen.
  const turn = useRef(0);
  const latest = useRef(props);
  latest.current = props;

  useEffect(
    () => () => {
      turn.current += 1;
    },
    [],
  );

  const result = found?.ok ? found.value : null;
  const likely = result ? likelyAgents(result) : [];
  const every = [...(result?.listed ?? []), ...(result?.found ?? []), ...(kept ? [kept] : [])];
  const byName = (name: string | null) => every.find((a) => a.name === name) ?? null;
  const agent = byName(picked) ?? byName(props.choice.agent) ?? likely[0] ?? null;
  const isSaved = (a: FoundAgent) =>
    a.name === kept?.name || result?.listed.some((l) => l.name === a.name) === true;
  const saved = agent !== null && isSaved(agent);
  const options = agent && !likely.some((a) => a.name === agent.name) ? [agent, ...likely] : likely;
  const asked = agent && saved ? (props.asked[agent.name] ?? null) : null;

  const runOf = (a: FoundAgent, { catalog, status } = props): FirstRun | null => {
    const entry = catalog?.ok ? starterEval(catalog.value) : null;
    return entry && firstRun(a, entry, status?.ok ? status.value : null);
  };
  const run = agent && runOf(agent);

  const moment = momentOf({
    ...{ starting: props.starting, repo, found, finding, looked: looked.at, agent, saved },
    choosing,
    asked: !asking && (answered(asked) || (agent !== null && skipped === agent.name)),
  });

  const startWith = (a: FoundAgent) => {
    const now = runOf(a, latest.current);
    if (now && !now.blocked && !latest.current.running)
      latest.current.onStart(now.entry.id, a.name, now.tasks, null, now.grader, now.how);
  };

  const take = async (a: FoundAgent, steps: Step[], question: string, mine: number) => {
    const over = () => turn.current !== mine;
    for (const step of steps) {
      if (step === 'save') {
        setDoing('save');
        const outcome = await props.onAdd([a.name]);
        if (outcome?.ok) keep(a);
        if (over()) return;
        if (!outcome?.ok) {
          setDoing(null);
          setProblem(outcome);
          return;
        }
      } else if (step === 'ask') {
        setDoing('ask');
        const outcome = await ask(a.name, question);
        if (over()) return;
        setDoing(null);
        if (outcome === null) return;
        latest.current.onAsked(a.name, { question, outcome });
        setAsking(false);
        if (!answered({ question, outcome })) return;
      } else startWith(a);
    }
    setDoing(null);
  };

  const keep = (a: FoundAgent) => {
    setKept(a);
    setPicked(a.name);
    setChoosing(false);
  };

  const begin = () => {
    turn.current += 1;
    setProblem(null);
    return turn.current;
  };

  const canStart =
    moment === 'ready' && doing === null && run !== null && !run.blocked && !props.running;
  const start = () => {
    if (agent && canStart) startWith(agent);
  };
  useStart(canStart, start, props.onCanStart);

  return {
    ...{ props, moment, agent, saved, options, asked, run, runOf, doing, problem, canStart, start },
    others: (result?.found ?? []).filter((a) => !options.some((o) => o.name === a.name)),
    canSave: canSave(finding),
    pick: (name) => {
      setPicked(name);
      setProblem(null);
      setChoosing(true);
    },
    chooseAgain: () => {
      // One picked from those that may not be the person's own goes back among them.
      if (!saved && !likely.some((a) => a.name === agent?.name)) setPicked(null);
      setProblem(null);
      setChoosing(true);
    },
    askAgain: () => {
      setSkipped(null);
      setAsking(true);
    },
    skip: () => {
      setSkipped(agent?.name ?? null);
      setAsking(false);
      setChoosing(false);
    },
    go: (until, question = '') => {
      if (!agent || doing !== null) return;
      setChoosing(false);
      void take(agent, stepsLeft(saved, answered(asked), until), question, begin());
    },
    goWith: (proposal, until) => {
      const [first] = proposal.agents;
      if (!first) return;
      const mine = begin();
      onSave(() => {
        keep(first);
        if (turn.current === mine) void take(first, stepsLeft(true, false, until), '', mine);
      });
    },
    cancel: () => {
      turn.current += 1;
      setDoing(null);
      stopAsking();
    },
  };
}
