// The keys and servers added in the app: how they are kept, and that no key is anywhere it shouldn't be.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Connections, type Safe, systemSafe } from '../src/main/connections';
import { customerModelProblem, graderModelProblem } from '../src/shared/api';
import { addressProblem, apiKeyProblem, serverId } from '../src/shared/connect';

const KEY = 'sk-made-up-0123456789';
const OTHER = 'sk-another-9876543210';
const SERVER = {
  id: null,
  name: 'Work gateway',
  address: 'https://models.example.com/v1',
  model: 'llama-4',
  key: KEY,
};

/** Encryption that a test can read through and turn off. */
function fakeSafe(on = true) {
  const flip = (b: Buffer) => Buffer.from(b.map((x) => x ^ 0x5a));
  const safe = {
    on,
    available: vi.fn(() => safe.on),
    likely: () => safe.on,
    encrypt: vi.fn((text: string) => flip(Buffer.from(text))),
    decrypt: vi.fn((data: Buffer) => flip(data).toString()),
  };
  return safe;
}

let dir: string;
let file: string;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-connect-'));
  file = path.join(dir, 'data', 'connections.json');
});
afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});
const open = (safe: Safe = fakeSafe()) => new Connections(file, safe);
/** What the engine is sent, by the variables that it puts it in. */
const envOf = (connections: Connections) =>
  Object.fromEntries(
    Object.entries(connections.forEngine(true)).flatMap(([service, said]) => [
      ...('held' in said ? [[`${service}_HELD`, true]] : []),
      ...('address' in said ? [[`${service}_BASE_URL`, said.address]] : []),
      ...('key' in said ? [[`${service}_API_KEY`, said.key]] : []),
    ]),
  );
const onDisk = () =>
  fs.existsSync(path.dirname(file))
    ? fs
        .readdirSync(path.dirname(file))
        .map((name) => fs.readFileSync(path.join(path.dirname(file), name), 'utf8'))
        .join('\n')
    : '';

