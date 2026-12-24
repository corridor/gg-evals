import fs from 'node:fs';
import path from 'node:path';
import type { SafeStorage } from 'electron';
import {
  type Added,
  addressProblem,
  apiKeyProblem,
  isHere,
  type Kept,
  keyService,
  modelNameProblem,
  plainAddress,
  type ServerInput,
  serverId,
  serverNameProblem,
  serversMix,
  serverVariable,
  type Target,
} from '../shared/connect';
import { InvalidArgument } from './args';

/** The system's own encryption, or none that is worth the name. */
export interface Safe {
  available: () => boolean;
  encrypt: (text: string) => Buffer;
  decrypt: (data: Buffer) => string;
}

/** Electron's safeStorage: the Keychain, Windows' DPAPI, or the desktop's keyring on Linux. */
export function systemSafe(
  storage: Pick<
    SafeStorage,
    'isEncryptionAvailable' | 'getSelectedStorageBackend' | 'encryptString' | 'decryptString'
  >,
  platform: NodeJS.Platform,
): Safe {
  return {
    available: () => {
      if (!storage.isEncryptionAvailable()) return false;
      // Without a keyring, Linux has a password that is the same for everyone, which is as good as plain text.
      return (
        platform !== 'linux' ||
        !['basic_text', 'unknown'].includes(storage.getSelectedStorageBackend())
      );
    },
    encrypt: (text) => storage.encryptString(text),
    decrypt: (data) => storage.decryptString(data),
  };
}

/** The engine's prefix for what is for its own models and not for the person's agent: see own_keys.py. */
const ONLY = 'GG_EVAL_ONLY_';
const UNREADABLE = "gg-eval can't read the saved key on this computer any more. Add it again.";
const MAX_SERVERS = 50;

interface Entry {
  /** What the key is for: it is kept with it, so that a file changed by another program can't send it elsewhere. */
  boundTo: string;
  kept: Kept;
  /** The encrypted key as it is in the file, or null when there is none there. */
  secret: string | null;
  /** The key, once it is known. Undefined until the file's is read, and null when it can't be. */
  key: string | null | undefined;
}

interface KeyEntry extends Entry {
  provider: string;
  model: string | null;
}

interface ServerEntry extends Entry {
  id: string;
  name: string;
  address: string;
  model: string;
  hasKey: boolean;
}

/**
 * The keys and servers that were added in the app. Keys are encrypted by the system in a file only the person can read,
 * or kept in memory alone when the system can't. The system is only asked once there is a key to save or read, as it may
 * ask the person first.
 */
export class Connections {
  private keys: KeyEntry[] = [];
  private servers: ServerEntry[] = [];

  constructor(
    private readonly file: string,
    private readonly safe: Safe,
  ) {
    this.read();
  }

  /** What there is, without a key or any part of one. */
  added(): Added {
    return {
      keys: this.keys.map((k) => ({
        provider: k.provider,
        model: k.model === null ? null : `${k.provider}/${k.model}`,
        kept: k.kept,
        problem: this.keyOf(k) === null ? UNREADABLE : null,
      })),
      servers: this.servers.map((s) => ({
        id: s.id,
        name: s.name,
        address: s.address,
        model: `openai-api/${s.id}/${s.model}`,
        hasKey: s.hasKey,
        here: isHere(s.address),
        kept: s.kept,
        problem: s.hasKey && this.keyOf(s) === null ? UNREADABLE : null,
      })),
    };
  }

  /** What the engine is given. Only its environment ever has a key. */
  env(): Record<string, string> {
    const env: Record<string, string> = {};
    for (const k of this.keys) {
      const service = keyService(k.provider);
      const key = this.keyOf(k);
      if (service && key !== null) env[ONLY + service.variable] = key;
    }
    for (const s of this.servers) {
      const key = s.hasKey ? this.keyOf(s) : '';
      if (key === null) continue;
      env[ONLY + serverVariable(s.id, 'BASE_URL')] = s.address;
      if (key !== '') env[ONLY + serverVariable(s.id, 'API_KEY')] = key;
    }
    return env;
  }

