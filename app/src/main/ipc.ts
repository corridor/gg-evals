import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  app,
  BrowserWindow,
  clipboard,
  dialog,
  type IpcMainInvokeEvent,
  ipcMain,
  shell,
  type WebContents,
} from 'electron';
import type { FolderToAgree, ModelLists, Outcome, RunResult, SharePreview } from '../shared/api';
import { CHANNELS } from '../shared/channels';
import { withAdded } from '../shared/connect';
import { parseWindowState, type WindowState } from '../shared/window';
import { agreeQuestion, folderWords } from './agent-to-add';
import { engineArgs, httpsUrl, InvalidArgument, shareOptions, shareToken } from './args';
import { ASKING, askPerson } from './ask-person';
import { registerConnect } from './connect-ipc';
import type { Connections } from './connections';
import { callEngine, type EngineCall, type StdoutReader, UV_MISSING } from './engine';
import { type EngineCommand, UvMissing } from './engine-command';
import { FolderClicks } from './folder-clicks';
import { addOther } from './other-agents';
import {
  parseCatalog,
  parseCheckModel,
  parseFind,
  parseModels,
  parsePropose,
  parseResults,
  parseRun,
  parseShow,
  parseStatus,
  parseSuggest,
  parseTry,
} from './parse';
import { ProgressReader, parseAgreement, readLook, readProgress, type ToAgree } from './progress';
import type { RepoStore } from './repos';
import { isRunLog } from './run-log';
import {
  type SharePage,
  SharePages,
  sharedRun,
  shareFileName,
  shareHtml,
  writeWhole,
} from './share';

export interface IpcContext {
  /** The engine, given what the command it is started for needs. */
  engine: (command?: string) => EngineCommand;
  /** Settles once the environment the engine is given is complete. A call that passes it waits first. */
  ready?: Promise<unknown>;
  repos: RepoStore;
  /** The keys and servers added in the app. */
  connections: Connections;
  /** Whether a message came from the app's own page in its own window. */
  trusted: (event: IpcMainInvokeEvent) => boolean;
  /** Hears what the window reports for the menus, once checked. */
  onWindowState?: (state: WindowState) => void;
  /** Hears that the list of recent repositories changed. */
  onReposChanged?: () => void;
  sendFeedback?: () => void;
}

const SHORT = 60_000;
export const FIND = 5 * 60_000;
// The first call after launch may wait while uv installs the engine.
const SETUP = 10 * 60_000;
const SUGGEST = 15 * 60_000;
/** How long the lists of models are kept, as asking each provider for its own takes seconds. */
export const KEEP_LISTS = 10 * 60_000;
/** More engines than this at once are refused as busy. */
export const MAX_ENGINES = 8;

interface Tracked {
  /** The repository whose finds, suggestions and result reads stop when the person leaves it. */
  leaves?: string;
  /** The slot this call answers for, freed when it settles or is left. */
  slot?: string;
  /** Whether Claude Code is looking for an agent, or an agent is being tried, which the person can stop by itself. */
  doing?: 'proposing' | 'trying';
  /** Hears that it's stopped, after which its engine may go on for a while. */
  onStop?: () => void;
}

/** Calls waiting for the environment, which the person can still leave or stop before an engine starts. */
interface Waiting extends Tracked {
  cancelled: boolean;
}
const waiting = new Set<Waiting>();
const calls = new Map<EngineCall<unknown>, Tracked>();
/** Calls that a repeat of the same question shares rather than starting another engine. */
const slots = new Map<string, Promise<Outcome<unknown>>>();
const STOPPED: Outcome<never> = { ok: false, reason: 'cancelled', error: 'Stopped.' };
/** A run waiting for the environment, and whether it was stopped meanwhile. */
let starting = false;
let runCancelled = false;
let currentRun: EngineCall<unknown> | null = null;
/** How many times everything was stopped, for a change to gg-eval.yaml that waits for another one. */
let stops = 0;
/** Until the first engine call after launch settles, short calls get the setup's time. */
let setupStarted = false;
let setupDone = false;
/** Log paths that `run` or `results` reported this session: the only ones the window may reveal. */
const logs = new Set<string>();

