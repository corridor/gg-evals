import { type ReactNode, useEffect, useId, useRef } from 'react';
import type { Outcome, Status } from '../shared/api';
import type { GgLoginService } from '../shared/gg-login';
import { CheckIcon, ChevronIcon } from './icons';
import {
  cliNames,
  loginReady,
  loginSteps,
  poll,
  type StepState,
  serviceTitle,
} from './login-steps';
import { CopyButton, Failure } from './ui';

interface Props {
  status: Outcome<Status>;
  /** gg-login as the app keeps it running. */
  service: GgLoginService;
  /** Starts gg-login again from nothing. */
  onRetry: () => void;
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
 * Getting gg-login ready: the person signs in to Claude Code or Codex, and gg-eval runs gg-login. Each step ticks
 * itself off as the engine's status shows it done. While a step is left, it looks again every few seconds.
 */
export function LoginGuide({
  status,
  service,
  onRetry,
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
  const steps = loginSteps(login, service, need);
  const needed = need.length > 0 ? cliNames(need) : null;
  const found = cliNames(login.clis);
  // Only a gg-login of gg-eval's own can be started again from here; one the person started is theirs to restart.
  const ours = service.state === 'ours';
  const failed = service.state === 'failed' && !login.running;
  return (
    <section className="guide login-guide" aria-labelledby={title}>
      <h2 id={title} className="login-title">
        {stopped && !login.running ? 'gg-login stopped' : 'Set up gg-login'}
      </h2>
      <p className="login-why">
        gg-login lets gg-eval use the Claude Code or Codex you&apos;re already signed in to, so
        grading and suggestions run on your own subscription. gg-eval runs it for you, on this
        computer only.
      </p>
      <ol className="login-steps">
        <Step
          n={1}
          state={steps.cli}
          title={
            steps.cli === 'done'
              ? `${found}, signed in`
              : `${needed ?? 'Claude Code or Codex'}, signed in`
          }
          live
        >
          {steps.cli === 'now' ? (
            <>
              {needed
                ? `gg-login can't find ${needed}, which this run needs. Install it and sign in`
                : "gg-login can't find either. Install one and sign in"}
              {ours ? ', then look again.' : ', then stop gg-login and start it again.'}
              {ours && (
                <div className="guide-actions">
                  <button type="button" className="pill" onClick={onRetry}>
                    Look again
                  </button>
                </div>
              )}
            </>
          ) : needed ? (
            `This run needs ${needed}. Install it and sign in. gg-login finds it when it starts.`
          ) : (
            'Install either one and sign in. gg-login finds it when it starts.'
          )}
        </Step>
        <Step n={2} state={steps.service} title={serviceTitle(login, service)} live>
          {failed && (
            <>
              {service.reason}
              <div className="guide-actions">
                <button type="button" className="pill" onClick={onRetry}>
                  Try again
                </button>
              </div>
              <details className="disclosure login-details">
                <summary className="pill">
                  Details
                  <ChevronIcon />
                </summary>
                {service.output.length > 0 && (
                  <>
                    <p>What gg-login said:</p>
                    <pre className="command">{service.output.join('\n')}</pre>
                  </>
                )}
                <p>
                  To start gg-login yourself instead, run this in a terminal and leave it open. It
                  needs Node.js 18 or later.
                </p>
                <pre className="command">{login.start}</pre>
                <div className="guide-actions">
                  <CopyButton text={login.start} label="Copy command" />
                </div>
              </details>
            </>
          )}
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
  busy: 'in progress',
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
        {state !== 'done' && children && <div className="step-more">{children}</div>}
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
