import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { toAdd } from '../src/main/agent-to-add';
import { engineArgs } from '../src/main/args';
import { callEngine } from '../src/main/engine';
import { splitCommand } from '../src/main/engine-command';
import { parseRun, parseSuggest } from '../src/main/parse';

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

  beforeAll(() => {
    repo = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-real-'));
    fs.writeFileSync(
      path.join(repo, 'gg-eval.yaml'),
      'agents:\n  - {name: research, type: claude-code, model: claude-sonnet-5-5}\n',
    );
  });

  afterAll(() => {
    fs.rmSync(repo, { recursive: true, force: true });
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
});
