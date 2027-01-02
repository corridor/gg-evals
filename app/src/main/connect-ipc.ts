import type { Outcome } from '../shared/api';
import { CHANNELS } from '../shared/channels';
import type { Checked, Kept } from '../shared/connect';
import { shownHost } from './agent-to-add';
import { InvalidArgument } from './args';
import { ASKING, askPerson } from './ask-person';
import type { Connections, Sent } from './connections';
import type { EngineCommand } from './engine-command';

/** The engine's commands that ask a model or its provider. `status` is told which keys there are, and no other command anything. */
const USES_KEYS = ['suggest', 'run', 'try', 'check-model', 'models'];

/**
 * The engine, given what was added in the app where the command needs it. As the first line of its stdin, and never in
 * its environment or arguments, which any other program of the person's can read, their agent included.
 */
export function withKeys(
  engine: EngineCommand,
  command: string | undefined,
  connections: Connections,
  /** A key that isn't saved yet, to be checked alone. */
  trying: Record<string, Sent> | null = null,
): EngineCommand {
  if (command === undefined || !['status', ...USES_KEYS].includes(command)) return engine;
  const sent = trying ?? connections.forEngine(USES_KEYS.includes(command));
  if (Object.keys(sent).length === 0) return engine;
  const args = [...engine.args, '--keys-on-stdin'];
  return { ...engine, args, input: `${JSON.stringify(sent)}\n` };
}

interface Context {
  /** Registers a handler that only the app's own page can call. */
  handle: (channel: string, fn: (...args: unknown[]) => unknown) => void;
  connections: Connections;
  /** Hears that what the engine is given has changed. */
  changed: () => void;
  /** Has the engine ask a provider or server, with a key that isn't saved if one is given. */
  check: (name: () => string, trying?: Record<string, Sent>) => Promise<Outcome<Checked>>;
}

/**
 * Asks the person, in the window, whether to send data to a server that isn't on this computer: a run's questions and
 * the agent's answers (the server may be the grader), and files when it suggests evals.
 */
const sendThere = (address: string): Promise<boolean | null> =>
  askPerson({
    message: `Send data to ${shownHost(address)}?`,
    detail:
      "Runs that use this server send it the eval's questions and your agent's answers. " +
      "Suggesting evals with it sends up to 8 of your agent's files. Only add a server you trust.",
    yes: 'Use This Server',
  });

/** Adding, removing and checking keys and servers. A key comes in here once, and no answer has one. */
export function registerConnect({ handle, connections, changed, check }: Context): void {
  const attempt = <T>(fn: () => T): Outcome<T> => {
    try {
      return { ok: true, value: fn() };
    } catch (err) {
      if (err instanceof InvalidArgument)
        return { ok: false, reason: 'invalid', error: err.message };
      return { ok: false, reason: 'engine', error: err instanceof Error ? err.message : 'Failed.' };
    }
  };
  const doing = <T>(fn: () => T): Outcome<T> => {
    const outcome = attempt(fn);
    if (outcome.ok) changed();
    return outcome;
  };
  /** The last thing that was asked for each provider's key. */
  const asked = new Map<string, symbol>();
  const newest = (provider: string): symbol => {
    const mine = Symbol(provider);
    asked.set(provider, mine);
    return mine;
  };
  handle(CHANNELS.saveKey, async (provider, key, model): Promise<Outcome<Kept>> => {
    const trying = attempt(() => connections.toTry(provider, key, model));
    if (!trying.ok) return trying;
    const { provider: id, title, sent } = trying.value;
    const mine = newest(id);
    const checked = await check(() => id, sent);
    // Another was given or removed meanwhile, and that is what the person wants now.
    if (asked.get(id) !== mine) return { ok: false, reason: 'cancelled', error: 'Not saved.' };
    // Only a plain no keeps it out: the provider may not answer now, or may not be one that can be checked.
    if (checked.ok && checked.value.refused)
      return {
        ok: false,
        reason: 'invalid',
        error: `${title} didn't accept this key, so it wasn't saved. Check that you copied all of it.`,
      };
    return doing(() => connections.saveKey(provider, key, model));
  });
  handle(CHANNELS.saveServer, async (server): Promise<Outcome<Kept>> => {
    const address = attempt(() => connections.addressToConfirm(server));
    if (!address.ok) return address;
    if (address.value !== null) {
      const agreed = await sendThere(address.value);
      if (agreed === null) return ASKING;
      if (!agreed) return { ok: false, reason: 'cancelled', error: 'Not saved.' };
    }
    return doing(() => connections.saveServer(server));
  });
  handle(CHANNELS.removeConnection, (target) =>
    doing(() => {
      const { kind, id } = connections.remove(target);
      if (kind === 'key') newest(id);
      return null;
    }),
  );
  handle(CHANNELS.checkConnection, (target) => check(() => connections.checkName(target)));
}
