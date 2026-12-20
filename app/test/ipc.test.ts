import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RepoStore } from '../src/main/repos';
import type { Outcome } from '../src/shared/api';
import { CHANNELS } from '../src/shared/channels';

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

const { killAll, MAX_ENGINES, registerIpc } = await import('../src/main/ipc');

const fake = path.join(import.meta.dirname, 'fake-engine.mjs');
let dir: string;
let repo: string;
let log: string;
let env: Record<string, string> = {};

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

  it('starts afresh after leaving a repository, not sharing the call being stopped', async () => {
    const left = invoke(CHANNELS.suggest, repo, 'research', false);
    await new Promise((r) => setTimeout(r, 200));
    await invoke(CHANNELS.leaveRepo, repo);
    const back = invoke(CHANNELS.suggest, repo, 'research', false);
    expect(back).not.toBe(left);
    expect(await left).toMatchObject({ ok: false, reason: 'cancelled' });
    expect((await back).ok).toBe(true);
  });
});
