// Adding and checking keys over IPC, to the fake engine: who may ask, which commands are given a key, and that none is in
// an answer, an argument or an error.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RepoStore } from '../src/main/repos';
import type { Outcome, Status } from '../src/shared/api';
import { CHANNELS } from '../src/shared/channels';

type Handler = (event: unknown, ...args: unknown[]) => Promise<Outcome<unknown>>;
const handlers = vi.hoisted(() => new Map<string, Handler>());
vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, fn: Handler) => {
      handlers.set(channel, fn);
    },
  },
  BrowserWindow: {},
  clipboard: {},
  app: {},
  dialog: {},
  shell: {},
}));

const { registerIpc, killAll } = await import('../src/main/ipc');
const { Connections } = await import('../src/main/connections');
const { withKeys } = await import('../src/main/connect-ipc');

const KEY = 'sk-made-up-0123456789';
const fake = path.join(import.meta.dirname, 'fake-engine.mjs');
let dir: string;
let repo: string;
let trusted: boolean;
let readable: boolean;
let env: Record<string, string>;

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-connect-ipc-'));
  repo = path.join(dir, 'repo');
  fs.mkdirSync(repo);
  trusted = true;
  env = {
    FAKE_CLIS: 'none',
    FAKE_ENGINE_LOG: path.join(dir, 'argv'),
    FAKE_KEYS_FILE: path.join(dir, 'names'),
  };
  readable = true;
  connect();
});

/** The app as it opens, with what the file has. */
function connect() {
  const connections = new Connections(path.join(dir, 'connections.json'), {
    available: () => true,
    likely: () => true,
    encrypt: (t) => Buffer.from(Buffer.from(t).map((x) => x ^ 0x5a)),
    decrypt: (b) => {
      if (!readable) throw new Error('Error while decrypting');
      return Buffer.from(b.map((x) => x ^ 0x5a)).toString();
    },
  });
  registerIpc({
    engine: (command) => {
      const made = withKeys(
        { file: process.execPath, args: [fake], env: { ...process.env, ...env }, viaUv: false },
        command,
        connections,
      );
      // What any other program of the person's can read.
      expect(JSON.stringify([made.args, made.env])).not.toMatch(/sk-made-up|GG_EVAL_ONLY/);
      return made;
    },
    repos: { allowed: (r: unknown) => (r === repo ? repo : null) } as unknown as RepoStore,
    connections,
    trusted: () => trusted,
  });
}
afterEach(() => {
  killAll();
  fs.rmSync(dir, { recursive: true, force: true });
});

const invoke = async (channel: string, ...args: unknown[]) => {
  const outcome = await handlers.get(channel)?.({}, ...args);
  expect(JSON.stringify(outcome)).not.toContain(KEY);
  return outcome as Outcome<unknown>;
};
type Sent = Record<string, { key?: unknown; address?: string; held?: true }> | null;
const sentTo = (): Record<string, Sent> =>
  Object.fromEntries((lines('names') as unknown as [string, Sent][]).map(([c, sent]) => [c, sent]));
const lines = (name: string): string[][] =>
  fs.existsSync(path.join(dir, name))
    ? fs
        .readFileSync(path.join(dir, name), 'utf8')
        .split('\n')
        .filter(Boolean)
        .map((l) => JSON.parse(l) as string[])
    : [];
const SERVER = { id: null, name: 'Box', address: 'http://localhost:1/v1', model: 'm', key: KEY };