/** Asks every running engine to stop, as when the window closes. */
export function stopAll(): void {
  stops += 1;
  for (const w of waiting) w.cancelled = true;
  if (starting) runCancelled = true;
  for (const c of calls.keys()) c.cancel();
}

/** Whether an eval is running. */
export const runGoing = (): boolean => currentRun !== null;

/** Stops the running eval, if there is one, and waits until it has stopped, or `waitMs` at most. */
export async function stopRun(waitMs = 8000): Promise<void> {
  const run = currentRun;
  if (!run) return;
  run.cancel();
  let timer: NodeJS.Timeout | undefined;
  await Promise.race([
    run.done,
    new Promise((resolve) => {
      timer = setTimeout(resolve, waitMs);
    }),
  ]);
  clearTimeout(timer);
}

/** Opens an https link in the browser. Anything else is ignored. */
export async function openHttps(url: unknown): Promise<void> {
  let href: string;
  try {
    href = httpsUrl(url);
  } catch {
    return;
  }
  await shell.openExternal(href);
}

/** Kills every running engine and what it started, before the app exits. */
export function killAll(): void {
  for (const c of calls.keys()) c.kill();
}

function refuse(reason: 'invalid' | 'busy', error: string): Outcome<never> {
  return { ok: false, reason, error };
}

const BUSY = refuse(
  'busy',
  'gg-eval is already running as many engines as it will at once. Try again in a moment.',
);

interface Options<T> {
  parse?: (doc: unknown) => T;
  reader?: StdoutReader;
  timeoutMs?: number;
  ifTooLong?: string;
  leaves?: string;
  doing?: Tracked['doing'];
  onStop?: Tracked['onStop'];
  /** Names the question the arguments ask, for calls where a repeat shares the answer already coming. */
  slot?: (argv: string[]) => string;
}

function failure(err: unknown): Outcome<never> {
  if (err instanceof InvalidArgument) return refuse('invalid', err.message);
  if (err instanceof UvMissing) return { ok: false, reason: 'uv-missing', error: UV_MISSING };
  return { ok: false, reason: 'engine', error: err instanceof Error ? err.message : String(err) };
}

// The engine runs in a neutral folder, never the repository: `--repo` carries the repository's full path.
function start<T>(
  ctx: IpcContext,
  argv: string[],
  options: Options<T>,
): EngineCall<T> | Outcome<never> {
  if (calls.size >= MAX_ENGINES) return BUSY;
  let timeoutMs = options.timeoutMs;
  if (!setupDone && timeoutMs !== undefined) timeoutMs = Math.max(timeoutMs, SETUP);
  let c: EngineCall<T>;
  try {
    c = callEngine(ctx.engine(argv[0]), argv, {
      cwd: os.homedir(),
      parse: options.parse,
      reader: options.reader,
      timeoutMs,
      ifTooLong: options.ifTooLong,
    });
  } catch (err) {
    return failure(err);
  }
  if (!setupStarted) {
    setupStarted = true;
    void c.done.finally(() => {
      setupDone = true;
    });
  }
  return c;
}

async function track<T>(c: EngineCall<T>, tracked: Tracked): Promise<Outcome<T>> {
  calls.set(c, tracked);
  try {
    return await c.done;
  } finally {
    calls.delete(c);
  }
}

