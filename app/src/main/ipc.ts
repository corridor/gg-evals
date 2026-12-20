import os from 'node:os';
import { BrowserWindow, clipboard, dialog, ipcMain, shell, type IpcMainInvokeEvent } from 'electron';
import type { Outcome } from '../shared/api';
import { CHANNELS } from '../shared/channels';
import { engineArgs, httpsUrl, InvalidArgument } from './args';
import { callEngine, UV_MISSING, type EngineCall } from './engine';
import { UvMissing, type EngineCommand } from './engine-command';
import { parseCatalog, parseFind, parseRun, parseStatus, parseSuggest } from './parse';
import type { RepoStore } from './repos';

export interface IpcContext {
  engine: () => EngineCommand;
  repos: RepoStore;
  /** Whether a message came from the app's own page in its own window. */
  trusted: (event: IpcMainInvokeEvent) => boolean;
}

const calls = new Set<EngineCall<unknown>>();
let currentRun: EngineCall<unknown> | null = null;
const logs = new Set<string>();

/** Asks every running engine to stop, as when the window closes. */
export function stopAll(): void {
  for (const c of calls) c.cancel();
}

/** Kills every running engine and what it started, before the app exits. */
export function killAll(): void {
  for (const c of calls) c.kill();
}

function refuse(reason: 'invalid' | 'busy', error: string): Outcome<never> {
  return { ok: false, reason, error };
}

// The engine runs in a neutral folder, never the repository: `--repo` carries the repository's full path.
function start<T>(ctx: IpcContext, args: () => string[], parse?: (doc: unknown) => T): EngineCall<T> | Outcome<never> {
  try {
    const argv = args();
    return callEngine(ctx.engine(), argv, { cwd: os.homedir(), parse });
  } catch (err) {
    if (err instanceof InvalidArgument) return refuse('invalid', err.message);
    if (err instanceof UvMissing) return { ok: false, reason: 'uv-missing', error: UV_MISSING };
    return { ok: false, reason: 'engine', error: err instanceof Error ? err.message : String(err) };
  }
}

async function track<T>(c: EngineCall<T>): Promise<Outcome<T>> {
  calls.add(c);
  try {
    return await c.done;
  } finally {
    calls.delete(c);
  }
}

function call<T>(ctx: IpcContext, args: () => string[], parse?: (doc: unknown) => T) {
  const c = start(ctx, args, parse);
  return 'done' in c ? track(c) : Promise.resolve(c);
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

  handle(CHANNELS.status, () => call(ctx, engineArgs.status, parseStatus));
  handle(CHANNELS.catalog, () => call(ctx, engineArgs.catalog, parseCatalog));
  handle(CHANNELS.recentRepos, () => ctx.repos.list());

  handle(CHANNELS.chooseRepo, async () => {
    const options = { title: 'Choose your repository', properties: ['openDirectory' as const] };
    const window = BrowserWindow.getFocusedWindow();
    const picked = window ? await dialog.showOpenDialog(window, options) : await dialog.showOpenDialog(options);
    const folder = picked.filePaths[0];
    if (picked.canceled || folder === undefined) return null;
    return ctx.repos.remember(folder)[0] ?? null;
  });

  handle(CHANNELS.find, (repo) => inRepo(repo, (r) => call(ctx, () => engineArgs.find(r), parseFind)));

  handle(CHANNELS.add, (repo, names) => inRepo(repo, (r) => call(ctx, () => engineArgs.add(r, names))));

  handle(CHANNELS.suggest, (repo, agent, again) =>
    inRepo(repo, (r) => call(ctx, () => engineArgs.suggest(r, agent, again), parseSuggest)),
  );

  handle(CHANNELS.run, (repo, evalId, agent, tasks) =>
    inRepo(repo, async (r) => {
      if (currentRun) return refuse('busy', 'An eval is already running.');
      const c = start(ctx, () => engineArgs.run(r, evalId, agent, tasks), parseRun);
      if (!('done' in c)) return c;
      currentRun = c;
      try {
        const outcome = await track(c);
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
    // Only a log that a run in this session reported.
    if (typeof file === 'string' && logs.has(file)) shell.showItemInFolder(file);
  });
}
