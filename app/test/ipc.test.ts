import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { Connections } from '../src/main/connections';
import type { RepoStore } from '../src/main/repos';
import { readLoginEnv } from '../src/main/shell-env';
import type { Outcome } from '../src/shared/api';
import { CHANNELS } from '../src/shared/channels';
import type { WindowState } from '../src/shared/window';
import { idOf } from './ids';

type Handler = (event: unknown, ...args: unknown[]) => Promise<Outcome<unknown>>;
const handlers = vi.hoisted(() => new Map<string, Handler>());
const shown = vi.hoisted(() => [] as string[]);
const opened = vi.hoisted(() => [] as string[]);
/** Where the Save dialog says to save, or null when the person cancels it; and each time it opened. */
const saveAs = vi.hoisted(() => ({
  path: null as string | null,
  opened: 0,
  /** While set, the dialog stays open until it settles. */
  open: null as Promise<void> | null,
}));

vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, fn: Handler) => {
      handlers.set(channel, fn);
    },
  },
  BrowserWindow: { getFocusedWindow: () => null },
  clipboard: { writeText: () => Promise.resolve() },
  app: { getPath: () => '/nowhere/Downloads' },
  dialog: {
    showSaveDialog: async (options: { defaultPath: string }) => {
      saveAs.opened += 1;
      expect(options.defaultPath.startsWith('/nowhere/Downloads/')).toBe(true);
      const chosen = saveAs.path;
      await saveAs.open;
      return chosen === null
        ? { canceled: true, filePath: '' }
        : { canceled: false, filePath: chosen };
    },
  },
  shell: {
    showItemInFolder: (file: string) => {
      shown.push(file);
    },
    openPath: (file: string) => {
      opened.push(file);
      return Promise.resolve('');
    },
  },
}));

const { ENGINE_TOO_OLD, FIND, killAll, MAX_ENGINES, registerIpc, runGoing, stopAll, stopRun } =
  await import('../src/main/ipc');

const fake = path.join(import.meta.dirname, 'fake-engine.mjs');
const RESEARCH = { name: 'research', id: idOf('research', 'research/graph.py') };
let dir: string;
let repo: string;
let forgotten = false;
let log: string;
let env: Record<string, string> = {};
let gate: Promise<unknown> = Promise.resolve();
const keysSeen: (string | undefined)[] = [];
const states: WindowState[] = [];

beforeAll(() => {
  registerIpc({
    get ready() {
      return gate;
    },
    engine: () => {
      keysSeen.push(env.OPENAI_API_KEY);
      return {
        file: process.execPath,
        args: [fake],
        env: { ...process.env, ...env },
        viaUv: false,
      };
    },
    repos: {
      allowed: (r: unknown) => (r === repo && !forgotten ? repo : null),
      list: () => (forgotten ? [] : [repo]),
      forget: (r: unknown) => {
        forgotten = r === repo;
        return forgotten ? [] : [repo];
      },
    } as unknown as RepoStore,
    connections: new Connections(path.join(os.tmpdir(), 'gg-eval-none', 'connections.json'), {
      available: () => false,
      likely: () => false,
      encrypt: (text) => Buffer.from(text),
      decrypt: (data) => data.toString(),
    }),
    trusted: () => true,
    onWindowState: (state) => states.push(state),
  });
});

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-ipc-'));
  repo = path.join(dir, 'repo');
  fs.mkdirSync(repo);
  forgotten = false;
  log = path.join(dir, 'starts.log');
  gate = Promise.resolve();
  keysSeen.length = 0;
  env = { FAKE_ENGINE_LOG: log, FAKE_ENGINE_DELAY_MS: '1500' };
});

afterEach(() => {
  killAll();
  fs.rmSync(dir, { recursive: true, force: true });
});

function invoke(channel: string, ...args: unknown[]): Promise<Outcome<unknown>> {
  const handler = handlers.get(channel);
  if (!handler) throw new Error(`no handler for ${channel}`);
  return handler({}, ...args);
}

/** A window that keeps what the main process sends it. */
function window() {
  const sent: [string, unknown][] = [];
  const sender = {
    send: (channel: string, payload: unknown) => sent.push([channel, payload]),
    isDestroyed: () => false,
  };
  const invoke = (channel: string, ...args: unknown[]) => {
    const handler = handlers.get(channel);
    if (!handler) throw new Error(`no handler for ${channel}`);
    return handler({ sender }, ...args);
  };
  const run = (...args: unknown[]) => invoke(CHANNELS.run, ...args);
  return { sent, run, invoke };
}

