// Adding an agent that a command starts or that answers at a web address: what the person sees before it is saved, and
// that nothing the page says gets round it.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Connections } from '../src/main/connections';
import type { RepoStore } from '../src/main/repos';
import type { FolderToAgree, Outcome } from '../src/shared/api';
import { CHANNELS } from '../src/shared/channels';

type Handler = (event: unknown, ...args: unknown[]) => Promise<Outcome<unknown>>;
const handlers = vi.hoisted(() => new Map<string, Handler>());
const asked = vi.hoisted(() => ({
  options: [] as { message: string; detail: string; buttons: string[]; defaultId: number }[],
  answer: 0,
  open: null as Promise<void> | null,
}));

vi.mock('electron', () => ({
  ipcMain: {
    handle: (channel: string, fn: Handler) => {
      handlers.set(channel, fn);
    },
  },
  BrowserWindow: { getFocusedWindow: () => null },
  clipboard: {},
  app: {},
  dialog: {
    showMessageBox: async (options: (typeof asked.options)[number]) => {
      asked.options.push(options);
      const response = asked.answer;
      await asked.open;
      return { response };
    },
  },
  shell: {},
}));

const { registerIpc, killAll } = await import('../src/main/ipc');
const { shownCommand } = await import('../src/main/agent-to-add');

const YES = 0;
const NO = 1;
let dir: string;
let repo: string;
let env: Record<string, string>;
let trusted: boolean;

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-other-'));
  repo = path.join(dir, 'kiku');
  fs.mkdirSync(path.join(repo, 'apps', 'bot'), { recursive: true });
  env = { FAKE_ENGINE_LOG: path.join(dir, 'argv') };
  trusted = true;
  Object.assign(asked, { options: [], answer: YES, open: null });
  registerIpc({
    ready: Promise.resolve(),
    engine: () => ({
      file: process.execPath,
      args: [path.join(import.meta.dirname, 'fake-engine.mjs')],
      env: { ...process.env, ...env },
      viaUv: false,
    }),
    repos: {
      allowed: (r: unknown) => (r === repo || r === path.join(dir, 'other') ? r : null),
    } as unknown as RepoStore,
    connections: { forEngine: () => ({}), added: () => null } as unknown as Connections,
    trusted: () => trusted,
    onWindowState: () => {},
  });
});

afterEach(() => {
  killAll();
  fs.rmSync(dir, { recursive: true, force: true });
});

const starts = (): string[][] =>
  fs.existsSync(path.join(dir, 'argv'))
    ? fs
        .readFileSync(path.join(dir, 'argv'), 'utf8')
        .split('\n')
        .filter(Boolean)
        .map((line) => JSON.parse(line) as string[])
    : [];
const sender = { send: () => {}, isDestroyed: () => false };
const invoke = async (channel: string, ...args: unknown[]) => {
  const handler = handlers.get(channel);
  if (!handler) throw new Error(`no handler for ${channel}`);
  return handler({ sender }, ...args);
};
const add = (agent: unknown, folder: unknown = repo) => invoke(CHANNELS.addOther, folder, agent);

const COMMAND = {
  type: 'command',
  name: 'bot',
  command: 'node "my bot.js" --ask={question}',
  folder: 'apps/bot',
  answer: 'result.text',
};
const HTTP = {
  type: 'http',
  name: 'bot',
  address: 'https://Agent.example.com/v1',
  model: 'support',
  body: null,
  answer: '',
  variable: 'ACME_API_KEY',
};

