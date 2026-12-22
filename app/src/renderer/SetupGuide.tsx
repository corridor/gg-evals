import { type ReactNode, useEffect, useId, useRef } from 'react';
import { CLIS, type CliName, type Outcome, type Status } from '../shared/api';
import {
  cliNames,
  foundClis,
  poll,
  type StepState,
  setUp,
  setupSteps,
  usableClis,
} from './cli-setup';
import { CheckIcon } from './icons';
import { Failure, LinkButton } from './ui';

const INSTALL_URLS: Record<CliName, string> = {
  claude: 'https://code.claude.com/docs/en/setup',
  codex: 'https://developers.openai.com/codex/cli',
};

interface Props {
  status: Outcome<Status>;
  checking: boolean;
  onCheck: () => void;
  /** A quiet look at the status, for while the guide waits; it settles once the look is done. */
  onPoll: () => Promise<void>;
  /** Puts the guide away once everything is set up. */
  onHide?: () => void;
  /** The CLIs the chosen run needs in particular, where either won't do. */
  need?: CliName[];
}

/**
 * Setting up Claude Code or Codex step by step, each step ticking itself off as the engine's status shows it done, or
 * what to do about an engine that doesn't answer. While a step is left, it looks again every few seconds.
 */
export function SetupGuide({ status, checking, onCheck, onPoll, onHide, need = [] }: Props) {
  const ready = status.ok && setUp(status.value.clis, need);
  usePolling(!ready, onPoll);
  const title = useId();
  const again = (
    <button type="button" className="pill" disabled={checking} onClick={onCheck}>
      {checking ? 'Checking…' : 'Check again'}
    </button>
  );
  if (!status.ok) {
    return (
      <div className="guide">
        <Failure outcome={status} />
        {again}
      </div>
    );
  }
  const { clis } = status.value;
  const steps = setupSteps(clis, need);
  // What the run needs, or either.
  const wanted = need.length > 0 ? need : [...CLIS];
  const names = cliNames(wanted, need.length > 0 ? 'and' : 'or');
  const found = foundClis(clis).filter((c) => wanted.includes(c));
  const missing = wanted.filter((c) => !found.includes(c));
  const signedOut = found.filter((c) => clis[c].signedIn === false);
  const usable = usableClis(clis).filter((c) => wanted.includes(c));
  const known = usable.every((c) => clis[c].signedIn);
  return (
    <section className="guide" aria-labelledby={title}>
      <h2 id={title} className="guide-title">
        Set up {names}
      </h2>
      <p className="guide-why">
        gg-eval runs the Claude Code or Codex you&apos;re signed in to, on your computer, so grading
        and suggestions use your own subscription.
      </p>
      <ol className="guide-steps">
        <Step
          n={1}
          state={steps.install}
          title={
            steps.install === 'done'
              ? `${cliNames(found)} installed`
              : `Install ${cliNames(missing, need.length > 0 ? 'and' : 'or')}`
          }
        >
          <p>
            {missing.map((c) => (
              <LinkButton key={c} href={INSTALL_URLS[c]}>
                Get {cliNames([c])}
              </LinkButton>
            ))}
          </p>
          <p>If you just installed it and it isn&apos;t found, close gg-eval and open it again.</p>
        </Step>
        <Step
          n={2}
          state={steps.signIn}
          title={
            steps.signIn !== 'done'
              ? 'Sign in'
              : known
                ? 'Signed in'
                : "Sign in, if you haven't: gg-eval couldn't check"
          }
        >
          {signedOut.length > 0 ? (
            <>
              Run{' '}
              {signedOut.map((c, i) => (
                <span key={c}>
                  {i > 0 && (need.length > 0 ? ' and ' : ' or ')}
                  <code>{c}</code>
                </span>
              ))}{' '}
              in a terminal and sign in there.
              {need.length === 0 &&
                missing.map((c) => (
                  <span key={c}>
                    {' '}
                    Or <LinkButton href={INSTALL_URLS[c]}>get {cliNames([c])}</LinkButton> instead.
                  </span>
                ))}
            </>
          ) : (
            'Open it once in a terminal and sign in there.'
          )}
        </Step>
        <Step
          n={3}
          state={steps.ready}
          title={ready ? `Ready to run evals with ${cliNames(usable)}` : 'Ready to run evals'}
          live
        >
          This turns green on its own.
        </Step>
      </ol>
      <div className="guide-actions">
        {ready ? (
          onHide && (
            <button type="button" className="pill" onClick={onHide}>
              Done
            </button>
          )
        ) : (
          <>
            {again}
            <span className="muted guide-poll">Looks again every few seconds.</span>
          </>
        )}
      </div>
    </section>
  );
}

const STATE_WORDS: Record<StepState, string> = {
  done: 'done',
  now: 'to do now',
  later: 'not yet',
};

function Step({
  n,
  state,
  title,
  live = false,
  children,
}: {
  n: number;
  state: StepState;
  title: string;
  live?: boolean;
  children: ReactNode;
}) {
  return (
    <li className={`guide-step ${state}`}>
      <span className="step-mark" aria-hidden="true">
        {state === 'done' ? <CheckIcon /> : n}
      </span>
      <div className="step-body">
        <p className="step-title" aria-live={live ? 'polite' : undefined}>
          {title}
          <span className="visually-hidden">, {STATE_WORDS[state]}</span>
        </p>
        {state !== 'done' && <div className="step-more">{children}</div>}
      </div>
    </li>
  );
}

/** While `active`, a quiet look every few seconds, backing off, paused while the window is hidden. */
function usePolling(active: boolean, look: () => Promise<void>) {
  const latest = useRef(look);
  latest.current = look;
  useEffect(() => {
    if (!active) return;
    return poll(() => latest.current(), {
      hidden: () => document.hidden,
      onShow: (then) => {
        const shown = () => {
          if (!document.hidden) then();
        };
        document.addEventListener('visibilitychange', shown);
        return () => {
          document.removeEventListener('visibilitychange', shown);
        };
      },
    });
  }, [active]);
}