describe('connecting over IPC', () => {
  it("takes nothing from a page that isn't the app's", () => {
    trusted = false;
    for (const channel of [
      CHANNELS.saveKey,
      CHANNELS.saveServer,
      CHANNELS.removeConnection,
      CHANNELS.checkConnection,
    ])
      expect(() => handlers.get(channel)?.({}, 'openai', KEY, null)).toThrow(/unknown page/);
  });

  it('says only that a key is set and where from', async () => {
    env.FAKE_OPENAI_KEY = '1';
    const before = (await invoke(CHANNELS.status, null)) as { value: Status };
    expect(before.value.keys[0]).toMatchObject({ set: true, from: 'shell', insteadOf: null });
    expect(await invoke(CHANNELS.saveKey, 'openai', KEY, null)).toEqual({
      ok: true,
      value: 'saved',
    });
    const after = (await invoke(CHANNELS.status, null)) as { value: Status };
    expect(after.value.keys[0]).toMatchObject({ set: true, from: 'app', insteadOf: 'shell' });
    await invoke(CHANNELS.removeConnection, { kind: 'key', id: 'openai' });
    const gone = (await invoke(CHANNELS.status, null)) as { value: Status };
    expect(gone.value.keys[0]).toMatchObject({ set: true, from: 'shell', insteadOf: null });
  });

  it('gives keys only to the commands that ask a model, on stdin alone', async () => {
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    await invoke(CHANNELS.saveServer, SERVER);
    await invoke(CHANNELS.catalog);
    await invoke(CHANNELS.find, repo);
    await invoke(CHANNELS.add, repo, ['research']);
    await invoke(CHANNELS.results, repo);
    await invoke(CHANNELS.propose, repo);
    await invoke(CHANNELS.status, null);
    await invoke(CHANNELS.suggest, repo, 'research', false, 'openai/gpt-6.2-sol');
    await invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1, null, 'openai/x');
    await invoke(CHANNELS.checkConnection, { kind: 'key', id: 'openai' });
    const box = { address: SERVER.address, key: KEY };
    const all = { OPENAI: { key: KEY }, MY_BOX: box };
    expect(sentTo()).toEqual({
      ...{ catalog: null, find: null, add: null, results: null, propose: null },
      // Only which there are, and where.
      status: { OPENAI: { key: true }, MY_BOX: { ...box, key: true } },
      ...{ suggest: all, run: all, 'check-model': all },
    });
    expect(lines('argv')).toHaveLength(9);
    expect(JSON.stringify(lines('argv'))).not.toContain(KEY);
    expect(lines('argv').find((a) => a[1] === 'suggest')).toContain('--model=openai/gpt-6.2-sol');
  });

  it('gives a run in containers its key, and can still ask it to stop by the same way', async () => {
    const cleaned = path.join(dir, 'cleaned');
    env = { ...env, FAKE_ENGINE_TASK_MS: '60000', FAKE_ENGINE_CLEANED: cleaned };
    await invoke(CHANNELS.catalog);
    const how = { agentOn: 'api-key', runOn: 'api-key', agentChecked: false };
    const run = () =>
      invoke(CHANNELS.run, repo, 'terminal_bench_4_1_cpu', 'claude-code', 1, null, null, how);
    // Without a key, it says so itself.
    expect(await run()).toMatchObject({ error: expect.stringContaining('ANTHROPIC_API_KEY') });
    await invoke(CHANNELS.saveKey, 'anthropic', KEY, null);
    const running = run();
    while (sentTo().run === null) await new Promise((r) => setTimeout(r, 50));
    expect(sentTo().run).toEqual({ ANTHROPIC: { key: KEY } });
    expect(lines('argv').at(-1)).toContain('--stop-on-stdin');
    await new Promise((r) => setTimeout(r, 300));
    expect(fs.existsSync(cleaned)).toBe(false);
    await handlers.get(CHANNELS.cancelRun)?.({});
    expect(await running).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(fs.readFileSync(cleaned, 'utf8')).toBe('asked');
  }, 20_000);

  it('asks no provider or server but when it is told to check one', async () => {
    await invoke(CHANNELS.saveServer, SERVER);
    await invoke(CHANNELS.status, null);
    expect(lines('argv').map((a) => a[1])).toEqual(['status']);
    expect(await invoke(CHANNELS.checkConnection, { kind: 'server', id: 'my-box' })).toEqual({
      ok: true,
      value: { ok: true, said: 'The server answers, and has m.' },
    });
    expect(lines('argv').at(-1)).toEqual([
      '--keys-on-stdin',
      'check-model',
      '--json',
      '--',
      'openai-api/my-box/m',
    ]);
    expect(await invoke(CHANNELS.checkConnection, { kind: 'server', id: '--x' })).toMatchObject({
      ok: false,
      reason: 'invalid',
    });
    expect(lines('argv')).toHaveLength(2);
  });

  it('refuses what is wrong without repeating a key', async () => {
    for (const args of [
      ['nowhere', KEY, null],
      ['openai', `${KEY} ${KEY}`, null],
      ['deepseek', KEY, '--x'],
    ])
      expect(await invoke(CHANNELS.saveKey, ...args)).toMatchObject({
        ok: false,
        reason: 'invalid',
      });
    const plain = { ...SERVER, address: 'http://box.example.com/v1' };
    expect(await invoke(CHANNELS.saveServer, plain)).toMatchObject({
      ok: false,
      reason: 'invalid',
    });
    expect(await invoke(CHANNELS.saveServer, { ...SERVER, name: KEY.repeat(3) })).toMatchObject({
      ok: false,
    });
  });

  it("doesn't answer a check with what was said of the key before", async () => {
    env.FAKE_ENGINE_DELAY_MS = '300';
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    const target = { kind: 'key', id: 'openai' };
    const old = invoke(CHANNELS.checkConnection, target);
    await vi.waitFor(() => expect(lines('names')).toHaveLength(1), 5000);
    await invoke(CHANNELS.saveKey, 'openai', `${KEY}-next`, null);
    await Promise.all([old, invoke(CHANNELS.checkConnection, target)]);
    expect(lines('names').map((l) => (l as unknown as [string, Sent])[1]?.OPENAI?.key)).toEqual([
      KEY,
      `${KEY}-next`,
    ]);
  });

  it('has a key that it cannot read held back, not stood in for by the one in the shell', async () => {
    env.FAKE_OPENAI_KEY = '1';
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    readable = false;
    connect();
    const said = (await invoke(CHANNELS.status, null)) as { value: Status };
    expect(sentTo().status).toEqual({ OPENAI: { held: true } });
    expect(said.value.keys[0]).toMatchObject({ set: false, from: null });
    expect(said.value.keys[0]?.problem).toMatch(/uses no other in its place/);
    await invoke(CHANNELS.removeConnection, { kind: 'key', id: 'openai' });
    const after = (await invoke(CHANNELS.status, null)) as { value: Status };
    expect(after.value.keys[0]).toMatchObject({ set: true, from: 'shell' });
  });

  it("doesn't answer with a status from before a key was added", async () => {
    env.FAKE_ENGINE_DELAY_MS = '0';
    const old = invoke(CHANNELS.status, null);
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    const now = (await invoke(CHANNELS.status, null)) as { value: Status };
    expect(now.value.keys[0]?.set).toBe(true);
    await old;
    expect(lines('argv')).toHaveLength(2);
  });
});