describe('an agent that a command starts', () => {
  it('is saved after a change to gg-eval.yaml that is still going', async () => {
    const order: string[] = [];
    const removing = invoke(CHANNELS.remove, repo, ['old']).then(() =>
      order.push(`removed, with ${String(starts().length)} started`),
    );
    expect(await add(COMMAND)).toEqual({ ok: true, value: null });
    await removing;
    expect(order).toEqual(['removed, with 1 started']);
    expect(starts().map((argv) => argv[0])).toEqual(['remove', 'add-command']);
  });

  it('is saved once the person agreed to all of what it starts', async () => {
    expect(await add(COMMAND)).toEqual({ ok: true, value: null });
    const [question] = asked.options;
    expect(question).toMatchObject({
      message: 'Let evals start this command?',
      buttons: ['Save This Command', 'Cancel'],
      defaultId: NO,
      cancelId: NO,
    });
    expect(question?.detail).toContain('node "my bot.js" --ask={question}\n');
    expect(question?.detail).toContain(`in ${path.join('kiku', 'apps', 'bot')}, with your own`);
    expect(starts()).toEqual([
      [
        'add-command',
        `--repo=${repo}`,
        '--folder=apps/bot',
        `--agreed-folder=${fs.realpathSync.native(path.join(repo, 'apps', 'bot'))}`,
        '--answer=result.text',
        ...['--', 'bot', 'node', 'my bot.js', '--ask={question}'],
      ],
    ]);
  });

  it("isn't saved when they cancel", async () => {
    asked.answer = NO;
    expect(await add(COMMAND)).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(starts()).toEqual([]);
  });

  it('is shown word by word as it will be started', () => {
    for (const [command, shown] of [
      [['node', 'bot.js'], 'node bot.js'],
      [['a b', '', 'c;d', '$(x)'], '"a b" "" "c;d" "$(x)"'],
      [['say "hi"'], '"say \\"hi\\""'],
      // Another alphabet's letters that look like these stand out.
      [['n\u043ede'], '"n\u043ede"'],
      [['C:\\bots\\a.exe'], 'C:\\bots\\a.exe'],
    ] as const)
      expect(shownCommand([...command])).toBe(shown);
  });

  it('is refused before anything is asked when the person could not see it right', async () => {
    for (const bad of [
      { ...COMMAND, command: 'node bot.js\nrm x' },
      { ...COMMAND, command: 'node \u202egnp.js' },
      { ...COMMAND, command: 'node a\u200bb' },
      { ...COMMAND, command: 'node a\ufe0f' },
      { ...COMMAND, command: `node ${'a'.repeat(600)}` },
      { ...COMMAND, command: 'node "bot.js' },
      { ...COMMAND, command: ' ' },
      { ...COMMAND, command: ['node'] },
      { ...COMMAND, folder: '../other' },
      { ...COMMAND, folder: '/etc' },
      { ...COMMAND, folder: 'gone' },
      { ...COMMAND, name: 'a\u202eb' },
      { ...COMMAND, name: '' },
      { ...COMMAND, type: 'python' },
      { ...COMMAND, answer: undefined },
      null,
      [],
    ])
      expect(await add(bad)).toMatchObject({ ok: false, reason: 'invalid' });
    expect(asked.options).toEqual([]);
    expect(starts()).toEqual([]);
  });

  it('shows and saves where a link to a folder leads, and refuses one that leads out', async () => {
    // Windows makes this kind of link without asking for more rights.
    fs.symlinkSync(path.join(repo, 'apps', 'bot'), path.join(repo, 'link'), 'junction');
    fs.mkdirSync(path.join(dir, 'outside'));
    fs.symlinkSync(path.join(dir, 'outside'), path.join(repo, 'out'), 'junction');
    expect(await add({ ...COMMAND, folder: 'link' })).toMatchObject({ ok: true });
    // So that the engine refuses it if a link leads it elsewhere by then.
    const bot = fs.realpathSync.native(path.join(repo, 'apps', 'bot'));
    expect(starts()[0]).toContain(`--agreed-folder=${bot}`);
    expect(asked.options[0]?.detail).toContain(`in ${path.join('kiku', 'apps', 'bot')},`);
    expect(starts()[0]).toContain('--folder=apps/bot');
    expect(await add({ ...COMMAND, folder: 'out' })).toMatchObject({ reason: 'invalid' });
    expect(asked.options).toHaveLength(1);
  });

  it('is only for a page and a folder that the person opened', async () => {
    expect(await add(COMMAND, dir)).toMatchObject({ ok: false });
    trusted = false;
    await add(COMMAND).catch(() => null);
    expect(asked.options).toEqual([]);
    expect(starts()).toEqual([]);
  });

  it('waits for the question that is open', async () => {
    let release = () => {};
    asked.open = new Promise<void>((resolve) => {
      release = resolve;
    });
    asked.answer = NO;
    const first = add(COMMAND);
    await vi.waitFor(() => expect(asked.options).toHaveLength(1));
    asked.answer = YES;
    expect(await add({ ...COMMAND, command: 'other' })).toMatchObject({ reason: 'busy' });
    release();
    expect(await first).toMatchObject({ reason: 'cancelled' });
    expect(starts()).toEqual([]);
  });
});

