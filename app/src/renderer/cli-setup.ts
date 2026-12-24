import { CLIS, type CliName, type Outcome, type Status } from '../shared/api';

type Clis = Status['clis'];

export const CLI_NAMES: Record<CliName, string> = { claude: 'Claude Code', codex: 'Codex' };

export const cliNames = (clis: CliName[], between = 'and'): string =>
  clis.map((c) => CLI_NAMES[c]).join(` ${between} `);

export const foundClis = (clis: Clis): CliName[] => CLIS.filter((c) => clis[c].found);

/** The CLIs that can grade and suggest: installed, and not known to be signed out. */
export const usableClis = (clis: Clis): CliName[] =>
  CLIS.filter((c) => clis[c].found && clis[c].signedIn !== false);

/** Whether the engine answered and has a CLI to use; null while the first check is still out. */
export function readyFrom(status: Outcome<Status> | null): boolean | null {
  if (status === null) return null;
  return status.ok && usableClis(status.value.clis).length > 0;
}

/** Whether the CLIs a run needs in particular can be used, or any one of them when it needs none in particular. */
export function setUp(clis: Clis, need: CliName[] = []): boolean {
  const usable = usableClis(clis);
  return need.length > 0 ? need.every((c) => usable.includes(c)) : usable.length > 0;
}

export type StepState = 'done' | 'now' | 'later';

/** Where each step of setting up Claude Code or Codex stands. */
export interface SetupSteps {
  install: StepState;
  signIn: StepState;
  ready: StepState;
}

/** `need`: the CLIs a run needs in particular, where either won't do. */
export function setupSteps(clis: Clis, need: CliName[] = []): SetupSteps {
  if (setUp(clis, need)) return { install: 'done', signIn: 'done', ready: 'done' };
  const found = foundClis(clis);
  const installed = need.length > 0 ? need.every((c) => found.includes(c)) : found.length > 0;
  return installed
    ? { install: 'done', signIn: 'now', ready: 'later' }
    : { install: 'now', signIn: 'later', ready: 'later' };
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
 * What to say once Claude Code and Codex, one of which could be used earlier in the session, can't be. Null while one
 * can. `recheck` when what to do is look again rather than set one up. `others`: whether another model is connected.
 */
export function lostText(
  status: Outcome<Status>,
  others = false,
): { say: string; recheck: boolean } | null {
  const kept = "What you've chosen is kept.";
  if (!status.ok)
    return {
      say: `The engine didn't answer when the app checked on Claude Code and Codex. ${kept}`,
      recheck: true,
    };
  if (readyFrom(status)) return null;
  const found = foundClis(status.value.clis);
  const why =
    found.length > 0
      ? `You're signed out of ${cliNames(found)}`
      : "Claude Code and Codex aren't on this computer any more";
  const now = others
    ? 'so choose another model to grade, from those you connected'
    : "so gg-eval can't suggest evals or grade runs";
  return { say: `${why}, ${now}. ${kept}`, recheck: false };
}
