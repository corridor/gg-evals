import type { Outcome, Status } from './api';

// What a person can connect in the app: API keys, and servers that work like OpenAI's API. Both sides check with these.

/** A provider that takes an API key, as the engine knows it. */
export interface KeyService {
  provider: string;
  title: string;
  /** What the engine reads the key from. */
  variable: string;
  /** Where the provider gives out keys. */
  getKey: string;
  /** Whether the engine suggests some of its models. For another, the person names one. */
  suggests: boolean;
}

export const KEY_SERVICES: KeyService[] = [
  {
    provider: 'openai',
    title: 'OpenAI',
    variable: 'OPENAI_API_KEY',
    getKey: 'https://platform.openai.com/api-keys',
    suggests: true,
  },
  {
    provider: 'anthropic',
    title: 'Anthropic',
    variable: 'ANTHROPIC_API_KEY',
    getKey: 'https://platform.claude.com/settings/keys',
    suggests: true,
  },
  {
    provider: 'google',
    title: 'Google',
    variable: 'GOOGLE_API_KEY',
    getKey: 'https://aistudio.google.com/apikey',
    suggests: true,
  },
  {
    provider: 'openrouter',
    title: 'OpenRouter',
    variable: 'OPENROUTER_API_KEY',
    getKey: 'https://openrouter.ai/settings/keys',
    suggests: false,
  },
  {
    provider: 'together',
    title: 'Together AI',
    variable: 'TOGETHER_API_KEY',
    getKey: 'https://api.together.ai/settings/api-keys',
    suggests: false,
  },
  {
    provider: 'fireworks',
    title: 'Fireworks AI',
    variable: 'FIREWORKS_API_KEY',
    getKey: 'https://app.fireworks.ai/settings/users/api-keys',
    suggests: false,
  },
  {
    provider: 'deepseek',
    title: 'DeepSeek',
    variable: 'DEEPSEEK_API_KEY',
    getKey: 'https://platform.deepseek.com/api_keys',
    suggests: false,
  },
];

export const keyService = (provider: unknown): KeyService | null =>
  KEY_SERVICES.find((s) => s.provider === provider) ?? null;

/** Whether it is there the next time the app opens, or only until it closes. */
export type Kept = 'saved' | 'session';

/** An API key that was added in the app. Never the key itself. */
export interface AddedKey {
  provider: string;
  /** The model the person named, as the engine takes it, for a provider that the engine suggests none of. */
  model: string | null;
  kept: Kept;
  /** Changes each time the key does, so that what was said of the one before isn't taken for this one's. */
  revision: number;
  /** Why it can't be used, or null when it can. */
  problem: string | null;
}

/** A server that was added in the app. */
export interface OtherServer {
  /** What it is called in a model's name: openai-api/ID/MODEL. */
  id: string;
  name: string;
  address: string;
  /** The model, as the engine takes it. */
  model: string;
  hasKey: boolean;
  /** Whether its address is this computer's. */
  here: boolean;
  kept: Kept;
  /** Changes each time anything of it does. */
  revision: number;
  problem: string | null;
}

export interface Added {
  /** Whether a key can be saved, as far as can be told without asking the system, which may ask the person. */
  saves: boolean;
  keys: AddedKey[];
  servers: OtherServer[];
}

/** One thing added in the app: a key by its provider, or a server by its id. */
export interface Target {
  kind: 'key' | 'server';
  id: string;
}

export interface ServerInput {
  /** The server to change, or null for a new one. */
  id: string | null;
  name: string;
  address: string;
  /** As the server calls it. */
  model: string;
  /** Empty for none, or to keep the one it has. */
  key: string;
}

/** What came of asking a provider or server. */
export interface Checked {
  ok: boolean;
  said: string;
  /** Whether the key is wrong, and not only that the answer was something else. */
  refused?: boolean;
}

/** A key goes to the main process once, and never comes back. */
export interface ConnectApi {
  saveKey(provider: string, key: string, model: string | null): Promise<Outcome<Kept>>;
  saveServer(server: ServerInput): Promise<Outcome<Kept>>;
  removeConnection(target: Target): Promise<Outcome<null>>;
  /** Asks the provider or server, which nothing else here does. */
  checkConnection(target: Target): Promise<Outcome<Checked>>;
}

const MAX_KEY = 8192;
const MAX_ADDRESS = 500;

