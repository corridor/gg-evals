import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { toAdd } from '../src/main/agent-to-add';
import { engineArgs } from '../src/main/args';
import { callEngine } from '../src/main/engine';
import { splitCommand } from '../src/main/engine-command';
import { parseFind, parseRun, parseSuggest, parseTry } from '../src/main/parse';
import { ProgressReader, parseAgreement } from '../src/main/progress';

// Loading it would download Electron where it isn't installed, as in CI.
vi.mock('electron', () => {
  throw new Error('this test runs without Electron');
});

// Runs only with a real engine, such as GG_EVAL_ENGINE="uv run --project /full/path/to/engine gg-eval".
// Each call fails on the name before it would reach a model.
const command = process.env.GG_EVAL_ENGINE;

describe.runIf(command)('the real engine', () => {
  let repo: string;
  const [file = '', ...args] = splitCommand(command ?? '');
  // What it keeps of the person's own, such as what they agreed to, isn't for a test to write to.
  const cache = path.join(os.tmpdir(), `gg-eval-real-cache-${String(process.pid)}`);
  const env = { ...process.env, UV_OFFLINE: '1', XDG_CACHE_HOME: cache };
  const engine = { file, args, env, viaUv: false };

  beforeEach(() => {
    repo = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-real-'));
    fs.writeFileSync(
      path.join(repo, 'gg-eval.yaml'),
      'agents:\n  - {name: research, type: claude-code, model: claude-sonnet-5-5}\n' +
        '  - {name: -echo, type: python, entry: "echo:answer"}\n',
    );
    // No model: it gives the question back.
    fs.writeFileSync(path.join(repo, 'echo.py'), 'def answer(q):\n    return q\n');
    fs.writeFileSync(path.join(repo, 'CLAUDE.md'), 'Be brief.\n');
  });

  afterEach(() => {
    fs.rmSync(repo, { recursive: true, force: true });
  });

  afterAll(() => {
    fs.rmSync(cache, { recursive: true, force: true });
  });

  const error = async (argv: string[], parse?: (doc: unknown) => unknown) => {
    const out = await callEngine(engine, argv, { cwd: os.homedir(), parse, timeoutMs: 120_000 })
      .done;
    return out.ok ? '' : out.error;
  };

  it('reads names that look like options as names', async () => {
    const id = 'a'.repeat(64);
    expect(await error(engineArgs.run(repo, '--full', 'research', 1), parseRun)).toMatch(
      /No eval called --full\./,
    );
    expect(await error(engineArgs.run(repo, 'simpleqa_verified', '-x', 1), parseRun)).toMatch(
      /No agent called -x /,
    );
    expect(await error(engineArgs.suggest(repo, '--again', false), parseSuggest)).toMatch(
      /No agent called --again /,
    );
    expect(await error(engineArgs.add(repo, [{ name: '--repo=/etc', id }]))).toMatch(
      /agent called --repo=\/etc\./,
    );
    expect(await error(engineArgs.remove(repo, ['--repo=/etc']))).toMatch(
      /No agent called --repo=\/etc in/,
    );
    expect(await error(engineArgs.add(repo, [{ name: ' padded ', id }]))).toMatch(
      /agent called {2}padded \./,
    );
  }, 300_000);

  it('saves what the person agreed to, word for word', async () => {
    const shared = { name: '-b', answer: '' };
    const command = 'node "my bot.js" --repo=/etc -x {question}';
    fs.writeFileSync(path.join(repo, 'my bot.js'), '');
    const bot = toAdd(repo, { ...shared, type: 'command', command, folder: '' });
    expect(await error(bot.argv)).toBe('');
    const chat = {
      address: 'https://a.example.com/v1',
      model: '--m',
      body: null,
      variable: 'A_KEY',
    };
    expect(await error(toAdd(repo, { ...shared, ...chat, type: 'http', name: 'c' }).argv)).toBe('');
    const saved = fs.readFileSync(path.join(repo, 'gg-eval.yaml'), 'utf8').replace(/\s+/g, ' ');
    expect(saved).toContain("command: - node - my bot.js - --repo=/etc - -x - '{question}'");
    expect(saved).toContain('url: https://a.example.com/v1 model: --m');
    expect(saved).toContain('Authorization: Bearer {A_KEY}');
  }, 300_000);

  it('says what a command would do before it starts it, and starts it once that is agreed to', async () => {
    const file = path.join(repo, 'by-hand');
    fs.mkdirSync(file);
    fs.writeFileSync(
      path.join(file, 'say.js'),
      "require('fs').writeFileSync('started', ''); process.stdin.pipe(process.stdout);\n",
    );
    const command = JSON.stringify([process.execPath, 'say.js']);
    fs.writeFileSync(
      path.join(file, 'gg-eval.yaml'),
      `agents:\n  - {name: say, type: command, command: ${command}}\n`,
    );
    const ask = async (agree: string | null) => {
      const reader = new ProgressReader(
        () => null,
        () => {},
      );
      const options = { cwd: os.homedir(), parse: parseTry, reader, timeoutMs: 120_000 };
      const argv = engineArgs.tryAgent(file, 'say', 'Hi?', agree);
      return { out: await callEngine(engine, argv, options).done, toAgree: reader.toAgree };
    };
    const { out, toAgree } = await ask(null);
    expect(out.ok).toBe(false);
    expect(toAgree).toMatchObject({
      command: [process.execPath, 'say.js'],
      folder: '.',
      codeFrom: fs.realpathSync.native(file),
    });
    expect(fs.existsSync(path.join(file, 'started'))).toBe(false);
    const agreed = await ask(toAgree?.agree ?? null);
    expect(agreed.out).toMatchObject({ ok: true, value: { answer: 'Hi?', failure: null } });
  }, 300_000);

  it('answers what the app reads of a find and a try', async () => {
    const ask = async <T>(argv: string[], parse: (doc: unknown) => T) => {
      const options = { cwd: os.homedir(), parse, timeoutMs: 120_000 };
      const out = await callEngine(engine, argv, options).done;
      if (!out.ok) throw new Error(out.error);
      return out.value;
    };
    const reader = new ProgressReader(
      () => null,
      () => {},
    );
    const first = { cwd: os.homedir(), parse: parseTry, reader, timeoutMs: 120_000 };
    const stopped = await callEngine(engine, engineArgs.tryAgent(repo, '-echo', 'Hi?'), first).done;
    expect(stopped.ok).toBe(false);
    const { toAgree } = reader;
    expect(await ask(engineArgs.agreement(repo, '-echo'), parseAgreement)).toEqual(toAgree);
    expect(toAgree).toEqual({
      agree: toAgree?.agree,
      codeFrom: fs.realpathSync.native(repo),
    });
    const agree = toAgree?.agree ?? null;
    const tried = await ask(engineArgs.tryAgent(repo, '-echo', '--json Why?', agree), parseTry);
    expect(tried).toMatchObject({ answer: '--json Why?', failure: null });
    expect(await ask(engineArgs.agreement(repo, '-echo'), parseAgreement)).toBeNull();
    fs.appendFileSync(
      path.join(repo, 'gg-eval.yaml'),
      '  - {name: -b, type: command, command: [node, bot.js]}\n' +
        '  - {name: c, type: http, url: "http://127.0.0.1:1/v1"}\n',
    );
    const { listed, found } = await ask(engineArgs.find(repo), parseFind);
    expect(listed.map((a) => a.name)).toEqual(['research', '-echo', '-b', 'c']);
    for (const a of found)
      expect(a).toMatchObject({
        sure: false,
        why: expect.stringContaining('working on the code') as string,
      });
  });
});
