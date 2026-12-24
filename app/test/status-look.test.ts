import { describe, expect, it, vi } from 'vitest';
import { lookOnReturn, statusLooks } from '../src/renderer/status-look';
import type { Outcome, Status } from '../src/shared/api';

const answer = (version: string): Outcome<Status> => {
  const none = { found: false, version: null, signedIn: null, billing: null };
  return {
    ok: true,
    value: {
      version,
      clis: { claude: none, codex: none },
      agentKeyProblem: null,
      keys: [],
      local: [],
    },
  };
};

describe('lookOnReturn', () => {
  it('looks each time the window is come back to, until it is stopped', () => {
    const window = new EventTarget();
    const look = vi.fn();
    const stop = lookOnReturn(window, look);
    window.dispatchEvent(new Event('focus'));
    window.dispatchEvent(new Event('focus'));
    expect(look).toHaveBeenCalledTimes(2);
    stop();
    window.dispatchEvent(new Event('focus'));
    expect(look).toHaveBeenCalledTimes(2);
  });
});

describe('statusLooks', () => {
  const held = () => {
    const settle = new Map<string | null, (outcome: Outcome<Status>) => void>();
    const ask = vi.fn(
      (repo: string | null) =>
        new Promise<Outcome<Status>>((resolve) => {
          settle.set(repo, resolve);
        }),
    );
    return { ask, settle };
  };

  it('asks about the repository it is given, once at a time', async () => {
    const { ask, settle } = held();
    const told: Outcome<Status>[] = [];
    const look = statusLooks(ask, (outcome) => told.push(outcome));
    const both = [look('/a'), look('/a')];
    expect(ask.mock.calls).toEqual([['/a']]);
    settle.get('/a')?.(answer('a'));
    await Promise.all(both);
    expect(told).toEqual([answer('a')]);
    void look('/a');
    expect(ask).toHaveBeenCalledTimes(2);
  });

  it('asks again after something changed, and drops the answer from before', async () => {
    const out: ((outcome: Outcome<Status>) => void)[] = [];
    const told: Outcome<Status>[] = [];
    const look = statusLooks(
      () => new Promise((resolve) => out.push(resolve)),
      (outcome) => told.push(outcome),
    );
    const before = look('/a');
    const after = look('/a', true);
    expect(out).toHaveLength(2);
    out[1]?.(answer('after'));
    await after;
    out[0]?.(answer('before'));
    await before;
    expect(told).toEqual([answer('after')]);
  });

  it('drops the answer about a repository that was left', async () => {
    const { ask, settle } = held();
    const told: Outcome<Status>[] = [];
    const look = statusLooks(ask, (outcome) => told.push(outcome));
    const before = look('/a');
    const after = look('/b');
    settle.get('/b')?.(answer('b'));
    await after;
    settle.get('/a')?.(answer('a'));
    await before;
    expect(told).toEqual([answer('b')]);
  });
});
