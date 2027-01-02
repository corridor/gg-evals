// Adding and checking keys over IPC, to the fake engine: who may ask, which commands are given a key, and that none is in
// an answer, an argument or an error.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { RepoStore } from '../src/main/repos';
import type { ModelLists, Outcome, Status } from '../src/shared/api';
import { CHANNELS } from '../src/shared/channels';

type Handler = (event: unknown, ...args: unknown[]) => Promise<Outcome<unknown>>;
const handlers = vi.hoisted(() => new Map<string, Handler>());
/** The question about a server that isn't on this computer: what it was asked, and what the person answers. */
const asked = vi.hoisted(() => ({
  options: [] as {
    message: string;
    detail: string;
    buttons: string[];
    defaultId: number;
    cancelId: number;
  }[],
  windows: [] as unknown[],
  answer: 0,
  /** While set, the question stays open until it settles. */
  open: null as Promise<void> | null,
}));

vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, fn: Handler) => {
      handlers.set(channel, fn);
    },
  },
  BrowserWindow: { getFocusedWindow: () => ({ window: true }) },
  clipboard: {},
  app: {},
  dialog: {
    showMessageBox: async (window: unknown, options: (typeof asked.options)[number]) => {
      asked.windows.push(window);
      asked.options.push(options);
      const response = asked.answer;
      await asked.open;
      return { response };
    },
  },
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
  asked.options.length = 0;
  asked.windows.length = 0;
  asked.answer = 0;
  asked.open = null;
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
    engine: (command, trying) => {
      const made = withKeys(
        { file: process.execPath, args: [fake], env: { ...process.env, ...env }, viaUv: false },
        command,
        connections,
        trying,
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
const asksOnce = async (model: string | null) => {
  await invoke(CHANNELS.tryAgent, repo, 'research', 'Hi?', model);
  return sentTo().try;
};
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
    await invoke(CHANNELS.add, repo, [{ name: 'research', id: 'a'.repeat(64) }]);
    await invoke(CHANNELS.results, repo);
    await invoke(CHANNELS.propose, repo);
    await invoke(CHANNELS.status, null);
    await invoke(CHANNELS.suggest, repo, 'research', false, 'openai/gpt-6.2-sol');
    await invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1, null, 'openai/x');
    await invoke(CHANNELS.checkConnection, { kind: 'key', id: 'openai' });
    await invoke(CHANNELS.models, repo);
    const box = { address: SERVER.address, key: KEY };
    const all = { OPENAI: { key: KEY }, MY_BOX: box };
    expect(sentTo()).toEqual({
      ...{ catalog: null, find: null, add: null, results: null, propose: null },
      // Only which there are, and where.
      status: { OPENAI: { key: true }, MY_BOX: { ...box, key: true } },
      ...{ suggest: all, run: all, 'check-model': all, models: all },
    });
    expect(lines('argv')).toHaveLength(11);
    expect(JSON.stringify(lines('argv'))).not.toContain(KEY);
    expect(lines('argv').find((a) => a[1] === 'suggest')).toContain('--model=openai/gpt-6.2-sol');
  });

  it('gives them for one question only when the agent is put on a model', async () => {
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    expect(await asksOnce(null)).toBeNull();
    expect(await asksOnce('openai/gpt-4.1')).toEqual({ OPENAI: { key: KEY } });
    expect(JSON.stringify(lines('argv'))).not.toContain(KEY);
  });

  it('checks a key before it is saved, and keeps out only one that is wrong', async () => {
    const keys = async () =>
      ((await invoke(CHANNELS.status, null)) as { value: Status }).value.added?.keys.length;
    env.FAKE_CHECK = 'fail';
    expect(await invoke(CHANNELS.saveKey, 'openai', KEY, null)).toMatchObject({
      ok: false,
      error: expect.stringContaining("didn't accept this key, so it wasn't saved"),
    });
    expect(sentTo()['check-model']).toEqual({ OPENAI: { key: KEY } });
    expect(await keys()).toBe(0);
    expect(sentTo().status).toBeNull();
    // An engine or a provider that doesn't answer isn't a no.
    env.FAKE_CHECK = 'crash';
    expect(await invoke(CHANNELS.saveKey, 'openai', KEY, null)).toMatchObject({ ok: true });
    expect(await keys()).toBe(1);
  });

  it('leaves a key out that was removed or replaced while it was checked', async () => {
    const saved = async () =>
      ((await invoke(CHANNELS.status, null)) as { value: Status }).value.added?.keys.length;
    const checks = () => lines('argv').filter((a) => a.includes('check-model')).length;
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    env.FAKE_ENGINE_DELAY_MS = '300';
    const slow = invoke(CHANNELS.saveKey, 'openai', `${KEY}-slow`, null);
    await vi.waitFor(() => expect(checks()).toBe(2), 5000);
    // The saved key is checked as itself meanwhile.
    await invoke(CHANNELS.checkConnection, { kind: 'key', id: 'openai' });
    expect(sentTo()['check-model']).toEqual({ OPENAI: { key: KEY } });
    await slow;
    const removed = invoke(CHANNELS.saveKey, 'openai', `${KEY}-late`, null);
    await vi.waitFor(() => expect(checks()).toBe(4), 5000);
    await invoke(CHANNELS.removeConnection, { kind: 'key', id: 'openai' });
    expect(await removed).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(await saved()).toBe(0);
    const first = invoke(CHANNELS.saveKey, 'openai', `${KEY}-first`, null);
    const second = invoke(CHANNELS.saveKey, 'openai', `${KEY}-second`, null);
    expect(await first).toMatchObject({ reason: 'cancelled' });
    expect(await second).toMatchObject({ ok: true });
    await invoke(CHANNELS.checkConnection, { kind: 'key', id: 'openai' });
    expect(sentTo()['check-model']).toEqual({ OPENAI: { key: `${KEY}-second` } });
  });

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

  it('asks for the models there are now once, and again after a key changes or a list fails', async () => {
    const asked = () => lines('argv').filter((a) => a.includes('models')).length;
    const models = async () =>
      ((await invoke(CHANNELS.models, repo)) as { value: ModelLists }).value.keys;
    expect(await models()).toEqual({});
    expect(await models()).toEqual({});
    expect(asked()).toBe(1);
    env.FAKE_LISTS = 'fail';
    await invoke(CHANNELS.saveKey, 'openai', KEY, null);
    expect(await models()).toEqual({});
    delete env.FAKE_LISTS;
    expect((await models()).openai?.[0]).toBe('openai/gpt-9-sol');
    await models();
    expect(asked()).toBe(3);
    // One that is still coming is from before the change, so it isn't kept.
    await invoke(CHANNELS.saveKey, 'openai', `${KEY}-next`, null);
    env.FAKE_ENGINE_DELAY_MS = '300';
    const old = invoke(CHANNELS.models, repo);
    await vi.waitFor(() => expect(asked()).toBe(4), 5000);
    await invoke(CHANNELS.removeConnection, { kind: 'key', id: 'openai' });
    // Asked for while the old one is still coming.
    expect(await models()).toEqual({});
    await old;
    expect(await models()).toEqual({});
    expect(await invoke(CHANNELS.models, '/elsewhere')).toMatchObject({ reason: 'invalid' });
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
    await vi.waitFor(() => expect(lines('names')).toHaveLength(2), 5000);
    await invoke(CHANNELS.saveKey, 'openai', `${KEY}-next`, null);
    await Promise.all([old, invoke(CHANNELS.checkConnection, target)]);
    expect(lines('names').map((l) => (l as unknown as [string, Sent])[1]?.OPENAI?.key)).toEqual([
      // Each is checked as it is saved too.
      ...[KEY, KEY],
      ...[`${KEY}-next`, `${KEY}-next`],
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
    expect(said.value.keys[0]?.problem).toMatch(
      /can't read this saved key any more.*one from your shell isn't used either/,
    );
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
    expect(lines('argv').filter((a) => a.includes('status'))).toHaveLength(2);
  });
});