describe('an agent at a web address', () => {
  it('is saved once the person agreed to where questions and which key go', async () => {
    expect(await add(HTTP)).toEqual({ ok: true, value: null });
    const [question] = asked.options;
    expect(question?.message).toBe("Send evals' questions to agent.example.com?");
    expect(question?.detail).toContain('to https://agent.example.com/v1/chat/completions.');
    expect(question?.detail).toContain('the key in ACME_API_KEY');
    expect(starts()).toEqual([
      [
        'add-http',
        `--repo=${repo}`,
        '--model=support',
        '--key-from=ACME_API_KEY',
        ...['--', 'bot', 'https://agent.example.com/v1'],
      ],
    ]);
    asked.answer = NO;
    expect(await add(HTTP)).toMatchObject({ reason: 'cancelled' });
    expect(starts()).toHaveLength(1);
  });

  it('is shown as the engine asks it, which adds to one like OpenAI', async () => {
    // As in engine/tests/test_other_agents.py.
    const asks = {
      'https://a.example.com/v1': 'https://a.example.com/v1/chat/completions',
      'https://a.example.com/v1//': 'https://a.example.com/v1/chat/completions',
      'https://a.example.com/': 'https://a.example.com/chat/completions',
      'https://a.example.com/v1/chat/completions/': 'https://a.example.com/v1/chat/completions',
    };
    asked.answer = NO;
    for (const [address, whole] of Object.entries(asks)) {
      await add({ ...HTTP, address });
      expect(asked.options.at(-1)?.detail).toContain(`send their questions to ${whole}. With`);
      await add({ ...HTTP, address, model: '', body: '{"q": "{question}"}', answer: 'a' });
      expect(asked.options.at(-1)?.detail).toContain(`send their questions to ${address}. With`);
    }
  });

  it('on this computer is asked about only when it is sent a key', async () => {
    const here = { ...HTTP, address: 'http://127.0.0.1:8000/ask/', variable: '', model: '' };
    const body = '{"q":\n "{question}"}';
    expect(await add({ ...here, body, answer: 'output.0.text' })).toMatchObject({ ok: true });
    expect(asked.options).toEqual([]);
    expect(starts()).toEqual([
      [
        'add-http',
        `--repo=${repo}`,
        `--body=${body}`,
        '--answer=output.0.text',
        ...['--', 'bot', 'http://127.0.0.1:8000/ask/'],
      ],
    ]);
    await add({ ...here, variable: 'ACME_API_KEY' });
    expect(asked.options).toHaveLength(1);
  });

  it('is refused with a plain reason, which never has a key', async () => {
    const key = 'sk-made-up-0123456789';
    for (const bad of [
      { ...HTTP, variable: key },
      { ...HTTP, address: `https://me:${key}@agent.example.com` },
      { ...HTTP, address: 'http://agent.example.com' },
      { ...HTTP, address: 'file:///etc/passwd' },
      { ...HTTP, body: undefined },
      { ...HTTP, body: '' },
      { ...HTTP, body: ' \n' },
      { ...HTTP, body: 'null' },
      { ...HTTP, body: '["{question}"]' },
      { ...HTTP, body: '{' },
    ]) {
      const said = await add(bad);
      expect(said).toMatchObject({ ok: false, reason: 'invalid' });
      expect(JSON.stringify(said)).not.toContain(key);
    }
    expect(asked.options).toEqual([]);
    expect(starts()).toEqual([]);
  });
});