function call<T>(
  ctx: IpcContext,
  args: () => string[],
  options: Options<T> = {},
): Promise<Outcome<T>> {
  let argv: string[];
  try {
    argv = args();
  } catch (err) {
    return Promise.resolve(failure(err));
  }
  const slot = options.slot?.(argv);
  const shared = slot === undefined ? undefined : slots.get(slot);
  if (shared) return shared as Promise<Outcome<T>>;
  const answer = (async () => {
    const { leaves, doing, onStop } = options;
    const tracked: Tracked = { leaves, slot, doing, onStop };
    const wait: Waiting = { ...tracked, cancelled: false };
    waiting.add(wait);
    try {
      await ctx.ready;
    } finally {
      waiting.delete(wait);
    }
    if (wait.cancelled) return STOPPED;
    const c = start(ctx, argv, options);
    if (!('done' in c)) return c;
    return track(c, tracked);
  })();
  if (slot !== undefined) {
    slots.set(slot, answer);
    void answer.finally(() => {
      if (slots.get(slot) === answer) slots.delete(slot);
    });
  }
  return answer;
}

/** The command and what follows it but `--again`: asking again while the first answer is coming is the same question. */
const sameQuestion = (argv: string[]) => {
  const names = argv.indexOf('--');
  const options = names === -1 ? argv : argv.slice(0, names);
  return JSON.stringify([
    options.filter((a) => a !== '--again'),
    names === -1 ? [] : argv.slice(names),
  ]);
};

export const ENGINE_TOO_OLD =
  "The engine is older than this app: it doesn't know `run --progress`, which the app uses to show how a run " +
  'is going. Use the engine from the same version of gg-eval as the app.';

/*
 * An engine from before `--progress` stops at its options with click's usage error, before the run starts. It isn't
 * run again without the flag: the app and its engine ship together, so this is a mismatched setup to fix, and a
 * quiet second start would hide it.
 */