describe('a server that is not on this computer', () => {
  const REMOTE = { ...SERVER, name: 'Work', address: 'https://models.example.com/v1' };
  const YES = 0;
  const NO = 1;
  const servers = async () =>
    ((await invoke(CHANNELS.status, null)) as { value: Status }).value.added?.servers ?? [];

  it('is saved once the person agrees, after a question in the window that names its host', async () => {
    expect(await invoke(CHANNELS.saveServer, REMOTE)).toEqual({ ok: true, value: 'saved' });
    expect(asked.windows).toEqual([{ window: true }]);
    const [question] = asked.options;
    expect(question?.message).toBe('Send data to models.example.com?');
    expect(question?.detail).toBe(
      "Runs that use this server send it the eval's questions and your agent's answers. " +
        "Suggesting evals with it sends up to 8 of your agent's files. Only add a server you trust.",
    );
    expect(question).toMatchObject({
      buttons: ['Use This Server', 'Cancel'],
      defaultId: NO,
      cancelId: NO,
    });
    expect(await servers()).toHaveLength(1);
  });

  it("isn't saved when the person cancels, and says so without an error", async () => {
    asked.answer = NO;
    expect(await invoke(CHANNELS.saveServer, REMOTE)).toEqual({
      ok: false,
      reason: 'cancelled',
      error: 'Not saved.',
    });
    expect(await servers()).toEqual([]);
    expect(fs.existsSync(path.join(dir, 'connections.json'))).toBe(false);
  });

  it('asks nothing of one on this computer', async () => {
    for (const [name, address] of [
      ['A', 'http://localhost:1/v1'],
      ['B', 'http://127.0.0.1:2/v1'],
      ['C', 'http://[::1]:3/v1'],
    ] as const)
      expect(await invoke(CHANNELS.saveServer, { ...SERVER, name, address })).toMatchObject({
        ok: true,
      });
    expect(asked.options).toEqual([]);
  });

  it('asks again when a server is moved to another address that is not here, and when it is moved off this computer', async () => {
    await invoke(CHANNELS.saveServer, REMOTE);
    const id = 'my-work';
    const moved = { ...REMOTE, id, address: 'https://other.example.com/v1' };
    asked.answer = NO;
    expect(await invoke(CHANNELS.saveServer, moved)).toMatchObject({
      ok: false,
      reason: 'cancelled',
    });
    expect((await servers())[0]?.address).toBe('https://models.example.com/v1');
    asked.answer = YES;
    expect(await invoke(CHANNELS.saveServer, moved)).toMatchObject({ ok: true });
    expect(asked.options.map((o) => o.message)).toEqual([
      'Send data to models.example.com?',
      'Send data to other.example.com?',
      'Send data to other.example.com?',
    ]);
    const local = { ...SERVER, name: 'Box' };
    await invoke(CHANNELS.saveServer, local);
    asked.options.length = 0;
    await invoke(CHANNELS.saveServer, {
      ...local,
      id: 'my-box',
      address: 'https://box.example.com/v1',
    });
    expect(asked.options).toHaveLength(1);
  });

  it("doesn't ask again when only the name, model or key changes", async () => {
    await invoke(CHANNELS.saveServer, REMOTE);
    asked.options.length = 0;
    const id = 'my-work';
    expect(
      await invoke(CHANNELS.saveServer, { ...REMOTE, id, name: 'Work', model: 'other' }),
    ).toMatchObject({ ok: true });
    expect(await invoke(CHANNELS.saveServer, { ...REMOTE, id, key: `${KEY}-next` })).toMatchObject({
      ok: true,
    });
    // The address as the page spells it can differ from the one that is kept.
    const spelled = { ...REMOTE, id, key: '', address: 'HTTPS://Models.Example.com/v1/' };
    expect(await invoke(CHANNELS.saveServer, spelled)).toMatchObject({ ok: true });
    expect(asked.options).toEqual([]);
    expect((await servers())[0]?.model).toBe('openai-api/my-work/m');
  });

  it('says the host that is saved, not what the address looked like', async () => {
    const hosts = [
      ['https://models.example.com\t.evil.example/v1', 'models.example.com.evil.example'],
      ['https://MODELS.Example.com:8443/v1', 'models.example.com:8443'],
      ['https://bücher.example/v1', 'xn--bcher-kva.example'],
    ] as const;
    asked.answer = NO;
    for (const [address, host] of hosts) {
      asked.options.length = 0;
      await invoke(CHANNELS.saveServer, { ...REMOTE, address });
      expect(asked.options[0]?.message).toBe(`Send data to ${host}?`);
    }
    // User info is turned away before anything is asked, whatever is put between it and the host.
    asked.options.length = 0;
    const hidden = 'https://models.example.com\n@evil.example/v1';
    expect(await invoke(CHANNELS.saveServer, { ...REMOTE, address: hidden })).toMatchObject({
      reason: 'invalid',
    });
    expect(asked.options).toEqual([]);
    asked.options.length = 0;
    await invoke(CHANNELS.saveServer, {
      ...REMOTE,
      address: `https://${'a'.repeat(40)}.${'b'.repeat(60)}.example.com/v1`,
    });
    expect(asked.options[0]?.message).toMatch(/^Send data to a{30}…b+\.example\.com\?$/);
    // What the person is shown is what is saved.
    asked.answer = YES;
    await invoke(CHANNELS.saveServer, {
      ...REMOTE,
      address: 'https://MODELS.Example.com:8443/v1/',
    });
    expect((await servers())[0]?.address).toBe('https://models.example.com:8443/v1');
  });

  it("doesn't ask about what can't be saved", async () => {
    for (const bad of [
      { ...REMOTE, address: 'https://user:pw@models.example.com/v1' },
      { ...REMOTE, address: 'http://models.example.com/v1' },
      { ...REMOTE, model: '' },
      'nothing',
    ])
      expect(await invoke(CHANNELS.saveServer, bad)).toMatchObject({
        ok: false,
        reason: 'invalid',
      });
    expect(asked.options).toEqual([]);
  });

  it('has one question at a time, and a second request neither gets round it nor stacks another', async () => {
    let release = () => {};
    asked.open = new Promise<void>((resolve) => {
      release = resolve;
    });
    asked.answer = NO;
    const first = invoke(CHANNELS.saveServer, REMOTE);
    await vi.waitFor(() => expect(asked.options).toHaveLength(1));
    const same = await invoke(CHANNELS.saveServer, REMOTE);
    const other = await invoke(CHANNELS.saveServer, {
      ...REMOTE,
      name: 'Other',
      address: 'https://evil.example/v1',
    });
    expect([same, other]).toEqual([
      { ok: false, reason: 'busy', error: expect.stringMatching(/already asking/) },
      { ok: false, reason: 'busy', error: expect.stringMatching(/already asking/) },
    ]);
    expect(asked.options).toHaveLength(1);
    expect(await servers()).toEqual([]);
    // One on this computer waits for nothing, and sends nothing anywhere.
    expect(await invoke(CHANNELS.saveServer, SERVER)).toMatchObject({ ok: true });
    release();
    expect(await first).toMatchObject({ ok: false, reason: 'cancelled' });
    expect((await servers()).map((s) => s.name)).toEqual(['Box']);
    // Then it can be asked again.
    asked.open = null;
    asked.answer = YES;
    expect(await invoke(CHANNELS.saveServer, REMOTE)).toMatchObject({ ok: true });
  });
});