describe('a run on an agent that the person has not agreed to', () => {
  const run = (...more: unknown[]) =>
    invoke(CHANNELS.run, repo, 'simpleqa_verified', 'research', 5, ...more);
  const says = (what: object) => {
    env.FAKE_AGREE = path.join(dir, 'agree.json');
    fs.writeFileSync(env.FAKE_AGREE, JSON.stringify(what));
  };
  const A = 'a'.repeat(32);
  const B = 'b'.repeat(32);
  const address = 'https://agent.example.com/v1/chat/completions';
  const agreements = () => starts().map((a) => a.filter((x) => x.startsWith('--agree=')));
  /** Keeps the question open until it is called. */
  const held = () => {
    let release = () => {};
    asked.open = new Promise<void>((resolve) => {
      release = resolve;
    });
    return () => {
      release();
    };
  };
  beforeEach(() => {
    says({ agree: A, address, variables: ['ACME_API_KEY'] });
  });

  it('asks them, by what the engine read, and then runs', async () => {
    expect(await run()).toMatchObject({ ok: true });
    expect(asked.options).toHaveLength(1);
    expect(asked.options[0]?.message).toBe("Send evals' questions to agent.example.com?");
    expect(asked.options[0]?.detail).toContain('the key in ACME_API_KEY');
    expect(agreements()).toEqual([[], [`--agree=${A}`]]);
  });

  it('shows a command whole, and where it runs', async () => {
    says({ agree: A, command: ['node', 'my bot.js'], folder: 'apps' });
    expect(await run()).toMatchObject({ ok: true });
    expect(asked.options[0]).toMatchObject({
      message: 'Let evals start this command?',
      buttons: ['Start It', 'Cancel'],
      defaultId: NO,
    });
    expect(asked.options[0]?.detail).toContain('node "my bot.js"\n');
    expect(asked.options[0]?.detail).toContain(`in ${path.join('kiku', 'apps')},`);
  });

  it('asks about the code of a folder, by its whole path, and then runs', async () => {
    says({ agree: A, code_from: repo });
    expect(await run()).toMatchObject({ ok: true });
    expect(asked.options).toHaveLength(1);
    expect(asked.options[0]).toMatchObject({
      message: 'Running this agent runs code from kiku on this computer.',
      buttons: ['Run It', 'Cancel'],
      defaultId: NO,
      cancelId: NO,
    });
    expect(asked.options[0]?.detail).toContain(`${repo}\n\n`);
    expect(asked.options[0]?.detail).toContain('gg-eval asks once for each folder.');
    expect(agreements()).toEqual([[], [`--agree=${A}`]]);
  });

  it("writes out what doesn't show in a folder's name", async () => {
    const odd = path.join(repo, 'Zürich \u202e日本');
    says({ agree: A, code_from: odd });
    asked.answer = NO;
    expect(await run()).toMatchObject({ reason: 'cancelled' });
    expect(asked.options[0]?.message).toContain('code from Zürich \\u{202e}日本 on');
    expect(asked.options[0]?.detail).not.toContain('\u202e');
    expect(starts()).toHaveLength(1);
  });

  it('asks one question about a command and the code of its folder', async () => {
    says({ agree: A, command: ['node', 'bot.js'], folder: '.', code_from: repo });
    expect(await run()).toMatchObject({ ok: true });
    expect(asked.options).toHaveLength(1);
    expect(asked.options[0]?.message).toBe('Let evals start this command?');
    expect(asked.options[0]?.detail).toContain('node bot.js\n');
    expect(asked.options[0]?.detail).toContain(
      `runs code from kiku on this computer, which you agree to for the folder's other agents too:\n\n${repo}`,
    );
  });

  it("starts nothing that it can't show as it is", async () => {
    for (const last of ['\u202egnp.js', 'a'.repeat(700), 'a\nb']) {
      says({ agree: A, command: ['node', last], folder: '.' });
      expect(await run()).toMatchObject({ ok: false, reason: 'engine' });
    }
    expect(asked.options).toEqual([]);
    expect(agreements()).toEqual([[], [], []]);
  });

  it('asks again when gg-eval.yaml changed while it asked, and runs only what was shown last', async () => {
    const release = held();
    const outcome = run();
    await vi.waitFor(() => expect(asked.options).toHaveLength(1), 4000);
    says({ agree: B, address, variables: ['ACME_API_KEY', 'OTHER_API_KEY'] });
    release();
    expect(await outcome).toMatchObject({ ok: true });
    expect(asked.options).toHaveLength(2);
    expect(asked.options[0]?.detail).not.toContain('OTHER_API_KEY');
    expect(asked.options[1]?.detail).toContain('ACME_API_KEY and OTHER_API_KEY');
    expect(agreements()).toEqual([[], [`--agree=${A}`], [`--agree=${B}`]]);
  });

  it('is stopped when they cancel, and can be started again', async () => {
    asked.answer = NO;
    expect(await run()).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(starts()).toHaveLength(1);
    asked.answer = YES;
    expect(await run()).toMatchObject({ ok: true });
  });

  it('takes no agreement from the page', async () => {
    asked.answer = NO;
    await run(null, null, null, A);
    says({ agree: A, code_from: repo });
    await run(null, null, null, A);
    await run(null, null, { agree: A, folderAgreed: true }, true);
    expect(agreements()).toEqual([[], [], []]);
    expect(asked.options).toHaveLength(3);
  });

  it('is still one run while it asks, and Cancel in the window stops it', async () => {
    const release = held();
    const first = run();
    await vi.waitFor(() => expect(asked.options).toHaveLength(1), 4000);
    expect(await run()).toMatchObject({ reason: 'busy' });
    await invoke(CHANNELS.cancelRun);
    release();
    expect(await first).toMatchObject({ reason: 'cancelled' });
    expect(starts()).toHaveLength(1);
  });
});