function tooOld(outcome: Outcome<unknown>): Outcome<never> | null {
  if (outcome.ok || outcome.reason !== 'engine') return null;
  return /No such option:?\s*['"]?--progress\b/.test(outcome.error)
    ? { ok: false, reason: 'engine', error: ENGINE_TOO_OLD }
    : null;
}

function sendProgress(to: WebContents | undefined, channel: string, progress: unknown): void {
  if (to && typeof to.send === 'function' && !to.isDestroyed()) to.send(channel, progress);
}

export function registerIpc(ctx: IpcContext): void {
  const handleFrom = (
    channel: string,
    fn: (sender: WebContents | undefined, ...args: unknown[]) => unknown,
  ) => {
    ipcMain.handle(channel, (event, ...args: unknown[]) => {
      if (!ctx.trusted(event)) throw new Error('Refused a message from an unknown page.');
      return fn(event.sender as WebContents | undefined, ...args);
    });
  };
  const handle = (channel: string, fn: (...args: unknown[]) => unknown) => {
    handleFrom(channel, (_sender, ...args) => fn(...args));
  };
  const inRepo = <T>(repo: unknown, fn: (repo: string) => Promise<Outcome<T>>) => {
    const allowed = ctx.repos.allowed(repo);
    return allowed
      ? fn(allowed)
      : Promise.resolve(refuse('invalid', 'Choose the repository folder again.'));
  };

  const status = async (repo: string | null) => {
    const said = await call(ctx, () => engineArgs.status(repo), {
      parse: parseStatus,
      timeoutMs: SHORT,
      slot: sameQuestion,
    });
    return said.ok ? { ...said, value: withAdded(said.value, ctx.connections.added()) } : said;
  };
  handle(CHANNELS.status, (repo = null) => (repo === null ? status(null) : inRepo(repo, status)));
  let lists = new Map<string | null, { until: number; said: Outcome<ModelLists> }>();
  const models = async (repo: string | null) => {
    // Another map once a key has changed, so that an answer from before isn't kept.
    const kept = lists;
    const last = kept.get(repo);
    if (last && Date.now() < last.until) return last.said;
    const said = await call(ctx, () => engineArgs.models(repo), {
      parse: parseModels,
      timeoutMs: SHORT,
      slot: sameQuestion,
    });
    // One that a provider is missing from is asked for again.
    if (said.ok && said.value.failed.length === 0)
      kept.set(repo, { until: Date.now() + KEEP_LISTS, said });
    return said;
  };
  handle(CHANNELS.models, (repo = null) => (repo === null ? models(null) : inRepo(repo, models)));
  registerConnect({
    handle,
    connections: ctx.connections,
    // A status, a check or the lists of models still being asked for are from before.
    changed: () => {
      lists = new Map();
      for (const slot of slots.keys())
        if (/^\[\["(status|check-model|models)"/.test(slot)) slots.delete(slot);
    },
    check: (name) =>
      call(ctx, () => engineArgs.checkModel(name()), {
        parse: parseCheckModel,
        timeoutMs: SHORT,
        slot: sameQuestion,
      }),
  });
  handle(CHANNELS.catalog, () =>
    call(ctx, engineArgs.catalog, { parse: parseCatalog, timeoutMs: SHORT, slot: sameQuestion }),
  );
  handle(CHANNELS.recentRepos, () => ctx.repos.list());

  handle(CHANNELS.chooseRepo, async () => {
    const options = { title: 'Choose your repository', properties: ['openDirectory' as const] };
    const window = BrowserWindow.getFocusedWindow();
    const picked = window
      ? await dialog.showOpenDialog(window, options)
      : await dialog.showOpenDialog(options);
    const folder = picked.filePaths[0];
    if (picked.canceled || folder === undefined) return null;
    const chosen = ctx.repos.remember(folder)[0] ?? null;
    ctx.onReposChanged?.();
    return chosen;
  });

  handle(CHANNELS.forgetRepo, (repo) => {
    const left = ctx.repos.forget(repo);
    ctx.onReposChanged?.();
    return left;
  });

  handle(CHANNELS.find, (repo) =>
    inRepo(repo, (r) =>
      call(ctx, () => engineArgs.find(r), {
        parse: parseFind,
        timeoutMs: FIND,
        ifTooLong: 'Choose the folder your agents are in, rather than one that holds much more.',
        leaves: r,
        slot: sameQuestion,
      }),
    ),
  );

  const writing = new Map<string, Promise<Outcome<null>>>();
  /**
   * A change to gg-eval.yaml. One at a time in each repository, as each reads the file before it writes it. Not stopped
   * by leaving the repository, so that the file is never left half written. Once the window closes, those still
   * waiting for another don't start.
   */
  const write = (r: string, args: () => string[]): Promise<Outcome<null>> => {
    const asked = stops;
    const answer = (writing.get(r) ?? Promise.resolve())
      .then(() => (stops === asked ? call<null>(ctx, args) : STOPPED))
      .finally(() => {
        // A find still going may have read the file before this.
        for (const slot of slots.keys()) if (slot.startsWith('[["find"')) slots.delete(slot);
        if (writing.get(r) === answer) writing.delete(r);
      });
    writing.set(r, answer);
    return answer;
  };
  handle(CHANNELS.add, (repo, agents) =>
    inRepo(repo, (r) => write(r, () => engineArgs.add(r, agents))),
  );
  handle(CHANNELS.remove, (repo, names) =>
    inRepo(repo, (r) => write(r, () => engineArgs.remove(r, names))),
  );

  handle(CHANNELS.openAgentsFile, async (repo) => {
    const allowed = ctx.repos.allowed(repo);
    if (allowed === null) return;
    const file = path.join(allowed, 'gg-eval.yaml');
    const seen = fs.lstatSync(file, { throwIfNoEntry: false });
    // A link could lead to anything, and some systems have no program for this kind of file.
    if (seen && (!seen.isFile() || (await shell.openPath(file)) !== ''))
      shell.showItemInFolder(file);
  });

  // The same, once the person has agreed to it.
  handle(CHANNELS.addOther, (repo, agent) =>
    inRepo(repo, (r) => addOther(r, agent, (argv) => write(r, () => argv))),
  );

  handleFrom(CHANNELS.propose, (sender, repo) =>
    inRepo(repo, (r) => {
      let stopped = false;
      return call(ctx, () => engineArgs.propose(r), {
        parse: parsePropose,
        reader: new ProgressReader(readLook, (progress) => {
          // The window would take what a stopped one still says for the progress of the next.
          if (!stopped) sendProgress(sender, CHANNELS.onLookProgress, progress);
        }),
        // The engine gives Claude Code 10 minutes, and says so itself.
        timeoutMs: SUGGEST,
        leaves: r,
        doing: 'proposing',
        onStop: () => {
          stopped = true;
        },
        slot: sameQuestion,
      });
    }),
  );

  handle(CHANNELS.accept, (repo, id) =>
    inRepo(repo, (r) => write(r, () => engineArgs.accept(r, id))),
  );

  handle(CHANNELS.tryAgent, (repo, agent, asked) =>
    inRepo(repo, async (r) => {
      for (let agree: string | null = null; ; ) {
        const given = agree;
        const reader = new ProgressReader(
          () => null,
          () => {},
        );
        const outcome = await call(ctx, () => engineArgs.tryAgent(r, agent, asked, given), {
          parse: parseTry,
          reader,
          // The engine gives the agent 10 minutes, and says so itself.
          timeoutMs: SUGGEST,
          leaves: r,
          doing: 'trying',
          slot: sameQuestion,
        });
        // As for a run below.
        const { toAgree } = reader;
        if (toAgree === null || outcome.ok || outcome.reason === 'cancelled') return outcome;
        const question = agreeQuestion(r, toAgree, 'try');
        if (question === null) return outcome;
        // So that leaving or stopping it while the person is asked counts.
        const wait: Waiting = { leaves: r, doing: 'trying', cancelled: false };
        waiting.add(wait);
        try {
          const agreed = await askPerson(question);
          if (agreed === null) return ASKING;
          if (!agreed || wait.cancelled) return STOPPED;
        } finally {
          waiting.delete(wait);
        }
        agree = toAgree.agree;
      }
    }),
  );

  handle(CHANNELS.suggest, (repo, agent, again, model = null) =>
    inRepo(repo, (r) =>
      call(ctx, () => engineArgs.suggest(r, agent, again, model), {
        parse: parseSuggest,
        timeoutMs: SUGGEST,
        leaves: r,
        slot: sameQuestion,
      }),
    ),
  );

  handle(CHANNELS.results, (repo) =>
    inRepo(repo, async (r) => {
      const outcome = await call(ctx, () => engineArgs.results(r), {
        parse: parseResults,
        timeoutMs: SHORT,
        leaves: r,
        slot: sameQuestion,
      });
      if (outcome.ok) for (const result of outcome.value) logs.add(result.log);
      return outcome;
    }),
  );

  // Only a log the engine named this session, in the repository's own folder of logs.
  handle(CHANNELS.showRun, (repo, log, task) =>
    inRepo(repo, (r) => {
      if (typeof log !== 'string' || !logs.has(log) || !isRunLog(r, log))
        return Promise.resolve(
          refuse('invalid', "This run's log isn't in the repository any more."),
        );
      return call(ctx, () => engineArgs.show(r, log, task), {
        parse: parseShow,
        timeoutMs: SHORT,
        leaves: r,
        slot: sameQuestion,
      });
    }),
  );

  /**
   * A run's result as a page to share, built from what the engine says of the run now, and never from the window,
   * which sends only which run and what the person chose to put in. Kept under a token for Save.
   */
  const pages = new SharePages();
  // One Save dialog at a time.
  let saving = false;
  handle(CHANNELS.sharePreview, (repo, log, options) =>
    inRepo(repo, async (r): Promise<Outcome<SharePreview>> => {
      let chosen: ReturnType<typeof shareOptions>;
      try {
        chosen = shareOptions(options);
      } catch (err) {
        return failure(err);
      }
      if (typeof log !== 'string' || !logs.has(log) || !isRunLog(r, log))
        return refuse('invalid', "This run's log isn't in the repository any more.");
      const results = await call(ctx, () => engineArgs.results(r), {
        parse: parseResults,
        timeoutMs: SHORT,
        leaves: r,
        slot: sameQuestion,
      });
      if (!results.ok) return results;
      const result = results.value.find((x) => x.log === log);
      if (!result)
        return refuse('invalid', "The repository's results don't have this run any more.");
      const [catalog, engine] = await Promise.all([
        call(ctx, engineArgs.catalog, {
          parse: parseCatalog,
          timeoutMs: SHORT,
          slot: sameQuestion,
        }),
        status(r),
      ]);
      if (!catalog.ok) return catalog;
      const entry = catalog.value.find((e) => e.id === result.evalId) ?? null;
      const run = sharedRun(result, entry, engine.ok ? engine.value.version : null, r, chosen);
      const page = { html: shareHtml(run), fileName: shareFileName(run) };
      return { ok: true, value: { token: pages.keep(page), ...page } };
    }),
  );

  // Written only where the Save dialog says.
  const saveAs = async (page: SharePage): Promise<Outcome<string | null>> => {
    const dialogOptions = {
      title: 'Save the result',
      defaultPath: path.join(app.getPath('downloads'), page.fileName),
      filters: [{ name: 'Web page', extensions: ['html'] }],
      properties: ['createDirectory' as const, 'showOverwriteConfirmation' as const],
    };
    const window = BrowserWindow.getFocusedWindow();
    const picked = window
      ? await dialog.showSaveDialog(window, dialogOptions)
      : await dialog.showSaveDialog(dialogOptions);
    if (picked.canceled || !picked.filePath) return { ok: true, value: null };
    try {
      await writeWhole(picked.filePath, page.html);
    } catch (err) {
      const why = err instanceof Error ? err.message : String(err);
      return { ok: false, reason: 'engine', error: `gg-eval couldn't save the file: ${why}` };
    }
    return { ok: true, value: path.basename(picked.filePath) };
  };

  // The page as it was shown.
  handle(CHANNELS.shareSave, async (token): Promise<Outcome<string | null>> => {
    let kept: string;
    try {
      kept = shareToken(token);
    } catch (err) {
      return failure(err);
    }
    if (saving) return refuse('busy', 'A Save dialog is already open.');
    // Spent here, before the dialog opens, so that a token saves once at most.
    const page = pages.take(kept);
    if (page === null)
      return refuse('invalid', 'This preview has been saved or is more than ten minutes old.');
    saving = true;
    try {
      return await saveAs(page);
    } finally {
      saving = false;
    }
  });

  const stopCalls = (which: (tracked: Tracked) => boolean) => {
    for (const w of waiting) {
      if (!which(w)) continue;
      if (w.slot !== undefined) slots.delete(w.slot);
      w.cancelled = true;
    }
    for (const [c, tracked] of calls) {
      if (!which(tracked)) continue;
      // A new question about this repository starts afresh rather than sharing the one being stopped.
      if (tracked.slot !== undefined) slots.delete(tracked.slot);
      tracked.onStop?.();
      c.cancel();
    }
  };
  const clicks = new FolderClicks();
  handle(CHANNELS.leaveRepo, (repo) => {
    clicks.forget(repo);
    stopCalls((t) => t.leaves !== undefined && t.leaves === repo);
  });
  handle(CHANNELS.cancelPropose, () => {
    stopCalls((t) => t.doing === 'proposing');
  });
  handle(CHANNELS.cancelTry, () => {
    stopCalls((t) => t.doing === 'trying');
  });

  handle(CHANNELS.folderToAgree, (repo, agent) =>
    inRepo(repo, async (r): Promise<Outcome<FolderToAgree | null>> => {
      const outcome = await call(ctx, () => engineArgs.agreement(r, agent), {
        parse: parseAgreement,
        timeoutMs: SHORT,
        leaves: r,
      });
      if (!outcome.ok) return outcome;
      const asks = outcome.value;
      if (asks === null || 'command' in asks || 'address' in asks) return { ok: true, value: null };
      // Checked by engineArgs.agreement above.
      const token = clicks.offer({ repo: r, agent: agent as string, agree: asks.agree });
      return { ok: true, value: { ...folderWords(asks.codeFrom), token } };
    }),
  );

  handleFrom(CHANNELS.run, (sender, repo, evalId, agent, tasks, userModel, grader, how, clicked) =>
    inRepo(repo, async (r) => {
      if (currentRun || starting) return refuse('busy', 'An eval is already running.');
      // No time limit: a run can take hours. It stays cancellable.
      const argvFor = (agree: string | null) =>
        engineArgs.run(r, evalId, agent, tasks, userModel, grader, how, agree);
      let argv: string[];
      try {
        argv = argvFor(null);
      } catch (err) {
        return failure(err);
      }
      // Validated by engineArgs.run above.
      const names = { evalId: evalId as string, agent: agent as string };
      // The engine takes it only if the question would still be the same, and else says what to ask in the dialog.
      const agreed = clicks.take(clicked, r, names.agent);
      if (agreed !== null) argv = argvFor(agreed);
      runCancelled = false;
      const once = async (): Promise<[Outcome<RunResult>, ToAgree | null]> => {
        let c: EngineCall<RunResult> | Outcome<never> | null = null;
        const reader = new ProgressReader(
          (doc) => readProgress(doc, names),
          (progress) => {
            // Only the run still going is told about; a stopped one's last lines go nowhere.
            if (c !== null && currentRun === c)
              sendProgress(sender, CHANNELS.onRunProgress, progress);
          },
        );
        c = start(ctx, argv, { parse: parseRun, reader });
        if (!('done' in c)) return [c, null];
        currentRun = c;
        try {
          const outcome = await track(c, {});
          if (outcome.ok) logs.add(outcome.value.log);
          return [tooOld(outcome) ?? outcome, outcome.ok ? null : reader.toAgree];
        } finally {
          currentRun = null;
        }
      };
      const waitFor = async <T>(what: Promise<T> | undefined): Promise<T | undefined> => {
        starting = true;
        try {
          return await what;
        } finally {
          starting = false;
        }
      };
      await waitFor(ctx.ready);
      if (runCancelled) return STOPPED;
      for (;;) {
        const [outcome, toAgree] = await once();
        if (toAgree === null || (!outcome.ok && outcome.reason === 'cancelled')) return outcome;
        // What the engine read in gg-eval.yaml, and nothing that the window said. It runs only that: when the file has
        // changed by then, it stops again, and the person is asked about what is there now.
        const question = agreeQuestion(r, toAgree, 'run');
        // The engine's own words then, which have all of it.
        if (question === null) return outcome;
        const agreed = await waitFor(askPerson(question));
        if (agreed === null) return ASKING;
        if (!agreed || runCancelled) return STOPPED;
        argv = argvFor(toAgree.agree);
      }
    }),
  );

  handle(CHANNELS.cancelRun, () => {
    if (starting) runCancelled = true;
    currentRun?.cancel();
  });

  handle(CHANNELS.copyText, async (text) => {
    if (typeof text === 'string' && text.length <= 10_000) await clipboard.writeText(text);
  });

  handle(CHANNELS.openLink, (url) => openHttps(url));
  handle(CHANNELS.sendFeedback, () => ctx.sendFeedback?.());

  // A folder the window names must be one the person chose, as for every other call.
  handle(CHANNELS.windowState, (value) => {
    const state = parseWindowState(value);
    if (!state) throw new Error('Refused a window state of the wrong shape.');
    if (state.folder !== null && ctx.repos.allowed(state.folder) === null) state.folder = null;
    ctx.onWindowState?.(state);
  });

  handle(CHANNELS.showLog, (file) => {
    if (typeof file !== 'string' || !logs.has(file)) return;
    if (ctx.repos.list().some((r) => isRunLog(r, file))) shell.showItemInFolder(file);
  });
}
