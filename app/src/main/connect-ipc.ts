import type { Outcome } from '../shared/api';
import { CHANNELS } from '../shared/channels';
import type { Checked, Kept } from '../shared/connect';
import { InvalidArgument } from './args';
import { ASKING, askPerson } from './ask-person';
import type { Connections } from './connections';
import type { EngineCommand } from './engine-command';

/** The engine's commands that ask a model. `status` is told which keys there are, and no other command anything. */
const USES_KEYS = ['suggest', 'run', 'check-model'];

/**
 * The engine, given what was added in the app where the command needs it. As the first line of its stdin, and never in
 * its environment or arguments, which any other program of the person's can read, their agent included.
 */
export function withKeys(
  engine: EngineCommand,
  command: string | undefined,
  connections: Connections,
): EngineCommand {
  if (command === undefined || !['status', ...USES_KEYS].includes(command)) return engine;
  const sent = connections.forEngine(USES_KEYS.includes(command));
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
  /** Has the engine ask a provider or server. */
  check: (name: () => string) => Promise<Outcome<Checked>>;
}

/** What a host looks like in the question. A long one keeps its end, which is what says whose it is. */
export function shownHost(address: string): string {
  const { host } = new URL(address);
  return host.length <= 80 ? host : `${host.slice(0, 30)}…${host.slice(-45)}`;
}

/**
 * Asks the person, in the window, whether to send data to a server that isn't on this computer: a run's questions and
 * the agent's answers (the server may be the grader), and files when it suggests evals.
 */
const sendThere = (address: string): Promise<boolean | null> =>
  askPerson({
    message: `Send data to ${shownHost(address)}?`,
    detail:
      "When you choose this server for a run, it gets the eval's questions and your agent's answers. " +
      "When it suggests evals, it gets up to 8 of your agent's files. Only add a server you trust with them.",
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
  handle(CHANNELS.saveKey, (provider, key, model) =>
    doing(() => connections.saveKey(provider, key, model)),
  );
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
      connections.remove(target);
      return null;
    }),
  );
  handle(CHANNELS.checkConnection, (target) => check(() => connections.checkName(target)));
}