function starts(): string[][] {
  if (!fs.existsSync(log)) return [];
  return fs
    .readFileSync(log, 'utf8')
    .split('\n')
    .filter(Boolean)
    .map((line) => JSON.parse(line) as string[]);
}

describe('ipc', () => {
  /** An environment that is ready when `release` is called. */
  function held() {
    let release: () => void = () => {};
    gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    return release;
  }
  const later = () => new Promise((r) => setTimeout(r, 100));

  it('asks for the status with the repository that is open, and with no other folder', async () => {
    expect(await invoke(CHANNELS.status, repo)).toMatchObject({ ok: true });
    expect(await invoke(CHANNELS.status, null)).toMatchObject({ ok: true });
    expect(await invoke(CHANNELS.status, '/not/chosen')).toMatchObject({ ok: false });
    expect(starts()).toEqual([
      ['status', `--repo=${repo}`, '--json'],
      ['status', '--json'],
    ]);
  });

  it('does not start a find for a repository that was left while waiting', async () => {
    const release = held();
    const find = invoke(CHANNELS.find, repo);
    invoke(CHANNELS.leaveRepo, repo);
    release();
    expect(await find).toMatchObject({ ok: false, reason: 'cancelled' });
    await later();
    expect(starts()).toEqual([]);
  });

  it('does not start calls waiting when everything is stopped', async () => {
    const release = held();
    const status = invoke(CHANNELS.status);
    stopAll();
    release();
    expect(await status).toMatchObject({ ok: false, reason: 'cancelled' });
    await later();
    expect(starts()).toEqual([]);
  });

  it('does not start a run that was cancelled while waiting, and the next run still starts', async () => {
    let release = held();
    const first = invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1);
    invoke(CHANNELS.cancelRun);
    release();
    expect(await first).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(starts()).toEqual([]);
    release = held();
    const second = invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1);
    release();
    await second;
    expect(starts().map((a) => a[0])).toEqual(['run']);
  });

  it.skipIf(process.platform === 'win32')(
    'holds engine calls until the environment is ready, then no longer',
    async () => {
      const shell = path.join(dir, 'slow-sh');
      fs.writeFileSync(
        shell,
        '#!/bin/sh\nsleep 0.4\nexec /usr/bin/env -i OPENAI_API_KEY="from the shell" /bin/sh -c "$4"\n',
        { mode: 0o755 },
      );
      gate = readLoginEnv({ shell, platform: 'linux', fromTerminal: false, log: () => {} }).then(
        (found) => {
          env = { ...env, ...found };
        },
      );
      const status = invoke(CHANNELS.status);
      const run = invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1);
      await new Promise((r) => setTimeout(r, 150));
      expect(starts()).toEqual([]);
      expect((await status).ok).toBe(true);
      await run;
      expect(keysSeen.length).toBeGreaterThan(0);
      expect(keysSeen.every((k) => k === 'from the shell')).toBe(true);
      await invoke(CHANNELS.status);
      expect(starts().filter((argv) => argv[0] === 'status')).toHaveLength(2);
    },
  );

  it('answers a repeat of a question still being answered from the same engine', async () => {
    const first = invoke(CHANNELS.suggest, repo, 'research', false);
    const again = invoke(CHANNELS.suggest, repo, 'research', true);
    const other = invoke(CHANNELS.suggest, repo, 'support', false);
    const statuses = [invoke(CHANNELS.status), invoke(CHANNELS.status)];
    const [a, b, c] = await Promise.all([first, again, other]);
    await Promise.all(statuses);
    expect(a.ok).toBe(true);
    expect(b).toBe(a);
    expect(c.ok).toBe(true);
    expect(
      starts()
        .map((argv) => argv[0])
        .sort(),
    ).toEqual(['status', 'suggest', 'suggest']);
    // Once answered, the same question starts an engine again.
    await invoke(CHANNELS.status);
    expect(starts().filter((argv) => argv[0] === 'status')).toHaveLength(2);
  });

  it(`refuses more than ${String(MAX_ENGINES)} engines at once as busy`, async () => {
    const pending = Array.from({ length: MAX_ENGINES }, (_, i) =>
      invoke(CHANNELS.suggest, repo, `agent ${String(i)}`, false),
    );
    expect(await invoke(CHANNELS.suggest, repo, 'one more', false)).toEqual({
      ok: false,
      reason: 'busy',
      error: expect.stringContaining('as many engines'),
    });
    expect(await invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 1)).toMatchObject({
      reason: 'busy',
    });
    for (const outcome of await Promise.all(pending)) expect(outcome.ok).toBe(true);
    expect(starts()).toHaveLength(MAX_ENGINES);
    expect((await invoke(CHANNELS.status)).ok).toBe(true);
  });

  it('sends checked progress on its one channel, then returns the result', async () => {
    env = { FAKE_ENGINE_NOISE: '1' };
    const w = window();
    const outcome = await w.run(repo, 'simpleqa_verified', 'research', 3, null);
    expect(outcome.ok).toBe(true);
    expect(new Set(w.sent.map(([channel]) => channel))).toEqual(new Set([CHANNELS.onRunProgress]));
    expect(w.sent.map(([, p]) => p)).toEqual([
      { event: 'start', tasks: 3 },
      expect.objectContaining({ event: 'task', done: 1, tasks: 3 }),
      expect.objectContaining({ event: 'task', done: 2, tasks: 3 }),
      expect.objectContaining({ event: 'task', done: 3, tasks: 3, notAttempted: 1 }),
    ]);
  });

  it('passes on a task that failed and was run again, which is counted once', async () => {
    env = { FAKE_ENGINE_RETRY: '1' };
    const w = window();
    expect((await w.run(repo, 'browse_comp', 'research', 2, null)).ok).toBe(true);
    expect(w.sent.map(([, p]) => p)).toEqual([
      { event: 'start', tasks: 2 },
      expect.objectContaining({ done: 1, correct: 0, errors: 1 }),
      expect.objectContaining({ done: 1, correct: 1, errors: 0 }),
      expect.objectContaining({ done: 2, errors: 0 }),
    ]);
  });

  it('sends nothing more once a run is cancelled', async () => {
    env = { FAKE_ENGINE_TASK_MS: '100' };
    const w = window();
    const running = w.run(repo, 'browse_comp', 'research', 50, null);
    await new Promise((r) => setTimeout(r, 450));
    await invoke(CHANNELS.cancelRun);
    expect(await running).toMatchObject({ ok: false, reason: 'cancelled' });
    const count = w.sent.length;
    expect(count).toBeGreaterThan(0);
    await new Promise((r) => setTimeout(r, 300));
    expect(w.sent).toHaveLength(count);
  });

  it('says the engine is too old when it does not know --progress', async () => {
    env = { FAKE_ENGINE_OLD: '1', FAKE_ENGINE_LOG: log };
    const w = window();
    expect(await w.run(repo, 'simpleqa_verified', 'research', 3, null)).toEqual({
      ok: false,
      reason: 'engine',
      error: ENGINE_TOO_OLD,
    });
    // Not started again without the flag.
    expect(starts()).toHaveLength(1);
  });

  it('refuses a customer model it would not put on the command line, without starting the engine', async () => {
    const w = window();
    expect(await w.run(repo, 'tau2_retail', 'support', 3, 'openai/gpt-4.1 --full')).toMatchObject({
      ok: false,
      reason: 'invalid',
    });
    expect(starts()).toEqual([]);
    const ok = await w.run(repo, 'tau2_retail', 'support', 2, 'openai/gpt-4.1-2025-04-14');
    expect(ok).toMatchObject({ ok: true, value: { grader: null } });
    expect(starts()[0]).toContain('--user-model=openai/gpt-4.1-2025-04-14');
  });

  it('starts afresh after leaving a repository, not sharing the call being stopped', async () => {
    const left = invoke(CHANNELS.suggest, repo, 'research', false);
    await new Promise((r) => setTimeout(r, 200));
    await invoke(CHANNELS.leaveRepo, repo);
    const back = invoke(CHANNELS.suggest, repo, 'research', false);
    expect(back).not.toBe(left);
    expect(await left).toMatchObject({ ok: false, reason: 'cancelled' });
    expect((await back).ok).toBe(true);
  });

  it('stops Claude Code looking for an agent, and nothing else', async () => {
    const looking = invoke(CHANNELS.propose, repo);
    const suggesting = invoke(CHANNELS.suggest, repo, 'research', false);
    await new Promise((r) => setTimeout(r, 200));
    await invoke(CHANNELS.cancelPropose);
    expect(await looking).toMatchObject({ ok: false, reason: 'cancelled' });
    expect((await suggesting).ok).toBe(true);
  });

  it('says which files Claude Code opens as it looks', async () => {
    const w = window();
    const found = await w.invoke(CHANNELS.propose, repo);
    expect(found).toMatchObject({ ok: true, value: { agents: [{ name: 'support' }] } });
    expect(w.sent.map(([channel]) => channel)).toEqual(Array(4).fill(CHANNELS.onLookProgress));
    expect(w.sent.at(-1)?.[1]).toEqual({ file: 'shop/tools.py', opened: 3 });
  });

  it("doesn't take what a stopped look still says for the next one's", async () => {
    env = { FAKE_ENGINE_IGNORE_TERM: '1', FAKE_ENGINE_DELAY_MS: '600' };
    const w = window();
    const first = w.invoke(CHANNELS.propose, repo);
    await vi.waitFor(() => expect(w.sent).toHaveLength(1), 5000);
    await invoke(CHANNELS.cancelPropose);
    env = {};
    expect(await w.invoke(CHANNELS.propose, repo)).toMatchObject({ ok: true });
    expect(await first).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(w.sent).toHaveLength(1 + 4);
  });

  it('asks an agent a question, and stops that and nothing else', async () => {
    env = {};
    expect(await invoke(CHANNELS.tryAgent, repo, 'research', '')).toMatchObject({
      ok: true,
      value: { answer: 'I answer research questions by searching the web.' },
    });
    // That an agent didn't answer is an answer about it.
    env = { FAKE_TRY: 'fail' };
    expect(await invoke(CHANNELS.tryAgent, repo, 'research', 'Hi?')).toMatchObject({
      ok: true,
      value: { answer: null, details: "ModuleNotFoundError: No module named 'tavily'" },
    });
    expect(await invoke(CHANNELS.tryAgent, '/etc', 'research', '')).toMatchObject({
      reason: 'invalid',
    });
    env = { FAKE_ENGINE_DELAY_MS: '1000' };
    const trying = invoke(CHANNELS.tryAgent, repo, 'research', '');
    const looking = invoke(CHANNELS.propose, repo);
    await new Promise((r) => setTimeout(r, 200));
    await invoke(CHANNELS.cancelTry);
    expect(await trying).toMatchObject({ ok: false, reason: 'cancelled' });
    expect((await looking).ok).toBe(true);
  });

  it('takes a folder off the list, after which nothing is done in it', async () => {
    expect(await invoke(CHANNELS.forgetRepo, repo)).toEqual([]);
    expect(await invoke(CHANNELS.recentRepos)).toEqual([]);
    expect(await invoke(CHANNELS.find, repo)).toMatchObject({ ok: false, reason: 'invalid' });
    expect(starts()).toEqual([]);
  });

  it('changes gg-eval.yaml one at a time, and finds agents again after each', async () => {
    const before = invoke(CHANNELS.find, repo);
    const changes = [
      invoke(CHANNELS.add, repo, [RESEARCH]),
      invoke(CHANNELS.remove, repo, ['research']),
    ];
    const order: string[] = [];
    void changes[0]?.then(() => order.push(`add, with ${String(starts().length)} started`));
    expect(await Promise.all(changes)).toMatchObject([{ ok: true }, { ok: true }]);
    // The second starts once the first is done: with the find, that is 2 started and not 3.
    expect(order).toEqual(['add, with 2 started']);
    expect((await before).ok).toBe(true);
    expect(await invoke(CHANNELS.remove, repo, ['--help'])).toMatchObject({ ok: true });
    expect(starts().at(-1)).toEqual(['remove', `--repo=${repo}`, '--', '--help']);
    expect(await invoke(CHANNELS.remove, '/etc', ['research'])).toMatchObject({
      reason: 'invalid',
    });
  });

  it('starts no change that waits for another once the window closes, but does when the folder is left', async () => {
    const change = async (leave: () => void) => {
      const release = held();
      const changes = [
        invoke(CHANNELS.add, repo, [RESEARCH]),
        invoke(CHANNELS.remove, repo, ['research']),
      ];
      await later();
      leave();
      release();
      const outcomes = await Promise.all(changes);
      await later();
      return outcomes.map((o) => o.ok);
    };
    expect(await change(stopAll)).toEqual([false, false]);
    expect(starts()).toEqual([]);
    expect(await change(() => void invoke(CHANNELS.leaveRepo, repo))).toEqual([true, true]);
    expect(starts().map((argv) => argv[0])).toEqual(['add', 'remove']);
  });

  it("doesn't answer a find with one that began before gg-eval.yaml changed", async () => {
    env = { FAKE_ENGINE_LOG: log, FAKE_FIND_MS: '1500' };
    const before = invoke(CHANNELS.find, repo);
    await invoke(CHANNELS.remove, repo, ['research']);
    await Promise.all([before, invoke(CHANNELS.find, repo)]);
    expect(starts().filter((argv) => argv[0] === 'find')).toHaveLength(2);
  });

  it("opens a known repository's own gg-eval.yaml, and nothing that it links to", async () => {
    const file = path.join(repo, 'gg-eval.yaml');
    shown.length = 0;
    await invoke(CHANNELS.openAgentsFile, repo);
    fs.writeFileSync(file, 'agents: []');
    await invoke(CHANNELS.openAgentsFile, dir);
    expect([...opened, ...shown]).toEqual([]);
    await invoke(CHANNELS.openAgentsFile, repo);
    expect(opened).toEqual([file]);
    fs.rmSync(file);
    fs.symlinkSync(path.join(dir, 'elsewhere'), file);
    await invoke(CHANNELS.openAgentsFile, repo);
    expect(opened).toEqual([file]);
    expect(shown).toEqual([file]);
  });

  it('saves only a proposal with an id the engine could have made', async () => {
    env = { FAKE_ENGINE_LOG: log };
    const found = await invoke(CHANNELS.propose, repo);
    if (!found.ok) throw new Error(found.error);
    const { id } = found.value as { id: string };
    expect(await invoke(CHANNELS.accept, repo, id)).toMatchObject({ ok: true });
    expect(await invoke(CHANNELS.accept, repo, '--help')).toMatchObject({ reason: 'invalid' });
    expect(await invoke(CHANNELS.accept, '/etc', id)).toMatchObject({ reason: 'invalid' });
    expect(starts().map((argv) => argv[0])).toEqual(['propose', 'accept']);
  });

  it('gives looking for agents 5 minutes, and then says what to do', async () => {
    // The first call after launch gets longer.
    env = {};
    await invoke(CHANNELS.status);
    env = { FAKE_ENGINE_MODE: 'hang' };
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      let answer: Outcome<unknown> | null = null;
      const finding = invoke(CHANNELS.find, repo).then((outcome) => {
        answer = outcome;
      });
      await vi.advanceTimersByTimeAsync(FIND - 1000);
      expect(answer).toBeNull();
      await vi.advanceTimersByTimeAsync(1000);
      // The engine may take the ask to stop, or be killed when that has had its time.
      await vi.advanceTimersByTimeAsync(5000);
      await finding;
      expect(answer).toEqual({
        ok: false,
        reason: 'engine',
        error:
          "The engine didn't answer within 5 minutes, so gg-eval stopped it. " +
          'Choose the folder your agents are in, rather than one that holds much more.',
      });
    } finally {
      vi.useRealTimers();
    }
  });

  it('passes on what the window reports only when it has the right shape and a folder it chose', () => {
    states.length = 0;
    const state = {
      canStart: true,
      canCancel: false,
      theme: 'dark',
      section: 'evals',
      folder: repo,
    };
    void invoke(CHANNELS.windowState, state);
    void invoke(CHANNELS.windowState, { ...state, folder: '/etc' });
    expect(() => invoke(CHANNELS.windowState, { ...state, section: 'settings' })).toThrow();
    expect(() => invoke(CHANNELS.windowState, 'state')).toThrow();
    expect(states).toEqual([state, { ...state, folder: null }]);
  });

  it('stops a running eval and waits for it, for a quit', async () => {
    env = { FAKE_ENGINE_TASK_MS: '100' };
    const running = window().run(repo, 'browse_comp', 'research', 50, null, null);
    await new Promise((r) => setTimeout(r, 450));
    expect(runGoing()).toBe(true);
    await stopRun();
    expect(runGoing()).toBe(false);
    expect(await running).toMatchObject({ ok: false, reason: 'cancelled' });
    await stopRun();
  });
});

