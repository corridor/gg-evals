import { type ReactNode, useEffect, useId, useRef } from 'react';
import type { Outcome, Status } from '../shared/api';
import { CheckIcon } from './icons';
import { cliNames, loginReady, loginSteps, poll, type StepState } from './login-steps';
import { CopyButton, Failure, LinkButton } from './ui';

const NODE_URL = 'https://nodejs.org/';

interface Props {
  status: Outcome<Status>;
  checking: boolean;
  onCheck: () => void;
  /** A quiet look at the status, for while the guide waits; it settles once the look is done. */
  onPoll: () => Promise<void>;
  /** gg-login was ready earlier in this session and has stopped since. */
  stopped?: boolean;
  /** Puts the guide away once gg-login is ready. */
  onHide?: () => void;
  /** The CLIs the chosen run needs in particular, where either won't do. */
  need?: string[];
}

/**
 * Setting up gg-login step by step, each step ticking itself off as the engine's status shows it done, or what to do
 * about an engine that doesn't answer. While a step is left, it looks again every few seconds.
 */
export function LoginGuide({
  status,
  checking,
  onCheck,
  onPoll,
  stopped = false,
  onHide,
  need = [],
}: Props) {
  const ready =
    status.ok &&
    loginReady(status.value.ggLogin) &&
    need.every((c) => status.value.ggLogin.clis.includes(c));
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
  const login = status.value.ggLogin;
  const steps = loginSteps(login, need);
  const needed = need.length > 0 ? cliNames(need) : null;
  const found = cliNames(login.clis);
  return (
    <section className="guide login-guide" aria-labelledby={title}>
      <h2 id={title} className="login-title">
        {stopped && !login.running ? 'gg-login stopped' : 'Set up gg-login'}
      </h2>
      <p className="login-why">
        gg-login lets gg-eval use the Claude Code or Codex you&apos;re already signed in to, so
        grading and suggestions run on your own subscription. It runs on your computer, and gg-eval
        talks to it at 127.0.0.1.
      </p>
      <ol className="login-steps">
        <Step n={1} state={steps.node} title="Node.js 18 or later">
          gg-login runs on Node.js. <LinkButton href={NODE_URL}>Get Node.js</LinkButton>
        </Step>
        <Step
          n={2}
          state={steps.cli}
          title={
            steps.cli === 'done'
              ? `${found}, signed in`
              : `${needed ?? 'Claude Code or Codex'}, signed in`
          }
        >
          {steps.cli === 'now'
            ? needed
              ? `gg-login can't find ${needed}, which this run needs. Install it and sign in, then stop gg-login and start it again.`
              : "gg-login can't find either. Install one and sign in, then stop gg-login and start it again."
            : needed
              ? `This run needs ${needed}. Install it and sign in. gg-login finds it when it starts.`
              : 'Install either one and sign in. gg-login finds it when it starts.'}
        </Step>
        <Step n={3} state={steps.start} title="Start gg-login in a terminal and leave it open">
          <pre className="command">{login.start}</pre>
          <div className="guide-actions">
            <CopyButton text={login.start} label="Copy command" />
          </div>
        </Step>
        <Step
          n={4}
          state={steps.ready}
          title={ready ? `gg-login is running and found ${found}` : 'Ready to run evals'}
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
            <span className="muted login-poll">Looks again every few seconds.</span>
          </>
        )}
      </div>
    </section>
  );
}

const STATE_WORDS: Record<StepState, string> = {
  done: 'done',
  now: 'to do now',
  check: 'to check',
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
    <li className={`login-step ${state}`}>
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
