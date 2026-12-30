import { CLIS, type KeyProvider, type LocalServer, type Outcome, type Status } from '../shared/api';
import { type Kept, keyService, type Target } from '../shared/connect';
import { CLI_NAMES, usableClis } from './cli-setup';
import { cliPays, connectedAny, hostOf } from './models';

/** One thing that is connected, as the screen lists it. */
export interface Connection {
  /** Another once what it stands for changes, so that an answer about the one before goes with it. */
  id: string;
  name: string;
  /** Where it came from, and what else there is to know of it. */
  about: string;
  /** Why it can't be used, or null when it can. */
  problem: string | null;
  /** What can be checked, by asking whoever has it. */
  check: Target | null;
  /** What can be changed or removed: only what was added in the app. */
  added: Target | null;
}

const countOf = (n: number, what: string): string =>
  `${n.toLocaleString('en-US')} ${what}${n === 1 ? '' : 's'}`;

const FROM = { shell: 'your shell', dotenv: 'a .env file' };

const forNow = (kept: Kept): string =>
  kept === 'session' ? ', and kept only until you close it' : '';

/** A key as it is listed: which variable has it tells a token from a key. */
const keyName = (key: KeyProvider): string =>
  key.payer === 'plan' ? key.variable : `${key.title} API key`;

function keyAbout(key: KeyProvider, status: Status): string {
  const own = status.added?.keys.find((k) => k.provider === key.provider);
  const elsewhere =
    key.payer === 'plan'
      ? " It can be a Claude plan's."
      : key.payer === 'elsewhere'
        ? ` It goes to another address than ${key.title}'s own.`
        : '';
  if (key.from !== 'app' || !own) {
    const from = key.from === 'dotenv' ? FROM.dotenv : FROM.shell;
    const variable = key.payer === 'plan' ? '' : `, as ${key.variable}`;
    return `From ${from}${variable}.${elsewhere}`;
  }
  const instead = key.insteadOf ? ` Used instead of the one from ${FROM[key.insteadOf]}.` : '';
  return `Added in this app${forNow(own.kept)}.${instead}${elsewhere}`;
}

/** Everything connected, whatever kind it is, and what was added in the app but can't be used. */
export function connections(status: Status): Connection[] {
  const clis = usableClis(status.clis).map((c) => ({
    id: c,
    name: CLI_NAMES[c],
    about:
      status.clis[c].signedIn === null
        ? "Found on this computer. gg-eval couldn't check if it's signed in."
        : `Found on this computer, on ${cliPays(c, status)}.`,
    problem: null,
    check: null,
    added: null,
  }));
  const own = (provider: string) => status.added?.keys.find((k) => k.provider === provider);
  const keys = status.keys
    .filter((k) => k.set)
    .map((k) => {
      const target = { kind: 'key' as const, id: k.provider };
      return {
        id: `key ${k.provider} ${String(own(k.provider)?.revision ?? '')}`,
        name: keyName(k),
        about: keyAbout(k, status),
        problem: null,
        check: k.payer === 'api_key' ? target : null,
        added: k.from === 'app' ? target : null,
      };
    });
  // One that can't be read any more, which may have left the provider without a key.
  const broken = (status.added?.keys ?? [])
    .filter((k) => k.problem !== null)
    .map((k) => ({
      id: `added ${k.provider}`,
      name: `${keyService(k.provider)?.title ?? k.provider} API key`,
      about: 'Added in this app.',
      problem: k.problem,
      check: null,
      added: { kind: 'key' as const, id: k.provider },
    }));
  const local = status.local
    .filter((s) => s.models.length > 0)
    .map((s) => ({
      id: `local ${s.address}`,
      name: s.name,
      about: `Found running at ${s.address}, with ${countOf(s.models.length, 'model')}.`,
      problem: s.problem,
      check: null,
      added: null,
    }));
  const servers = (status.added?.servers ?? []).map((s) => {
    const target = { kind: 'server' as const, id: s.id };
    return {
      id: `${s.id} ${String(s.revision)}`,
      name: s.name,
      about: `Added in this app${forNow(s.kept)}. ${s.model.slice(`openai-api/${s.id}/`.length)} at ${hostOf(s.address)}, ${s.hasKey ? 'with a key' : 'without a key'}.`,
      problem: s.problem,
      check: s.problem === null ? target : null,
      added: target,
    };
  });
  return [...clis, ...keys, ...broken, ...servers, ...local];
}

/** An address without what doesn't change who is asked, or null for none. */
function plainAddress(address: string): string | null {
  const url = URL.parse(address);
  if (!url) return null;
  const host = url.host.replace(/^localhost(?=:|$)/, '127.0.0.1');
  return `${url.protocol}//${host}${url.pathname.replace(/\/+$/, '')}`;
}

/** The programs found on this computer that want their key first, but for any that was added with it since. */
export const lockedServers = (status: Status): LocalServer[] =>
  status.local.filter(
    (s) =>
      s.needsKey &&
      !status.added?.servers.some(
        (a) =>
          a.hasKey && a.problem === null && plainAddress(a.address) === `http://${s.address}/v1`,
      ),
  );

/** What was found on this computer, for who wants to use a model there. */
export function localFound(status: Status): string {
  const names = (servers: LocalServer[]) => servers.map((s) => s.name).join(' and ');
  const running = status.local.filter((s) => s.models.length > 0 && s.problem === null);
  if (running.length > 0)
    return `Found ${names(running)} running. There's nothing else to do: choose a model when you run.`;
  const empty = status.local.filter((s) => s.models.length === 0 && !s.needsKey);
  if (empty.length > 0)
    return `${names(empty)} ${empty.length > 1 ? 'are running, but have' : 'is running, but has'} no model that can grade yet.`;
  return lockedServers(status).length > 0
    ? ''
    : 'Start one of these and it shows up here on its own.';
}

/** The sidebar's line: what is ready, whatever kind it is. */
export function connectedText(status: Outcome<Status>): string {
  if (!status.ok)
    return status.reason === 'uv-missing' ? 'uv is not installed' : "The engine didn't answer";
  const { value } = status;
  if (!connectedAny(value)) return 'Connect a model';
  const names = readyNames(value);
  const [first = '', second] = names;
  if (second === undefined) return `${first} ready`;
  // The line is short, and the screen it opens has them all.
  return names.length === 2
    ? `${first} and ${second}`
    : `${first}, ${String(names.length - 1)} more`;
}

/** What can be used, by name. */
export const readyNames = (status: Status): string[] =>
  connections(status)
    .filter((c) => c.problem === null)
    .map((c) => c.name.replace(' API key', ' key'));

/** The ways to connect a model, as equals. */
export const WAYS = ['cli', 'key', 'local', 'server'] as const;
export type Way = (typeof WAYS)[number];

/** The CLIs that a person could still set up, for the steps to be about: none in particular while there are none. */
export function cliToSetUp(status: Status): (typeof CLIS)[number][] {
  const usable = usableClis(status.clis);
  return usable.length === 1 ? CLIS.filter((c) => !usable.includes(c)) : [];
}