  saveKey(provider: unknown, key: unknown, model: unknown): Kept {
    const service = keyService(provider);
    if (!service) throw new InvalidArgument("gg-eval doesn't know that provider.");
    const secret = plainText(key, 'key', apiKeyProblem);
    const named =
      service.suggests && (model === null || model === '')
        ? null
        : ownName(service.provider, plainText(model, 'model', modelNameProblem));
    const boundTo = service.provider;
    const entry: KeyEntry = { provider: boundTo, model: named, ...this.keep(boundTo, secret) };
    this.change([...this.keys.filter((k) => k.provider !== boundTo), entry], this.servers);
    return entry.kept;
  }

  saveServer(input: unknown): Kept {
    if (typeof input !== 'object' || input === null || Array.isArray(input))
      throw new InvalidArgument('That is not a server.');
    const o = input as Partial<Record<keyof ServerInput, unknown>>;
    const name = plainText(o.name, 'name', serverNameProblem);
    const address = plainAddress(plainText(o.address, 'web address', addressProblem));
    const model = plainText(o.model, 'model', modelNameProblem);
    const typed = o.key === '' ? null : plainText(o.key, 'key', apiKeyProblem);
    const before = o.id === null ? null : this.servers.find((s) => s.id === o.id);
    if (before === undefined) throw new InvalidArgument("That server isn't here any more.");
    const id = serverId(name) ?? '';
    const taken = this.servers.find((s) => s !== before && serversMix(s.id, id));
    if (taken)
      throw new InvalidArgument(
        `That name is too close to ${taken.name}, which you already have. Give it another one.`,
      );
    if (!before && this.servers.length >= MAX_SERVERS)
      throw new InvalidArgument('That is as many servers as gg-eval keeps. Remove one first.');
    let key = typed;
    if (key === null && before?.hasKey) {
      // A key is for the server that it was given for.
      if (new URL(before.address).origin !== new URL(address).origin)
        throw new InvalidArgument('The address is another server’s, so paste the key again.');
      key = this.keyOf(before);
      if (key === null) throw new InvalidArgument(UNREADABLE);
    }
    const boundTo = `${id} ${address}`;
    const none = { boundTo, kept: 'saved' as const, secret: null, key: undefined };
    const entry: ServerEntry = {
      id,
      name,
      address,
      model,
      hasKey: key !== null,
      ...(key === null ? none : this.keep(boundTo, key)),
    };
    const servers = before
      ? this.servers.map((s) => (s === before ? entry : s))
      : [...this.servers, entry];
    this.change(this.keys, servers);
    return entry.kept;
  }

  remove(target: unknown): void {
    const { kind, id } = this.find(target);
    if (kind === 'key')
      this.change(
        this.keys.filter((k) => k.provider !== id),
        this.servers,
      );
    else
      this.change(
        this.keys,
        this.servers.filter((s) => s.id !== id),
      );
  }

  /** What the engine calls one of these to check it. A key from elsewhere can be checked too. */
  checkName(target: unknown): string {
    const { kind, id } = this.find(target);
    const server = this.servers.find((s) => s.id === id);
    return kind === 'key' || !server ? id : `openai-api/${id}/${server.model}`;
  }

  private find(target: unknown): Target {
    const { kind, id } = (target ?? {}) as Partial<Record<keyof Target, unknown>>;
    if (kind === 'key' && keyService(id)) return { kind, id: id as string };
    if (kind === 'server' && this.servers.some((s) => s.id === id))
      return { kind, id: id as string };
    throw new InvalidArgument("That isn't something the app has.");
  }

  private keep(boundTo: string, key: string): Entry {
    try {
      if (this.safe.available()) {
        const secret = this.safe.encrypt(JSON.stringify([boundTo, key])).toString('base64');
        return { boundTo, kept: 'saved', secret, key };
      }
    } catch {
      // The person may have said no to the Keychain.
    }
    return { boundTo, kept: 'session', secret: null, key };
  }

  private keyOf(entry: Entry): string | null {
    if (entry.key === undefined) entry.key = this.decrypted(entry);
    return entry.key;
  }