describe("a run's log", () => {
  /** The runs `results` lists, with their logs made where the fake engine says they are. */
  async function listed() {
    const outcome = await invoke(CHANNELS.results, repo);
    if (!outcome.ok) throw new Error(outcome.error);
    const runs = outcome.value as { log: string; tasks: { id: string }[] }[];
    fs.mkdirSync(path.join(repo, '.gg-eval', 'logs'), { recursive: true });
    for (const r of runs) fs.writeFileSync(r.log, '');
    return runs;
  }

  it("reads a run's tasks, or one task, from a log that results gave", async () => {
    const [first] = await listed();
    if (!first) throw new Error('no runs');
    const all = await invoke(CHANNELS.showRun, repo, first.log, null);
    expect(all).toMatchObject({ ok: true, value: { log: first.log } });
    const id = first.tasks[0]?.id ?? '';
    const one = await invoke(CHANNELS.showRun, repo, first.log, { id, epoch: 1 });
    expect(one).toMatchObject({ ok: true, value: { tasks: [{ id, leftOut: false }] } });
    expect(starts().at(-1)).toEqual([
      'show',
      `--repo=${repo}`,
      '--json',
      `--task=${id}`,
      '--epoch=1',
      '--',
      first.log,
    ]);
  });

  it("refuses a log it wasn't given, or one outside the repository's logs", async () => {
    const [first] = await listed();
    if (!first) throw new Error('no runs');
    const elsewhere = path.join(dir, 'x.eval');
    fs.writeFileSync(elsewhere, '');
    for (const log of [elsewhere, path.join(repo, '.gg-eval', 'logs', 'made-up.eval'), 7]) {
      expect(await invoke(CHANNELS.showRun, repo, log, null)).toMatchObject({
        ok: false,
        reason: 'invalid',
      });
    }
    expect(await invoke(CHANNELS.showRun, repo, first.log, { id: 'x', epoch: 0 })).toMatchObject({
      ok: false,
      reason: 'invalid',
    });
    const before = starts().filter((argv) => argv[0] === 'show');
    expect(before).toEqual([]);
  });

  it('shows only a log of a known repository in its folder', async () => {
    const [first] = await listed();
    if (!first) throw new Error('no runs');
    shown.length = 0;
    await invoke(CHANNELS.showLog, path.join(dir, 'x.eval'));
    await invoke(CHANNELS.showLog, first.log);
    expect(shown).toEqual([first.log]);
  });
});

