import os from 'node:os';
import { BrowserWindow, clipboard, dialog, ipcMain, shell, type IpcMainInvokeEvent } from 'electron';
import type { Outcome } from '../shared/api';
import { CHANNELS } from '../shared/channels';
import { engineArgs, httpsUrl, InvalidArgument } from './args';
import { callEngine, UV_MISSING, type EngineCall } from './engine';
import { UvMissing, type EngineCommand } from './engine-command';
import { parseCatalog, parseFind, parseResults, parseRun, parseStatus, parseSuggest } from './parse';
import type { RepoStore } from './repos';

export interface IpcContext {
  engine: () => EngineCommand;
  repos: RepoStore;
  /** Whether a message came from the app's own page in its own window. */
  trusted: (event: IpcMainInvokeEvent) => boolean;
}

const SHORT = 60_000;
const SUGGEST = 15 * 60_000;

interface Tracked {
  /** The repository whose finds, suggestions and result reads stop when the person leaves it. */
  leaves?: string;
}

const calls = new Map<EngineCall<unknown>, Tracked>();
let currentRun: EngineCall<unknown> | null = null;
/** Log paths that `run` or `results` reported this session: the only ones the window may reveal. */
const logs = new Set<string>();

/** Asks every running engine to stop, as when the window closes. */
export function stopAll(): void {
  for (const c of calls.keys()) c.cancel();
}

/** Kills every running engine and what it started, before the app exits. */
export function killAll(): void {
  for (const c of calls.keys()) c.kill();
}

function refuse(reason: 'invalid' | 'busy', error: string): Outcome<never> {
  return { ok: false, reason, error };
}

interface Options<T> {
  parse?: (doc: unknown) => T;
  timeoutMs?: number;
  leaves?: string;
}

// The engine runs in a neutral folder, never the repository: `--repo` carries the repository's full path.
function start<T>(ctx: IpcContext, args: () => string[], options: Options<T>): EngineCall<T> | Outcome<never> {
  try {
    const argv = args();
    return callEngine(ctx.engine(), argv, { cwd: os.homedir(), parse: options.parse, timeoutMs: options.timeoutMs });
  } catch (err) {
    if (err instanceof InvalidArgument) return refuse('invalid', err.message);
    if (err instanceof UvMissing) return { ok: false, reason: 'uv-missing', error: UV_MISSING };
    return { ok: false, reason: 'engine', error: err instanceof Error ? err.message : String(err) };
  }
}

async function track<T>(c: EngineCall<T>, tracked: Tracked): Promise<Outcome<T>> {
  calls.set(c, tracked);
  try {
    return await c.done;
  } finally {
    calls.delete(c);
  }
}

function call<T>(ctx: IpcContext, args: () => string[], options: Options<T> = {}): Promise<Outcome<T>> {
  const c = start(ctx, args, options);
  return 'done' in c ? track(c, { leaves: options.leaves }) : Promise.resolve(c);
}

export function registerIpc(ctx: IpcContext): void {
  const handle = (channel: string, fn: (...args: unknown[]) => unknown) => {
    ipcMain.handle(channel, (event, ...args: unknown[]) => {
      if (!ctx.trusted(event)) throw new Error('Refused a message from an unknown page.');
      return fn(...args);
    });
  };
  const inRepo = <T>(repo: unknown, fn: (repo: string) => Promise<Outcome<T>>) => {
    const allowed = ctx.repos.allowed(repo);
    return allowed ? fn(allowed) : Promise.resolve(refuse('invalid', 'Choose the repository folder again.'));
  };

  handle(CHANNELS.status, () => call(ctx, engineArgs.status, { parse: parseStatus, timeoutMs: SHORT }));
  handle(CHANNELS.catalog, () => call(ctx, engineArgs.catalog, { parse: parseCatalog, timeoutMs: SHORT }));
  handle(CHANNELS.recentRepos, () => ctx.repos.list());

  handle(CHANNELS.chooseRepo, async () => {
    const options = { title: 'Choose your repository', properties: ['openDirectory' as const] };
    const window = BrowserWindow.getFocusedWindow();
    const picked = window ? await dialog.showOpenDialog(window, options) : await dialog.showOpenDialog(options);
    const folder = picked.filePaths[0];
    if (picked.canceled || folder === undefined) return null;
    return ctx.repos.remember(folder)[0] ?? null;
  });

  handle(CHANNELS.find, (repo) =>
    inRepo(repo, (r) => call(ctx, () => engineArgs.find(r), { parse: parseFind, timeoutMs: SHORT, leaves: r })),
  );

  // Not stopped by leaving the repository, so gg-eval.yaml is never left half written.
  handle(CHANNELS.add, (repo, names) => inRepo(repo, (r) => call(ctx, () => engineArgs.add(r, names))));

  handle(CHANNELS.suggest, (repo, agent, again) =>
    inRepo(repo, (r) =>
      call(ctx, () => engineArgs.suggest(r, agent, again), { parse: parseSuggest, timeoutMs: SUGGEST, leaves: r }),
    ),
  );

  handle(CHANNELS.results, (repo) =>
    inRepo(repo, async (r) => {
      const outcome = await call(ctx, () => engineArgs.results(r), { parse: parseResults, timeoutMs: SHORT, leaves: r });
      if (outcome.ok) for (const result of outcome.value) logs.add(result.log);
      return outcome;
    }),
  );

  handle(CHANNELS.leaveRepo, (repo) => {
    for (const [c, tracked] of calls) if (tracked.leaves !== undefined && tracked.leaves === repo) c.cancel();
  });

  handle(CHANNELS.run, (repo, evalId, agent, tasks) =>
    inRepo(repo, async (r) => {
      if (currentRun) return refuse('busy', 'An eval is already running.');
      // No time limit: a run can take hours. It stays cancellable.
      const c = start(ctx, () => engineArgs.run(r, evalId, agent, tasks), { parse: parseRun });
      if (!('done' in c)) return c;
      currentRun = c;
      try {
        const outcome = await track(c, {});
        if (outcome.ok) logs.add(outcome.value.log);
        return outcome;
      } finally {
        currentRun = null;
      }
    }),
  );

  handle(CHANNELS.cancelRun, () => {
    currentRun?.cancel();
  });

  handle(CHANNELS.copyText, async (text) => {
    if (typeof text === 'string' && text.length <= 10_000) await clipboard.writeText(text);
  });

  handle(CHANNELS.openLink, async (url) => {
    let href: string;
    try {
      href = httpsUrl(url);
    } catch {
      return;
    }
    await shell.openExternal(href);
  });

  handle(CHANNELS.showLog, (file) => {
    if (typeof file === 'string' && logs.has(file)) shell.showItemInFolder(file);
  });
}