/** Why a text can't be a key, or null when it can. Never has the text in it. */
export function apiKeyProblem(key: string): string | null {
  if (key === '') return 'Paste the key.';
  if (/^sk-ant-oat/.test(key))
    return "That's a Claude plan sign-in, not an API key. To use your plan, sign in to Claude Code.";
  if (!/^[\x21-\x7e]+$/.test(key))
    return 'A key has no spaces or special characters. Copy it whole.';
  if (key.length < 8) return "That's too short to be a key.";
  return key.length > MAX_KEY ? "That's too long to be a key." : null;
}

/** As the engine takes a model's name after its provider's. */
export const modelNameProblem = (model: string): string | null =>
  // vLLM calls a model that it loads from a folder by its path.
  /^\/?[A-Za-z0-9][A-Za-z0-9._:@+/-]{0,126}$/.test(model)
    ? null
    : model === ''
      ? 'Name the model.'
      : "That isn't a model's name. Write it as the server does, such as llama-4-scout.";

const HERE = /^(localhost|\[::1\]|127(\.\d{1,3}){3})$/;

/** Whether an address is this computer's. */
export function isHere(address: string): boolean {
  try {
    return HERE.test(new URL(address).hostname);
  } catch {
    return false;
  }
}

/** Why a server can't be asked at an address, or null when it can. Encrypted, unless it is on this computer. */
export function addressProblem(address: string): string | null {
  if (address === '') return 'Enter the web address, such as https://api.example.com/v1.';
  let url: URL;
  try {
    url = new URL(address);
  } catch {
    return "That isn't a web address, such as https://api.example.com/v1.";
  }
  if (address.length > MAX_ADDRESS) return 'That address is too long.';
  if (url.protocol !== 'https:' && url.protocol !== 'http:')
    return "That isn't a web address, such as https://api.example.com/v1.";
  if (url.username !== '' || url.password !== '')
    return 'Leave the sign-in out of the address. The key has its own field.';
  if (/[?#]/.test(address)) return "The address can't have a ? or a # in it.";
  if (url.protocol === 'http:' && !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname))
    return 'Start the address with https. Only a server on this computer can do without it.';
  return null;
}

/** An address as it is kept: as the browser reads it, without the last slash. */
export const plainAddress = (address: string): string => new URL(address).href.replace(/\/+$/, '');

const MAX_SERVER_NAME = 30;

/**
 * What a server is called in a model's name. The engine reads its address and key from variables made from this, and
 * `my-` keeps those apart from every provider's own, such as OPENAI_BASE_URL for a server called OpenAI.
 */
export function serverId(name: string): string | null {
  const plain = name
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '');
  return plain === '' ? null : `my-${plain}`;
}

/**
 * Whether two servers can be taken for each other. MY_BOX_API_BASE_URL can be read as the address of my-box-api or of
 * my-box, as some programs write one, and then a key could go with the other's address. The engine refuses both too.
 */
export const serversMix = (a: string, b: string): boolean =>
  a === b || a === `${b}-api` || b === `${a}-api`;

export function serverNameProblem(name: string): string | null {
  if (name === '') return 'Give it a name.';
  if (name.length > MAX_SERVER_NAME)
    return `Keep the name to ${String(MAX_SERVER_NAME)} characters.`;
  if (!/^[\p{L}\p{N} ._()&'+-]+$/u.test(name) || serverId(name) === null)
    return 'Use letters from a to z, digits and spaces.';
  return null;
}

/** How the variables of a server start, as Inspect makes them from the server's name. */
export const serviceVariable = (id: string): string => id.toUpperCase().replaceAll('-', '_');

/** The engine's status with what was added in the app, which the engine only knows as given to it alone. */
export function withAdded(status: Status, added: Added): Status {
  const keys = status.keys.map((key) => {
    const own = added.keys.find((k) => k.provider === key.provider);
    if (!own) return key;
    // The engine uses no other in its place either, whoever's that is.
    if (own.problem !== null)
      return { ...key, set: false, payer: null, problem: own.problem, from: null, insteadOf: null };
    const models = own.model === null || key.models.includes(own.model) ? [] : [own.model];
    return { ...key, from: 'app' as const, models: [...models, ...key.models] };
  });
  const anthropic = added.keys.find((k) => k.provider === 'anthropic')?.problem ?? null;
  return { ...status, keys, agentKeyProblem: anthropic ?? status.agentKeyProblem, added };
}
