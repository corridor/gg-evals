import { type ReactNode, useEffect, useRef } from 'react';
import { CLIS, type CliName, type Status } from '../shared/api';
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
import { LinkButton } from './ui';

const INSTALL_URLS: Record<CliName, string> = {
  claude: 'https://code.claude.com/docs/en/setup',
  codex: 'https://developers.openai.com/codex/cli',
};

/**
 * Setting up Claude Code or Codex step by step, each step ticking itself off as the engine's status shows it done.
 * `need`: the CLIs to set up in particular, where either won't do.
 */
export function CliSteps({ clis, need = [] }: { clis: Status['clis']; need?: CliName[] }) {
  const ready = setUp(clis, need);
  const steps = setupSteps(clis, need);
  // What is needed, or either.
  const wanted = need.length > 0 ? need : [...CLIS];
  const found = foundClis(clis).filter((c) => wanted.includes(c));
  const missing = wanted.filter((c) => !found.includes(c));
  const signedOut = found.filter((c) => clis[c].signedIn === false);
  const usable = usableClis(clis).filter((c) => wanted.includes(c));
  const known = usable.every((c) => clis[c].signedIn);
  return (
    <>
      <p className="connect-note">
        gg-eval runs the Claude Code or Codex you&apos;re signed in to, on your computer, so what it
        does is on your own subscription.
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
        <Step n={3} state={steps.ready} title={ready ? `${cliNames(usable)} ready` : 'Ready'} live>
          This turns green on its own.
        </Step>
      </ol>
    </>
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
export function usePolling(active: boolean, look: () => Promise<void>) {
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