describe('sharing a run', () => {
  async function first() {
    const outcome = await invoke(CHANNELS.results, repo);
    if (!outcome.ok) throw new Error(outcome.error);
    const runs = outcome.value as { log: string; agent: string }[];
    fs.mkdirSync(path.join(repo, '.gg-eval', 'logs'), { recursive: true });
    for (const r of runs) fs.writeFileSync(r.log, '');
    const run = runs[0];
    if (!run) throw new Error('no runs');
    return run;
  }

  it("builds the page from the engine's results, with the repository's name only when asked", async () => {
    const run = await first();
    const preview = await invoke(CHANNELS.sharePreview, repo, run.log, { repository: false });
    if (!preview.ok) throw new Error(preview.error);
    const { html, fileName } = preview.value as { html: string; fileName: string };
    expect(html.startsWith('<!doctype html>')).toBe(true);
    expect(html).toContain(`<h1>${run.agent} (`);
    expect(fileName).toMatch(new RegExp(`^${run.agent}-[a-z0-9_]+-\\d{4}-\\d{2}-\\d{2}\\.html$`));
    // Nothing of where it ran, or of what the tasks said.
    expect(html).not.toContain(dir);
    expect(html).not.toContain('.gg-eval');
    expect(html).not.toContain('<dt>Repository</dt>');
    const named = await invoke(CHANNELS.sharePreview, repo, run.log, { repository: true });
    expect(named.ok && (named.value as { html: string }).html).toContain(
      '<dt>Repository</dt><dd>repo</dd>',
    );
  });

  async function previewed(log: string, repository: boolean) {
    const preview = await invoke(CHANNELS.sharePreview, repo, log, { repository });
    if (!preview.ok) throw new Error(preview.error);
    return preview.value as { token: string; html: string };
  }

  it('saves the page that was shown, byte for byte, only where the Save dialog says', async () => {
    const run = await first();
    const shown = await previewed(run.log, true);
    // A later preview, and an engine that no longer answers, change nothing: Save reads nothing again.
    await previewed(run.log, false);
    env = { ...env, FAKE_ENGINE_MODE: 'fail' };
    const file = path.join(dir, 'shared.html');
    saveAs.path = file;
    expect(await invoke(CHANNELS.shareSave, shown.token)).toEqual({
      ok: true,
      value: 'shared.html',
    });
    expect(fs.readFileSync(file, 'utf8')).toBe(shown.html);
    expect(shown.html).toContain('<dt>Repository</dt>');
    expect(fs.readdirSync(dir).filter((f) => f.endsWith('.tmp'))).toEqual([]);
  });

  it('spends a token when its Save dialog opens, saved or not', async () => {
    const run = await first();
    const { token } = await previewed(run.log, false);
    saveAs.path = null;
    expect(await invoke(CHANNELS.shareSave, token)).toEqual({ ok: true, value: null });
    saveAs.opened = 0;
    saveAs.path = path.join(dir, 'again.html');
    expect(await invoke(CHANNELS.shareSave, token)).toMatchObject({ reason: 'invalid' });
    expect(saveAs.opened).toBe(0);
    expect(fs.existsSync(path.join(dir, 'again.html'))).toBe(false);
  });

  it('opens one Save dialog at a time, and a token saves once however it is asked', async () => {
    const run = await first();
    const one = await previewed(run.log, false);
    const two = await previewed(run.log, true);
    let close = () => {};
    saveAs.open = new Promise((done) => {
      close = done;
    });
    saveAs.path = path.join(dir, 'one.html');
    saveAs.opened = 0;
    const saving = invoke(CHANNELS.shareSave, one.token);
    await new Promise((r) => setTimeout(r, 20));
    expect(await invoke(CHANNELS.shareSave, two.token)).toMatchObject({ reason: 'busy' });
    expect(await invoke(CHANNELS.shareSave, one.token)).toMatchObject({ reason: 'busy' });
    close();
    saveAs.open = null;
    expect(await saving).toEqual({ ok: true, value: 'one.html' });
    expect(saveAs.opened).toBe(1);
    // The one that waited saves after, and the first can't again.
    expect(await invoke(CHANNELS.shareSave, one.token)).toMatchObject({ reason: 'invalid' });
    saveAs.path = path.join(dir, 'two.html');
    expect(await invoke(CHANNELS.shareSave, two.token)).toEqual({ ok: true, value: 'two.html' });
    expect(fs.readFileSync(path.join(dir, 'one.html'), 'utf8')).toBe(one.html);
    expect(fs.readFileSync(path.join(dir, 'two.html'), 'utf8')).toBe(two.html);
  });

  it("refuses a run it wasn't given, choices it doesn't have, or a token it didn't make, before the Save dialog opens", async () => {
    const run = await first();
    saveAs.opened = 0;
    for (const options of [null, {}, { repository: 'yes' }, { repository: false, path: '/x' }, []])
      expect(await invoke(CHANNELS.sharePreview, repo, run.log, options)).toMatchObject({
        reason: 'invalid',
      });
    const elsewhere = path.join(repo, '.gg-eval', 'logs', 'made-up.eval');
    fs.writeFileSync(elsewhere, '');
    for (const log of [elsewhere, 7, path.join(dir, 'x.eval')])
      expect(await invoke(CHANNELS.sharePreview, repo, log, { repository: false })).toMatchObject({
        reason: 'invalid',
      });
    for (const token of [null, 7, '', 'x'.repeat(32), '../'.repeat(11), { token: 'x' }])
      expect(await invoke(CHANNELS.shareSave, token)).toMatchObject({ reason: 'invalid' });
    expect(saveAs.opened).toBe(0);
  });
});
