import type { Outcome, Status } from '../shared/api';

type Login = Status['ggLogin'];

export const CLI_NAMES: Record<string, string> = { claude: 'Claude Code', codex: 'Codex' };

export const cliNames = (clis: string[]): string =>
  clis.map((c) => CLI_NAMES[c] ?? c).join(' and ');

/** gg-login can grade and suggest: it is running and has found Claude Code or Codex. */
export const loginReady = (login: Login): boolean => login.running && login.clis.length > 0;

/** Whether the engine answered and gg-login is ready; null while the first check is still out. */
export function readyFrom(status: Outcome<Status> | null): boolean | null {
  if (status === null) return null;
  return status.ok && loginReady(status.value.ggLogin);
}

/**
 * Where each step of setting up gg-login stands, as far as the engine's status can tell. Before gg-login answers,
 * neither Node.js nor the CLIs can be seen, so those two are left for the person to check.
 */
export type StepState = 'done' | 'now' | 'check' | 'later';

export interface LoginSteps {
  node: StepState;
  cli: StepState;
  start: StepState;
  ready: StepState;
}

/** `need`: the CLIs a run needs in particular, where either won't do. */
export function loginSteps(login: Login, need: string[] = []): LoginSteps {
  if (!login.running) return { node: 'check', cli: 'check', start: 'now', ready: 'later' };
  // A running gg-login means Node.js is there.
  if (login.clis.length === 0 || !need.every((c) => login.clis.includes(c)))
    return { node: 'done', cli: 'now', start: 'done', ready: 'later' };
  return { node: 'done', cli: 'done', start: 'done', ready: 'done' };
}

export const FIRST_POLL_MS = 3000;
const LAST_POLL_MS = 15000;

/** The wait before the next look, a little longer each time nothing has changed. */
export const nextPoll = (ms: number): number => Math.min(LAST_POLL_MS, Math.round(ms * 1.5));

interface PollOptions {
  /** Whether the window is out of sight, when there is no one to show a change to. */
  hidden: () => boolean;
  /** Calls back when the window comes into sight again; gives back what stops that. */
  onShow: (then: () => void) => () => void;
}

/**
 * Calls `check` every few seconds, backing off, and never while one is still out. It pauses while the window is
 * hidden and looks again as soon as it is shown. Gives back what stops it.
 */
export function poll(check: () => Promise<unknown>, { hidden, onShow }: PollOptions): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let pending = false;
  let stopped = false;
  let wait = FIRST_POLL_MS;
  const schedule = () => {
    if (!stopped && !hidden()) timer = setTimeout(look, wait);
  };
  const look = () => {
    timer = undefined;
    if (stopped || hidden()) return;
    pending = true;
    void check()
      .catch(() => undefined)
      .then(() => {
        pending = false;
        wait = nextPoll(wait);
        schedule();
      });
  };
  const off = onShow(() => {
    if (stopped || pending) return;
    clearTimeout(timer);
    wait = FIRST_POLL_MS;
    look();
  });
  schedule();
  return () => {
    stopped = true;
    clearTimeout(timer);
    off();
  };
}

/**
 * What to say once gg-login, ready earlier in the session, isn't: that it stopped only when it is no longer running.
 * Null while it is ready. `recheck` when what to do is look again rather than set gg-login up.
 */
export function lostText(status: Outcome<Status>): { say: string; recheck: boolean } | null {
  const kept = "What you've chosen is kept.";
  if (!status.ok)
    return {
      say: `The engine didn't answer when the app checked on gg-login. ${kept}`,
      recheck: true,
    };
  const login = status.value.ggLogin;
  if (!login.running)
    return {
      say: `gg-login stopped, so it can't suggest evals or grade runs. ${kept}`,
      recheck: false,
    };
  if (login.clis.length === 0)
    return {
      say: `gg-login is running but can't find Claude Code or Codex any more, so it can't suggest evals or grade runs. ${kept}`,
      recheck: false,
    };
  return null;
}
