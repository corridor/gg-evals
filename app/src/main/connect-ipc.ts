import type { Outcome } from '../shared/api';
import { CHANNELS } from '../shared/channels';
import type { Checked } from '../shared/connect';
import { InvalidArgument } from './args';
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

/** Adding, removing and checking keys and servers. A key comes in here once, and no answer has one. */
export function registerConnect({ handle, connections, changed, check }: Context): void {
  const doing = <T>(fn: () => T): Outcome<T> => {
    try {
      const value = fn();
      changed();
      return { ok: true, value };
    } catch (err) {
      if (err instanceof InvalidArgument)
        return { ok: false, reason: 'invalid', error: err.message };
      return { ok: false, reason: 'engine', error: err instanceof Error ? err.message : 'Failed.' };
    }
  };
  handle(CHANNELS.saveKey, (provider, key, model) =>
    doing(() => connections.saveKey(provider, key, model)),
  );
  handle(CHANNELS.saveServer, (server) => doing(() => connections.saveServer(server)));
  handle(CHANNELS.removeConnection, (target) =>
    doing(() => {
      connections.remove(target);
      return null;
    }),
  );
  handle(CHANNELS.checkConnection, (target) => check(() => connections.checkName(target)));
}