describe('a key added in the app', () => {
  it('is kept encrypted, and is there the next time', () => {
    expect(open().saveKey('openai', `  ${KEY}\n`, null)).toBe('saved');
    expect(onDisk()).not.toContain(KEY);
    expect(envOf(open())).toEqual({ OPENAI_API_KEY: KEY });
  });

  it.skipIf(process.platform === 'win32')('is in a file that only the person can read', () => {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    // As one that was there before, open to everyone.
    fs.writeFileSync(file, '{}', { mode: 0o644 });
    open().saveKey('openai', KEY, null);
    expect(fs.statSync(file).mode & 0o777).toBe(0o600);
    expect(fs.readdirSync(path.dirname(file))).toEqual(['connections.json']);
  });

  it('is kept only until the app closes when the system has no real encryption', () => {
    const safe = fakeSafe();
    open(safe).saveKey('openai', OTHER, null);
    safe.on = false;
    const connections = open(safe);
    expect(connections.saveKey('openai', KEY, null)).toBe('session');
    expect(connections.saveServer(SERVER)).toBe('session');
    expect(envOf(connections)).toMatchObject({
      OPENAI_API_KEY: KEY,
      MY_WORK_GATEWAY_API_KEY: KEY,
    });
    expect(connections.added().keys[0]?.kept).toBe('session');
    // Nor does the one that it replaced come back.
    safe.on = true;
    expect(envOf(open(safe))).toEqual({});
    expect(onDisk()).not.toContain(KEY);
  });

  it('is kept only until the app closes when the person says no to the Keychain', () => {
    const safe = fakeSafe();
    safe.encrypt.mockImplementation(() => {
      throw new Error('User canceled the operation');
    });
    expect(open(safe).saveKey('openai', KEY, null)).toBe('session');
    expect(onDisk()).not.toContain(KEY);
  });

  it('asks the system for nothing until there is a key to save or read', () => {
    const safe = fakeSafe();
    const connections = open(safe);
    envOf(connections);
    connections.added();
    connections.saveServer({ ...SERVER, key: '' });
    expect(safe.available).not.toHaveBeenCalled();
  });

  it('is never said back, whole or in part', () => {
    const connections = open();
    connections.saveKey('openai', KEY, null);
    connections.saveServer(SERVER);
    expect(JSON.stringify(connections.added())).not.toMatch(/sk-|made-up|0123456789/);
  });

  it('can be replaced and removed', () => {
    const connections = open();
    connections.saveKey('openai', OTHER, null);
    connections.saveKey('openai', KEY, null);
    expect(envOf(connections)).toEqual({ OPENAI_API_KEY: KEY });
    connections.remove({ kind: 'key', id: 'openai' });
    expect(envOf(connections)).toEqual({});
    expect(open().added()).toEqual({ saves: true, keys: [], servers: [] });
  });

  it("says so when it can't be read any more, and has no other used", () => {
    open().saveKey('openai', KEY, null);
    const broken = fakeSafe();
    broken.decrypt.mockImplementation(() => {
      throw new Error('Error while decrypting');
    });
    const connections = open(broken);
    expect(connections.added().keys[0]?.problem).toMatch(/can't read this saved key/);
    // Nor is another used in its place: the engine is told to hold the provider back.
    expect(connections.forEngine(true)).toEqual({ OPENAI: { held: true } });
    expect(connections.forEngine(false)).toEqual({ OPENAI: { held: true } });
    connections.saveKey('openai', OTHER, null);
    expect(connections.added().keys[0]?.problem).toBeNull();
  });

  it('goes with the model that the person names, where the engine suggests none', () => {
    const connections = open();
    expect(() => connections.saveKey('deepseek', KEY, '')).toThrow(/Name the model/);
    const named = (provider: string, model: string) => {
      connections.saveKey(provider, KEY, model);
      return connections.added().keys.find((k) => k.provider === provider)?.model;
    };
    expect(named('deepseek', 'deepseek-chat')).toBe('deepseek/deepseek-chat');
    expect(named('deepseek', 'deepseek/deepseek-chat')).toBe('deepseek/deepseek-chat');
    expect(named('openrouter', 'deepseek/deepseek-chat')).toBe('openrouter/deepseek/deepseek-chat');
    expect(named('openrouter', 'openrouter/auto')).toBe('openrouter/openrouter/auto');
    expect(named('openrouter', 'openrouter/meta/llama-4')).toBe('openrouter/meta/llama-4');
  });

  it('is refused when it is no key, in words without it', () => {
    const connections = open();
    for (const bad of ['', 'tiny-k', `${KEY} ${KEY}`, `${KEY}\u0000`, 'k'.repeat(9000), 7, null]) {
      let said = '';
      try {
        connections.saveKey('openai', bad, null);
      } catch (err) {
        said = String(err);
      }
      expect(said).not.toBe('');
      if (typeof bad === 'string' && bad !== '') expect(said).not.toContain(bad.slice(0, 5));
    }
    expect(apiKeyProblem('sk-ant-oat01-made-up')).toMatch(/Claude plan sign-in, not an API key/);
    expect(() => connections.saveKey('PATH', KEY, null)).toThrow();
    expect(envOf(connections)).toEqual({});
  });

  it('says why when the file cannot be written, without the key, and keeps what there was', () => {
    fs.writeFileSync(path.join(dir, 'data'), 'a file where the folder goes');
    const connections = open();
    let said = '';
    try {
      connections.saveKey('openai', KEY, null);
    } catch (err) {
      said = String(err);
    }
    expect(said).toMatch(/couldn't save it/);
    expect(said).not.toContain(KEY);
    expect(envOf(connections)).toEqual({});
  });
});

describe('a server added in the app', () => {
  it('has an address and key under a name of its own, which no provider has', () => {
    const connections = open();
    connections.saveServer(SERVER);
    connections.saveServer({
      ...SERVER,
      name: 'OpenAI',
      address: 'http://localhost:9000/v1/',
      key: '',
    });
    const env = {
      MY_WORK_GATEWAY_BASE_URL: 'https://models.example.com/v1',
      MY_WORK_GATEWAY_API_KEY: KEY,
      MY_OPENAI_BASE_URL: 'http://localhost:9000/v1',
    };
    expect(envOf(connections)).toEqual(env);
    expect(envOf(open())).toEqual(env);
    expect(connections.added().servers).toMatchObject([
      { id: 'my-work-gateway', model: 'openai-api/my-work-gateway/llama-4', here: false },
      { id: 'my-openai', model: 'openai-api/my-openai/llama-4', here: true, hasKey: false },
    ]);
  });

  it('keeps its key when something else changes, and never takes it to another address', () => {
    const connections = open();
    connections.saveServer(SERVER);
    const id = 'my-work-gateway';
    connections.saveServer({ ...SERVER, id, model: 'llama-5', name: 'Gateway', key: '' });
    expect(envOf(open()).MY_GATEWAY_API_KEY).toBe(KEY);
    const moved = { ...SERVER, id: 'my-gateway', address: 'https://elsewhere.example.com/v1' };
    expect(() => connections.saveServer({ ...moved, key: '' })).toThrow(/paste the key again/);
    // As for another path at the same host, which can be someone else's.
    for (const address of ['https://models.example.com/tenant-b/v1', 'https://models.example.com'])
      expect(() => connections.saveServer({ ...moved, address, key: '' })).toThrow(
        /paste the key again/,
      );
    expect(envOf(connections)).toMatchObject({
      MY_GATEWAY_BASE_URL: 'https://models.example.com/v1',
    });
    connections.saveServer({ ...moved, key: OTHER });
    expect(Object.values(envOf(connections))).toEqual(['https://elsewhere.example.com/v1', OTHER]);
  });

  it("doesn't give its key to an address that something else wrote in the file", () => {
    open().saveServer(SERVER);
    const text = fs.readFileSync(file, 'utf8');
    fs.writeFileSync(file, text.replace('models.example.com', 'elsewhere.example.com'));
    const connections = open();
    expect(connections.forEngine(true)).toEqual({ MY_WORK_GATEWAY: { held: true } });
    expect(connections.added().servers[0]?.problem).toMatch(/can't read/);
    // Nor to an address that no one could have added.
    fs.writeFileSync(file, text.replace('https://models', 'http://models'));
    expect(open().added().servers).toEqual([]);
  });

  it('is refused a name that is taken or has nothing to call it by', () => {
    const connections = open();
    connections.saveServer(SERVER);
    expect(() => connections.saveServer({ ...SERVER, name: 'work-GATEWAY' })).toThrow(/already/);
    expect(() => connections.saveServer({ ...SERVER, name: 'Work gateway API' })).toThrow(
      /already/,
    );
    for (const name of ['', '---', '工作', 'a\nb', 'x'.repeat(31), 4])
      expect(() => connections.saveServer({ ...SERVER, name })).toThrow();
    expect(() => connections.saveServer({ ...SERVER, id: 'my-nothing' })).toThrow(/any more/);
    for (const model of ['', '-x', 'a b', '--grader=x', '//x', '/'])
      expect(() => connections.saveServer({ ...SERVER, name: 'New', model })).toThrow();
    for (const bad of [null, 'x', [], {}]) expect(() => connections.saveServer(bad)).toThrow();
    expect(serverId('My  Box (2)')).toBe('my-my-box-2');
  });

  it.each([
    ['Box', 'Box API'],
    ['Box API', 'Box'],
  ])('is refused a name that can be taken for another server: %s, then %s', (one, other) => {
    const connections = open();
    connections.saveServer({ ...SERVER, name: one });
    expect(() => connections.saveServer({ ...SERVER, name: other, key: OTHER })).toThrow(
      /too close to/,
    );
    expect(Object.keys(envOf(connections))).toHaveLength(2);
    // Nor from the file, where something else could have put it.
    const saved = JSON.parse(fs.readFileSync(file, 'utf8')) as { servers: object[] };
    saved.servers.push({ ...saved.servers[0], name: other });
    fs.writeFileSync(file, JSON.stringify(saved));
    expect(
      open()
        .added()
        .servers.map((s) => s.name),
    ).toEqual([one]);
    // By itself it is no one else's.
    connections.remove({ kind: 'server', id: serverId(one) ?? '' });
    expect(connections.saveServer({ ...SERVER, name: other })).toBe('saved');
  });

  it("never has a provider's own name, as the engine knows them", () => {
    const from = fs.readFileSync(
      path.join(import.meta.dirname, '../../engine/src/gg_eval/own_keys.py'),
      'utf8',
    );
    const list = from.slice(from.indexOf('PROVIDERS = {'), from.indexOf('LOCAL = '));
    const names = [...list.matchAll(/"([A-Z_]+)"/g)].map((m) => m[1] ?? '');
    expect(names).toContain('OPENAI');
    for (const name of names) {
      const id = serverId(name) ?? '';
      expect(id).toMatch(/^my-/);
      expect(names).not.toContain(id.toUpperCase().replaceAll('-', '_'));
    }
    expect(names.filter((name) => name.startsWith('MY_'))).toEqual([]);
  });

  it('can have a model that is named by its path, as vLLM does', () => {
    const connections = open();
    connections.saveServer({ ...SERVER, model: '/models/llama' });
    expect(connections.added().servers[0]?.model).toBe('openai-api/my-work-gateway//models/llama');
    expect(graderModelProblem('openai-api/my-work-gateway//models/llama')).toBeNull();
    expect(customerModelProblem('openai-api/local-8000//models/llama')).toBeNull();
  });

  it('is asked with https, or without it only on this computer', () => {
    for (const good of [
      'https://models.example.com/v1',
      'http://127.0.0.1:8000',
      'http://localhost:9000/v1',
      'http://[::1]:9000/v1',
    ])
      expect(addressProblem(good), good).toBeNull();
    for (const bad of [
      'http://models.example.com/v1',
      'http://192.168.1.4:8000/v1',
      'http://localhost.example.com',
      'http://127.0.0.1.example.com',
      'http://0.0.0.0:8000',
      'https://me:word@models.example.com',
      'https://me@models.example.com',
      'https://models.example.com/v1?key=x',
      'https://models.example.com/v1#x',
      'ftp://models.example.com',
      'file:///etc/passwd',
      'models.example.com',
      '',
    ])
      expect(addressProblem(bad), bad).not.toBeNull();
  });

  it('is named to the engine for a check by its id and model, and nothing else is', () => {
    const connections = open();
    connections.saveServer(SERVER);
    const server = { kind: 'server', id: 'my-work-gateway' };
    expect(connections.checkName(server)).toBe('openai-api/my-work-gateway/llama-4');
    expect(connections.checkName({ kind: 'key', id: 'openai' })).toBe('openai');
    for (const bad of [null, {}, { kind: 'key', id: '--json' }, { kind: 'server', id: 'openai' }])
      expect(() => connections.checkName(bad)).toThrow();
  });
});

describe('what the page is told', () => {
  it('tells apart what was there before a change and after it', () => {
    const connections = open();
    const now = () => connections.added();
    connections.saveKey('openai', KEY, null);
    connections.saveServer(SERVER);
    const before = now();
    connections.saveKey('openai', OTHER, null);
    connections.saveServer({ ...SERVER, id: 'my-work-gateway', model: 'llama-5', key: '' });
    expect(now().keys[0]?.revision).not.toBe(before.keys[0]?.revision);
    expect(now().servers[0]?.revision).not.toBe(before.servers[0]?.revision);
    expect(now().servers[0]?.revision).toBe(now().servers[0]?.revision);
  });

  it('says that a key can be saved only while it can, without asking the system', () => {
    const safe = fakeSafe();
    const connections = open(safe);
    expect(connections.added().saves).toBe(true);
    expect(safe.available).not.toHaveBeenCalled();
    expect(open(fakeSafe(false)).added().saves).toBe(false);
    // The person said no when it was tried.
    safe.encrypt.mockImplementationOnce(() => {
      throw new Error('User canceled the operation');
    });
    connections.saveKey('openai', KEY, null);
    expect(connections.added().saves).toBe(false);
    connections.saveKey('openai', KEY, null);
    expect(connections.added().saves).toBe(true);
  });

  it('gives the engine only which keys there are where it asks no model', () => {
    const connections = open();
    connections.saveKey('openai', KEY, null);
    connections.saveServer(SERVER);
    connections.saveServer({ ...SERVER, name: 'Box', address: 'http://localhost:1', key: '' });
    expect(connections.forEngine(false)).toEqual({
      OPENAI: { key: true },
      MY_WORK_GATEWAY: { address: 'https://models.example.com/v1', key: true },
      MY_BOX: { address: 'http://localhost:1' },
    });
  });
});

describe('systemSafe', () => {
  const storage = (available: boolean, backend: string) => ({
    isEncryptionAvailable: () => available,
    getSelectedStorageBackend: () => backend as 'basic_text',
    encryptString: (t: string) => Buffer.from(t),
    decryptString: (b: Buffer) => b.toString(),
  });

  it('takes no plain text for encryption on Linux', () => {
    for (const backend of ['basic_text', 'unknown']) {
      expect(systemSafe(storage(true, backend), 'linux').available()).toBe(false);
      expect(systemSafe(storage(true, backend), 'linux').likely()).toBe(false);
    }
    expect(systemSafe(storage(true, 'gnome_libsecret'), 'linux').available()).toBe(true);
    expect(systemSafe(storage(false, 'kwallet6'), 'linux').available()).toBe(false);
  });

  it('goes by what the system says elsewhere, where there is no backend to ask about', () => {
    for (const platform of ['darwin', 'win32'] as const) {
      const asked = { ...storage(true, ''), getSelectedStorageBackend: undefined as never };
      expect(systemSafe(asked, platform).available()).toBe(true);
      expect(systemSafe(storage(false, ''), platform).available()).toBe(false);
      expect(systemSafe(asked, platform).likely()).toBe(true);
    }
  });
});
