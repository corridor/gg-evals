import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RepoStore } from '../src/main/repos';
import type { Outcome } from '../src/shared/api';
import { CHANNELS } from '../src/shared/channels';
import type { WindowState } from '../src/shared/window';

type Handler = (event: unknown, ...args: unknown[]) => Promise<Outcome<unknown>>;
const handlers = vi.hoisted(() => new Map<string, Handler>());

vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, fn: Handler) => {
      handlers.set(channel, fn);
    },
  },
  BrowserWindow: { getFocusedWindow: () => null },
  clipboard: { writeText: () => Promise.resolve() },
  dialog: {},
  shell: {},
}));

const { ENGINE_TOO_OLD, killAll, MAX_ENGINES, registerIpc, runGoing, stopRun } = await import(
  '../src/main/ipc'
);

const fake = path.join(import.meta.dirname, 'fake-engine.mjs');
let dir: string;
let repo: string;
let log: string;
let env: Record<string, string> = {};
const states: WindowState[] = [];
const retries: unknown[][] = [];

beforeAll(() => {
  registerIpc({
    engine: () => ({
      file: process.execPath,
      args: [fake],
      env: { ...process.env, ...env },
      viaUv: false,
    }),
    repos: { allowed: (r: unknown) => (r === repo ? repo : null) } as unknown as RepoStore,
    trusted: () => true,
    onWindowState: (state) => states.push(state),
    ggLogin: {
      state: () => ({ state: 'ours', reason: null, output: [] }),
      retry: (...args: unknown[]) => {
        retries.push(args);
        return Promise.resolve({ state: 'starting', reason: null, output: [] });
      },
    },
  });
});

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-ipc-'));
  repo = path.join(dir, 'repo');
  fs.mkdirSync(repo);
  log = path.join(dir, 'starts.log');
  env = { FAKE_ENGINE_LOG: log, FAKE_ENGINE_DELAY_MS: '1500' };
});

afterEach(() => {
  killAll();
  fs.rmSync(dir, { recursive: true, force: true });
});

function invoke(channel: string, ...args: unknown[]): Promise<Outcome<unknown>> {
  const handler = handlers.get(channel);
  if (!handler) throw new Error(`no handler for ${channel}`);
  return handler({}, ...args);
}

/** A window that keeps what the main process sends it. */
function window() {
  const sent: [string, unknown][] = [];
  const sender = {
    send: (channel: string, payload: unknown) => sent.push([channel, payload]),
    isDestroyed: () => false,
  };
  const run = (...args: unknown[]) => {
    const handler = handlers.get(CHANNELS.run);
    if (!handler) throw new Error('no run handler');
    return handler({ sender }, ...args);
  };
  return { sent, run };
}

function starts(): string[][] {
  if (!fs.existsSync(log)) return [];
  return fs
    .readFileSync(log, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line) as string[]);
}