describe("a click next to the question about a folder's code", () => {
  const A = 'a'.repeat(32);
  const B = 'b'.repeat(32);
  let other: string;
  const says = (what: object) => {
    env.FAKE_AGREE = path.join(dir, 'agree.json');
    fs.writeFileSync(env.FAKE_AGREE, JSON.stringify(what));
  };
  const toAgree = async (folder = repo, agent = 'research') =>
    (await invoke(CHANNELS.folderToAgree, folder, agent)) as Outcome<FolderToAgree | null>;
  const offered = async (folder?: string, agent?: string): Promise<string> => {
    const said = await toAgree(folder, agent);
    if (!said.ok || said.value === null) throw new Error('nothing was offered');
    return said.value.token;
  };
  const run = (clicked: unknown, folder = repo, agent = 'research') =>
    invoke(CHANNELS.run, folder, 'simpleqa_verified', agent, 5, null, null, null, clicked);
  /** What each run was given, without the calls that only look. */
  const agreements = () =>
    starts()
      .filter((a) => a[0] === 'run')
      .map((a) => a.filter((x) => x.startsWith('--agree')));

  beforeEach(() => {
    other = path.join(dir, 'other');
    fs.mkdirSync(other);
    says({ agree: A, code_from: repo });
    asked.answer = NO;
  });

  it('is the yes to just what the engine asked, and no dialog comes', async () => {
    const said = await toAgree();
    expect(said).toEqual({
      ok: true,
      value: {
        message: 'Running this agent runs code from kiku on this computer.',
        folder: repo,
        token: expect.any(String) as string,
      },
    });
    // The page never has what the engine takes.
    expect(JSON.stringify(said)).not.toContain(A);
    expect(asked.options).toEqual([]);
    expect(await run(said.ok ? said.value?.token : null)).toMatchObject({ ok: true });
    expect(asked.options).toEqual([]);
    expect(agreements()).toEqual([[`--agree=${A}`]]);
  });

  it.each([
    ['made up', () => Promise.resolve('x'.repeat(32))],
    ['none', () => Promise.resolve(null)],
    ['not text', () => Promise.resolve({ token: 'x' })],
    [
      'used before',
      async () => {
        const token = await offered();
        await run(token);
        return token;
      },
    ],
    [
      'older than the newest',
      async () => {
        const token = await offered();
        await offered();
        return token;
      },
    ],
    ['from another folder', () => offered(other)],
    ['for another agent', () => offered(repo, 'support')],
    [
      'from before the folder was left',
      async () => {
        const token = await offered();
        await invoke(CHANNELS.leaveRepo, repo);
        return token;
      },
    ],
  ])('leaves it to the dialog with a token that is %s', async (_, token) => {
    const clicked = await token();
    const before = agreements().length;
    expect(asked.options).toEqual([]);
    expect(await run(clicked)).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(asked.options).toHaveLength(1);
    expect(asked.options[0]?.message).toBe(
      'Running this agent runs code from kiku on this computer.',
    );
    expect(agreements().slice(before)).toEqual([[]]);
  });

  it('leaves it to the dialog when the folder has changed since', async () => {
    const token = await offered();
    says({ agree: B, code_from: repo });
    asked.answer = YES;
    expect(await run(token)).toMatchObject({ ok: true });
    expect(asked.options).toHaveLength(1);
    expect(agreements()).toEqual([[`--agree=${A}`], [`--agree=${B}`]]);
  });

  it.each([
    ['command', { command: ['node', 'bot.js'], folder: '.' }, 'Let evals start this command?'],
    [
      'address',
      { address: 'https://agent.example.com/v1', variables: [] },
      "Send evals' questions to agent.example.com?",
    ],
  ])('is never one to a %s', async (_, what, message) => {
    const token = await offered();
    says({ agree: B, ...what });
    expect(await toAgree()).toEqual({ ok: true, value: null });
    // With its folder's code too, for a command.
    if ('command' in what) says({ agree: B, ...what, code_from: repo });
    expect(await toAgree()).toEqual({ ok: true, value: null });
    // The agent was another when the page asked.
    expect(await run(token)).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(asked.options.map((o) => o.message)).toEqual([message]);
    expect(agreements()).toEqual([[`--agree=${A}`]]);
  });

  it('has nothing to say when nothing is left to agree to, or of a folder that was not chosen', async () => {
    delete env.FAKE_AGREE;
    expect(await toAgree()).toEqual({ ok: true, value: null });
    expect(await toAgree(path.join(dir, 'elsewhere'))).toMatchObject({ reason: 'invalid' });
    expect(await toAgree(repo, '')).toMatchObject({ reason: 'invalid' });
  });
});

