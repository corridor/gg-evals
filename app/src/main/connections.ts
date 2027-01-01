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
  serviceVariable,
  type Target,
} from '../shared/connect';
import { InvalidArgument } from './args';

/** The system's own encryption, or none that is worth the name. */
export interface Safe {
  available: () => boolean;
  /** The same as far as can be told without asking the system, which may ask the person first. */
  likely: () => boolean;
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
  // Without a keyring, Linux has a password that is the same for everyone, which is as good as plain text.
  const likely = () =>
    platform !== 'linux' ||
    !['basic_text', 'unknown'].includes(storage.getSelectedStorageBackend());
  return {
    available: () => storage.isEncryptionAvailable() && likely(),
    likely,
    encrypt: (text) => storage.encryptString(text),
    decrypt: (data) => storage.decryptString(data),
  };
}

const UNREADABLE = "gg-eval can't read this saved key any more. Replace it or remove it.";
const KEY_UNREADABLE = `${UNREADABLE} Until then, one from your shell isn't used either.`;
const MAX_SERVERS = 50;

interface Entry {
  /** What the key is for: it is kept with it, so that a file changed by another program can't send it elsewhere. */
  boundTo: string;
  kept: Kept;
  /** The encrypted key as it is in the file, or null when there is none there. */
  secret: string | null;
  /** The key, once it is known. Undefined until the file's is read, and null when it can't be. */
  key: string | null | undefined;
  revision: number;
}

/** What the engine is told of a service, by how its variables start: see sent_on_stdin in own_keys.py. */
export type Sent = { key?: string | true; address?: string } | { held: true };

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
  private revisions = 0;
  /** A key that is checked before it is saved. */
  private tried: { provider: string; key: string } | null = null;
  /** Whether the system couldn't save a key when it was asked to. */
  private refused = false;

  constructor(
    private readonly file: string,
    private readonly safe: Safe,
  ) {
    this.read();
  }

  /** What there is, without a key or any part of one. */
  added(): Added {
    return {
      saves: !this.refused && this.safe.likely(),
      keys: this.keys.map((k) => ({
        provider: k.provider,
        model: k.model === null ? null : `${k.provider}/${k.model}`,
        kept: k.kept,
        revision: k.revision,
        problem: this.keyOf(k) === null ? KEY_UNREADABLE : null,
      })),
      servers: this.servers.map((s) => ({
        id: s.id,
        name: s.name,
        address: s.address,
        model: `openai-api/${s.id}/${s.model}`,
        hasKey: s.hasKey,
        here: isHere(s.address),
        kept: s.kept,
        revision: s.revision,
        problem: s.hasKey && this.keyOf(s) === null ? UNREADABLE : null,
      })),
    };
  }

  /**
   * What the engine is sent, with the keys or only whether there is one. A key that can't be read is held: another for
   * the same service, such as one from the shell, would have someone else pay without the person knowing.
   */
  forEngine(keys: boolean, checking = false): Record<string, Sent> {
    const sent: Record<string, Sent> = {};
    const add = (service: string, entry: Entry, about: { address?: string }, hasKey = true) => {
      const key = hasKey ? this.keyOf(entry) : undefined;
      if (key === null) sent[service] = { held: true };
      else sent[service] = key === undefined ? about : { ...about, key: keys ? key : true };
    };
    for (const k of this.keys) {
      const service = keyService(k.provider);
      if (service) add(service.variable.replace(/_API_KEY$/, ''), k, {});
    }
    for (const s of this.servers) add(serviceVariable(s.id), s, { address: s.address }, s.hasKey);
    const tried = checking ? this.tried : null;
    const service = tried && keyService(tried.provider);
    if (service) sent[service.variable.replace(/_API_KEY$/, '')] = { key: tried.key };
    return sent;
  }

  /** Gives `check-model` a key that isn't saved, until what this gives is called. Throws as saveKey does. */
  tryKey(provider: unknown, key: unknown, model: unknown): { title: string; done: () => void } {
    const { service, secret } = this.checkKey(provider, key, model);
    const mine = { provider: service.provider, key: secret };
    this.tried = mine;
    return {
      title: service.title,
      done: () => {
        if (this.tried === mine) this.tried = null;
      },
    };
  }

  private checkKey(provider: unknown, key: unknown, model: unknown) {
    const service = keyService(provider);
    if (!service) throw new InvalidArgument("gg-eval doesn't know that provider.");
    const secret = plainText(key, 'key', apiKeyProblem);
    const named =
      service.suggests && (model === null || model === '')
        ? null
        : ownName(service.provider, plainText(model, 'model', modelNameProblem));
    return { service, secret, named };
  }

  saveKey(provider: unknown, key: unknown, model: unknown): Kept {
    const { service, secret, named } = this.checkKey(provider, key, model);
    const boundTo = service.provider;
    const entry: KeyEntry = { provider: boundTo, model: named, ...this.keep(boundTo, secret) };
    this.change([...this.keys.filter((k) => k.provider !== boundTo), entry], this.servers);
    return entry.kept;
  }

  /**
   * The address that the person has to agree to before this is saved: set when it isn't on this computer and is new
   * to the server, and null when there is nothing to ask. Throws as saveServer would for what can't be saved at all.
   */
  addressToConfirm(input: unknown): string | null {
    const { address, before } = this.checkServer(input);
    return isHere(address) || before?.address === address ? null : address;
  }

  private checkServer(input: unknown) {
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
        `That's too close to ${taken.name}, which you already have. Try another name.`,
      );
    if (!before && this.servers.length >= MAX_SERVERS)
      throw new InvalidArgument("You've reached the most servers gg-eval keeps. Remove one first.");
    // A key is for the address that it was given for. Another path can be someone else's, as at a shared gateway.
    if (typed === null && before?.hasKey && before.address !== address)
      throw new InvalidArgument('The address changed, so paste the key again.');
    return { name, address, model, typed, before, id };
  }

  saveServer(input: unknown): Kept {
    const { name, address, model, typed, before, id } = this.checkServer(input);
    let key = typed;
    if (key === null && before?.hasKey) {
      key = this.keyOf(before);
      if (key === null) throw new InvalidArgument(UNREADABLE);
    }
    const boundTo = `${id} ${address}`;
    const none = {
      ...{ boundTo, kept: 'saved' as const, secret: null, key: undefined },
      revision: ++this.revisions,
    };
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
    const revision = ++this.revisions;
    try {
      if (this.safe.available()) {
        const secret = this.safe.encrypt(JSON.stringify([boundTo, key])).toString('base64');
        this.refused = false;
        return { boundTo, kept: 'saved', secret, key, revision };
      }
    } catch {
      // The person may have said no to the Keychain.
    }
    this.refused = true;
    return { boundTo, kept: 'session', secret: null, key, revision };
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
        revision: 0,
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
        revision: 0,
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
