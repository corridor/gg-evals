import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  cliNames,
  FIRST_POLL_MS,
  lostText,
  nextPoll,
  poll,
  readyFrom,
  setupSteps,
} from '../src/renderer/cli-setup';
import type { CliStatus, Outcome, Status } from '../src/shared/api';

const ABSENT: CliStatus = { found: false, version: null, signedIn: null, billing: null };
const IN: CliStatus = { found: true, version: '1', signedIn: true, billing: 'plan' };
const OUT: CliStatus = { ...IN, signedIn: false };
const UNKNOWN: CliStatus = { ...IN, signedIn: null };
const ok = (claude: CliStatus, codex: CliStatus): Outcome<Status> => ({
  ok: true,
  value: { version: '1', clis: { claude, codex }, agentKeyProblem: null, keys: [], local: [] },
});

describe('setupSteps', () => {
  it('starts with installing one', () => {
    expect(setupSteps({ claude: ABSENT, codex: ABSENT })).toEqual({
      install: 'now',
      signIn: 'later',
      ready: 'later',
    });
  });

  it('goes on to signing in', () => {
    expect(setupSteps({ claude: OUT, codex: ABSENT })).toEqual({
      install: 'done',
      signIn: 'now',
      ready: 'later',
    });
  });

  it('waits on the CLI a run needs when only the other can be used', () => {
    expect(setupSteps({ claude: ABSENT, codex: IN }, ['claude']).install).toBe('now');
    expect(setupSteps({ claude: OUT, codex: IN }, ['claude']).signIn).toBe('now');
    expect(setupSteps({ claude: IN, codex: ABSENT }, ['claude']).ready).toBe('done');
    expect(setupSteps({ claude: IN, codex: ABSENT }, ['claude', 'codex']).install).toBe('now');
  });

  it("ticks every step off for one that can be used, or whose sign-in couldn't be told", () => {
    for (const codex of [IN, UNKNOWN])
      expect(Object.values(setupSteps({ claude: ABSENT, codex }))).toEqual([
        'done',
        'done',
        'done',
      ]);
  });
});

describe('readyFrom', () => {
  it('is ready when either can be used', () => {
    expect(readyFrom(null)).toBeNull();
    expect(readyFrom(ok(ABSENT, IN))).toBe(true);
    expect(readyFrom(ok(UNKNOWN, ABSENT))).toBe(true);
    expect(readyFrom(ok(OUT, ABSENT))).toBe(false);
    expect(readyFrom(ok(ABSENT, ABSENT))).toBe(false);
    expect(readyFrom({ ok: false, reason: 'engine', error: 'x' })).toBe(false);
  });

  it('names them', () => {
    expect(cliNames(['claude', 'codex'])).toBe('Claude Code and Codex');
    expect(cliNames(['codex'])).toBe('Codex');
  });
});

describe('poll', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  const watch = () => {
    let hidden = false;
    let show = () => {};
    return {
      options: {
        hidden: () => hidden,
        onShow: (then: () => void) => {
          show = then;
          return () => {
            show = () => {};
          };
        },
      },
      hide: (h: boolean) => {
        hidden = h;
        if (!h) show();
      },
    };
  };

  it('looks every few seconds, a little later each time', async () => {
    const check = vi.fn(() => Promise.resolve());
    const stop = poll(check, watch().options);
    await vi.advanceTimersByTimeAsync(FIRST_POLL_MS - 1);
    expect(check).toHaveBeenCalledTimes(0);
    await vi.advanceTimersByTimeAsync(1);
    expect(check).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(nextPoll(FIRST_POLL_MS));
    expect(check).toHaveBeenCalledTimes(2);
    stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(check).toHaveBeenCalledTimes(2);
  });

  it('backs off to a look every 15 seconds at most', () => {
    let ms = FIRST_POLL_MS;
    for (let i = 0; i < 20; i++) ms = nextPoll(ms);
    expect(ms).toBe(15_000);
  });

  it('waits for a look still out before it schedules the next', async () => {
    let settle = () => {};
    const check = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          settle = resolve;
        }),
    );
    const w = watch();
    poll(check, w.options);
    await vi.advanceTimersByTimeAsync(FIRST_POLL_MS);
    await vi.advanceTimersByTimeAsync(60_000);
    // Coming back to the window doesn't start a second one either.
    w.hide(false);
    expect(check).toHaveBeenCalledTimes(1);
    settle();
    await vi.advanceTimersByTimeAsync(nextPoll(FIRST_POLL_MS));
    expect(check).toHaveBeenCalledTimes(2);
  });

  it('pauses while the window is hidden and looks as soon as it is shown', async () => {
    const check = vi.fn(() => Promise.resolve());
    const w = watch();
    poll(check, w.options);
    w.hide(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(check).toHaveBeenCalledTimes(0);
    w.hide(false);
    expect(check).toHaveBeenCalledTimes(1);
  });

  it('keeps looking after a look fails', async () => {
    const check = vi.fn(() => Promise.reject(new Error('no')));
    poll(check, watch().options);
    await vi.advanceTimersByTimeAsync(FIRST_POLL_MS + nextPoll(FIRST_POLL_MS));
    expect(check).toHaveBeenCalledTimes(2);
  });
});

describe('lostText', () => {
  it('says which one is signed out', () => {
    expect(lostText(ok(OUT, ABSENT))?.say).toMatch(/^You're signed out of Claude Code, so/);
  });

  it('says when neither is there any more', () => {
    expect(lostText(ok(ABSENT, ABSENT))?.say).toMatch(/aren't on this computer any more/);
  });

  it("says that it couldn't check when the check failed", () => {
    const lost = lostText({ ok: false, reason: 'engine', error: 'x' });
    expect(lost?.say).toMatch(/couldn't check on Claude Code and Codex/);
    expect(lost?.recheck).toBe(true);
  });

  it('says nothing while one can be used', () => {
    expect(lostText(ok(IN, OUT))).toBeNull();
  });
});