  private decrypted({ secret, boundTo }: Entry): string | null {
    if (secret === null) return null;
    try {
      if (!this.safe.available()) return null;
      const said: unknown = JSON.parse(this.safe.decrypt(Buffer.from(secret, 'base64')));
      if (!Array.isArray(said) || said[0] !== boundTo || typeof said[1] !== 'string') return null;
      return apiKeyProblem(said[1]) === null ? said[1] : null;
    } catch {
      return null;
    }
  }

  private change(keys: KeyEntry[], servers: ServerEntry[]): void {
    const saved = {
      version: 1,
      keys: keys
        .filter((k) => k.kept === 'saved')
        .map(({ provider, model, secret }) => ({ provider, model, secret })),
      servers: servers
        .filter((s) => s.kept === 'saved')
        .map(({ id, name, address, model, secret }) => ({ id, name, address, model, secret })),
    };
    const nothing = saved.keys.length === 0 && saved.servers.length === 0;
    if (!nothing || fs.existsSync(this.file)) this.write(JSON.stringify(saved, null, 2));
    this.keys = keys;
    this.servers = servers;
  }

  private write(text: string): void {
    // Beside it first, so that a write that fails part-way leaves the file as it was.
    const next = `${this.file}.new`;
    try {
      fs.mkdirSync(path.dirname(this.file), { recursive: true });
      fs.rmSync(next, { force: true });
      fs.writeFileSync(next, text, { mode: 0o600, flag: 'wx' });
      fs.renameSync(next, this.file);
    } catch (err) {
      try {
        fs.rmSync(next, { force: true });
      } catch {
        // There is none, as its folder couldn't be made.
      }
      const why = (err as NodeJS.ErrnoException).code ?? 'the file could not be written';
      throw new Error(`gg-eval couldn't save it: ${why}.`);
    }
  }

  private read(): void {
    let said: { keys?: unknown; servers?: unknown };
    try {
      said = (JSON.parse(fs.readFileSync(this.file, 'utf8')) ?? {}) as typeof said;
    } catch {
      return;
    }
    const list = (v: unknown) =>
      (Array.isArray(v) ? v : []).filter(
        (x): x is Record<string, unknown> => typeof x === 'object' && x !== null,
      );
    const right = (v: unknown, problem: (t: string) => string | null): v is string =>
      typeof v === 'string' && problem(v) === null;
    for (const { provider, model, secret } of list(said.keys)) {
      const service = keyService(provider);
      if (!service || typeof secret !== 'string') continue;
      if (this.keys.some((k) => k.provider === service.provider)) continue;
      this.keys.push({
        provider: service.provider,
        model: right(model, modelNameProblem) ? model : null,
        boundTo: service.provider,
        kept: 'saved',
        secret,
        key: undefined,
      });
    }
    for (const { name, address, model, secret } of list(said.servers).slice(0, MAX_SERVERS)) {
      if (!right(name, serverNameProblem) || !right(address, addressProblem)) continue;
      const id = serverId(name);
      if (!right(model, modelNameProblem) || id === null) continue;
      if (this.servers.some((s) => serversMix(s.id, id))) continue;
      const has = typeof secret === 'string';
      this.servers.push({
        id,
        name,
        address,
        model,
        hasKey: has,
        boundTo: `${id} ${address}`,
        kept: 'saved',
        secret: has ? secret : null,
        key: undefined,
      });
    }
  }
}

/** A model as its provider calls it, when it was written as the engine takes it: OpenRouter has names like that itself. */
function ownName(provider: string, model: string): string {
  const own = model.startsWith(`${provider}/`) ? model.slice(provider.length + 1) : model;
  return provider === 'openrouter' && !own.includes('/') ? model : own;
}

/** What was typed, without the spaces around it, or a refusal that never repeats it. */
function plainText(
  value: unknown,
  what: string,
  problemOf: (text: string) => string | null,
): string {
  if (typeof value !== 'string' || value.length > 20_000)
    throw new InvalidArgument(`The ${what} is missing.`);
  const text = value.trim();
  const problem = problemOf(text);
  if (problem) throw new InvalidArgument(problem);
  return text;
}
