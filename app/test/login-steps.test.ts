import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  cliNames,
  FIRST_POLL_MS,
  loginSteps,
  lostText,
  nextPoll,
  poll,
  readyFrom,
  serviceTitle,
} from '../src/renderer/login-steps';
import type { GgLoginService } from '../src/shared/gg-login';

const login = (running: boolean, clis: string[] = []) => ({ running, clis, start: 'node x' });

describe('loginSteps', () => {
  const service = (state: GgLoginService['state']): GgLoginService => ({
    state,
    reason: state === 'failed' ? 'It stopped 6 times in a row.' : null,
    output: [],
  });

  it("leaves the CLIs to check while gg-eval starts gg-login, as they can't be seen before", () => {
    expect(loginSteps(login(false), service('starting'))).toEqual({
      cli: 'check',
      service: 'busy',
    });
    // Started, but the engine hasn't seen it yet.
    expect(loginSteps(login(false), service('ours'))).toEqual({ cli: 'check', service: 'busy' });
  });

  it("asks the person to act on gg-login only once gg-eval couldn't start it", () => {
    expect(loginSteps(login(false), service('failed'))).toEqual({ cli: 'check', service: 'now' });
  });

  it('points at the CLIs when gg-login runs without either', () => {
    expect(loginSteps(login(true), service('ours'))).toEqual({ cli: 'now', service: 'done' });
  });

  it('waits on the CLI a run needs when gg-login has found only the other', () => {
    expect(loginSteps(login(true, ['codex']), service('theirs'), ['claude'])).toEqual({
      cli: 'now',
      service: 'done',
    });
    expect(loginSteps(login(true, ['codex', 'claude']), service('ours'), ['claude']).cli).toBe(
      'done',
    );
  });

  it('ticks both steps off once gg-login has found one', () => {
    expect(loginSteps(login(true, ['codex']), service('ours'))).toEqual({
      cli: 'done',
      service: 'done',
    });
  });
});

describe('serviceTitle', () => {
  const s = (state: GgLoginService['state']): GgLoginService => ({
    state,
    reason: null,
    output: [],
  });
  it('says who started gg-login, once it runs', () => {
    expect(serviceTitle(login(true), s('ours'))).toBe('gg-login is running, started by gg-eval');
    expect(serviceTitle(login(true), s('theirs'))).toBe('Using the gg-login already running');
  });

  it("says it is starting, or that it couldn't", () => {
    expect(serviceTitle(login(false), s('starting'))).toBe('Starting gg-login…');
    expect(serviceTitle(login(false), s('ours'))).toBe('Starting gg-login…');
    expect(serviceTitle(login(false), s('failed'))).toBe("Couldn't start gg-login");
  });
});

describe('readyFrom', () => {
  it('is ready only when gg-login runs and has found a CLI', () => {
    const status = (running: boolean, clis: string[]) => ({
      ok: true as const,
      value: { version: '1', ggLogin: login(running, clis) },
    });
    expect(readyFrom(null)).toBeNull();
    expect(readyFrom(status(true, ['claude']))).toBe(true);
    expect(readyFrom(status(true, []))).toBe(false);
    expect(readyFrom(status(false, []))).toBe(false);
    expect(readyFrom({ ok: false, reason: 'failed', message: 'x', detail: null } as never)).toBe(
      false,
    );
  });

  it('names what gg-login found', () => {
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
  const ok = (running: boolean, clis: string[]) => ({
    ok: true as const,
    value: { version: '1', ggLogin: login(running, clis) },
  });

  it('says gg-login stopped only when it is no longer running', () => {
    expect(lostText(ok(false, []))?.say).toMatch(/^gg-login stopped/);
  });

  it('says gg-login lost its CLI when it runs without one', () => {
    const lost = lostText(ok(true, []));
    expect(lost?.say).toMatch(/can't find Claude Code or Codex/);
    expect(lost?.say).not.toMatch(/stopped/);
  });

  it("says the engine didn't answer when the check failed", () => {
    const lost = lostText({ ok: false, reason: 'failed', message: 'x', detail: null } as never);
    expect(lost?.say).toMatch(/engine didn't answer/);
    expect(lost?.say).not.toMatch(/stopped/);
    expect(lost?.recheck).toBe(true);
  });

  it('says nothing once gg-login is ready', () => {
    expect(lostText(ok(true, ['claude']))).toBeNull();
  });
});