describe('ipc', () => {
  it('answers a repeat of a question still being answered from the same engine', async () => {
    const first = invoke(CHANNELS.suggest, repo, 'research', false);
    const again = invoke(CHANNELS.suggest, repo, 'research', true);
    const other = invoke(CHANNELS.suggest, repo, 'support', false);
    const statuses = [invoke(CHANNELS.status), invoke(CHANNELS.status)];
    const [a, b, c] = await Promise.all([first, again, other]);
    await Promise.all(statuses);
    expect(a.ok).toBe(true);
    expect(b).toBe(a);
    expect(c.ok).toBe(true);
    expect(
      starts()
        .map((argv) => argv[0])
        .sort(),
    ).toEqual(['status', 'suggest', 'suggest']);
    // Once answered, the same question starts an engine again.
    await invoke(CHANNELS.status);
    expect(starts().filter((argv) => argv[0] === 'status')).toHaveLength(2);
  });

  it(`refuses more than ${String(MAX_ENGINES)} engines at once as busy`, async () => {
    const pending = Array.from({ length: MAX_ENGINES }, (_, i) =>
      invoke(CHANNELS.suggest, repo, `agent ${String(i)}`, false),
    );
    expect(await invoke(CHANNELS.suggest, repo, 'one more', false)).toEqual({
      ok: false,
      reason: 'busy',
      error: expect.stringContaining('as many engines'),
    });
    expect(await invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1)).toMatchObject({
      reason: 'busy',
    });
    for (const outcome of await Promise.all(pending)) expect(outcome.ok).toBe(true);
    expect(starts()).toHaveLength(MAX_ENGINES);
    expect((await invoke(CHANNELS.status)).ok).toBe(true);
  });

  it('sends checked progress on its one channel, then returns the result', async () => {
    env = { FAKE_ENGINE_NOISE: '1' };
    const w = window();
    const outcome = await w.run(repo, 'simpleqa_verified', 'research', 3, null);
    expect(outcome.ok).toBe(true);
    expect(new Set(w.sent.map(([channel]) => channel))).toEqual(new Set([CHANNELS.onRunProgress]));
    expect(w.sent.map(([, p]) => p)).toEqual([
      { event: 'start', tasks: 3 },
      expect.objectContaining({ event: 'task', done: 1, tasks: 3 }),
      expect.objectContaining({ event: 'task', done: 2, tasks: 3 }),
      expect.objectContaining({ event: 'task', done: 3, tasks: 3, notAttempted: 1 }),
    ]);
  });

  it('passes on a task that failed and was run again, which is counted once', async () => {
    env = { FAKE_ENGINE_RETRY: '1' };
    const w = window();
    expect((await w.run(repo, 'browse_comp', 'research', 2, null)).ok).toBe(true);
    expect(w.sent.map(([, p]) => p)).toEqual([
      { event: 'start', tasks: 2 },
      expect.objectContaining({ done: 1, correct: 0, errors: 1 }),
      expect.objectContaining({ done: 1, correct: 1, errors: 0 }),
      expect.objectContaining({ done: 2, errors: 0 }),
    ]);
  });

  it('sends nothing more once a run is cancelled', async () => {
    env = { FAKE_ENGINE_TASK_MS: '100' };
    const w = window();
    const running = w.run(repo, 'browse_comp', 'research', 50, null);
    await new Promise((r) => setTimeout(r, 450));
    await invoke(CHANNELS.cancelRun);
    expect(await running).toMatchObject({ ok: false, reason: 'cancelled' });
    const count = w.sent.length;
    expect(count).toBeGreaterThan(0);
    await new Promise((r) => setTimeout(r, 300));
    expect(w.sent).toHaveLength(count);
  });

  it('says the engine is too old when it does not know --progress', async () => {
    env = { FAKE_ENGINE_OLD: '1', FAKE_ENGINE_LOG: log };
    const w = window();
    expect(await w.run(repo, 'simpleqa_verified', 'research', 3, null)).toEqual({
      ok: false,
      reason: 'engine',
      error: ENGINE_TOO_OLD,
    });
    // Not started again without the flag.
    expect(starts()).toHaveLength(1);
  });

  it('refuses a customer model it would not put on the command line, without starting the engine', async () => {
    const w = window();
    expect(await w.run(repo, 'tau2_retail', 'support', 3, 'openai/gpt-4.1 --full')).toMatchObject({
      ok: false,
      reason: 'invalid',
    });
    expect(starts()).toEqual([]);
    const ok = await w.run(repo, 'tau2_retail', 'support', 2, 'openai/gpt-4.1-2025-04-14');
    expect(ok).toMatchObject({ ok: true, value: { grader: null } });
    expect(starts()[0]).toContain('--user-model=openai/gpt-4.1-2025-04-14');
  });

  it('starts afresh after leaving a repository, not sharing the call being stopped', async () => {
    const left = invoke(CHANNELS.suggest, repo, 'research', false);
    await new Promise((r) => setTimeout(r, 200));
    await invoke(CHANNELS.leaveRepo, repo);
    const back = invoke(CHANNELS.suggest, repo, 'research', false);
    expect(back).not.toBe(left);
    expect(await left).toMatchObject({ ok: false, reason: 'cancelled' });
    expect((await back).ok).toBe(true);
  });

  it('passes on what the window reports only when it has the right shape and a folder it chose', () => {
    states.length = 0;
    const state = {
      canStart: true,
      canCancel: false,
      theme: 'dark',
      section: 'evals',
      folder: repo,
    };
    void invoke(CHANNELS.windowState, state);
    void invoke(CHANNELS.windowState, { ...state, folder: '/etc' });
    expect(() => invoke(CHANNELS.windowState, { ...state, section: 'settings' })).toThrow();
    expect(() => invoke(CHANNELS.windowState, 'state')).toThrow();
    expect(states).toEqual([state, { ...state, folder: null }]);
  });

  it('stops a running eval and waits for it, for a quit', async () => {
    env = { FAKE_ENGINE_TASK_MS: '100' };
    const running = window().run(repo, 'browse_comp', 'research', 50, null);
    await new Promise((r) => setTimeout(r, 450));
    expect(runGoing()).toBe(true);
    await stopRun();
    expect(runGoing()).toBe(false);
    expect(await running).toMatchObject({ ok: false, reason: 'cancelled' });
    await stopRun();
  });
});

describe('gg-login', () => {
  it("gives the window gg-login's state and starts it again, taking nothing from the window", async () => {
    expect(await invoke(CHANNELS.ggLogin, 'x')).toEqual({
      state: 'ours',
      reason: null,
      output: [],
    });
    expect(await invoke(CHANNELS.retryGgLogin, '--allow', 'https://site.example')).toEqual({
      state: 'starting',
      reason: null,
      output: [],
    });
    expect(retries).toEqual([[]]);
  });
});