describe('a question to an agent that the person has not agreed to', () => {
  const ask = () => invoke(CHANNELS.tryAgent, repo, 'bot', 'Hi?');
  const A = 'a'.repeat(32);
  const address = 'https://agent.example.com/v1/chat/completions';
  const agreements = () => starts().map((a) => a.filter((x) => x.startsWith('--agree=')));
  const says = (what: object) => {
    env.FAKE_AGREE = path.join(dir, 'agree.json');
    fs.writeFileSync(env.FAKE_AGREE, JSON.stringify(what));
  };

  it('is asked once they agree to where it goes, and evals after it', async () => {
    says({ agree: A, address, variables: ['ACME_API_KEY'] });
    expect(await ask()).toMatchObject({ ok: true, value: { failure: null } });
    expect(asked.options).toHaveLength(1);
    expect(asked.options[0]).toMatchObject({
      message: 'Send your question to agent.example.com?',
      defaultId: NO,
    });
    expect(asked.options[0]?.detail).toContain(
      `Your question goes to ${address}, and so do those of evals that you run on this agent.`,
    );
    expect(asked.options[0]?.detail).toContain('the key in ACME_API_KEY');
    expect(agreements()).toEqual([[], [`--agree=${A}`]]);
  });

  it('runs code from the folder only when they say so', async () => {
    says({ agree: A, code_from: repo });
    asked.answer = NO;
    expect(await ask()).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(agreements()).toEqual([[]]);
    asked.answer = YES;
    expect(await ask()).toMatchObject({ ok: true });
    expect(asked.options[1]?.message).toBe(
      'Running this agent runs code from kiku on this computer.',
    );
    expect(agreements()).toEqual([[], [], [`--agree=${A}`]]);
  });

  it('starts a command only when they say so', async () => {
    says({ agree: A, command: ['node', 'my bot.js'], folder: 'apps' });
    asked.answer = NO;
    expect(await ask()).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(agreements()).toEqual([[]]);
    expect(asked.options[0]?.message).toBe('Start this command?');
    expect(asked.options[0]?.detail).toContain('node "my bot.js"\n');
    expect(asked.options[0]?.detail).toContain('It starts for your question, and evals that');
    asked.answer = YES;
    says({ agree: A, command: ['node', 'a\nb'], folder: '.' });
    expect(await ask()).toMatchObject({ ok: false, reason: 'engine' });
    expect(asked.options).toHaveLength(1);
  });

  it.each([
    ['cancelled', () => invoke(CHANNELS.cancelTry)],
    ['left', () => invoke(CHANNELS.leaveRepo, repo)],
  ])('is not sent when it is %s while they are asked', async (_, stop) => {
    says({ agree: A, address, variables: [] });
    let release = () => {};
    asked.open = new Promise<void>((resolve) => {
      release = resolve;
    });
    const outcome = ask();
    await vi.waitFor(() => expect(asked.options).toHaveLength(1), 4000);
    await stop();
    release();
    expect(await outcome).toMatchObject({ ok: false, reason: 'cancelled' });
    expect(agreements()).toEqual([[]]);
  });
});
