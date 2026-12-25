import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { engineArgs } from '../src/main/args';
import { CONTAINER_GRACE_MS, callEngine, interpret, UV_MISSING } from '../src/main/engine';
import type { EngineCommand } from '../src/main/engine-command';
import { parseCatalog, parseFind, parseResults, parseRun, parseStatus } from '../src/main/parse';
import { ProgressReader } from '../src/main/progress';
import type { RunProgress } from '../src/shared/api';

const fake = path.join(import.meta.dirname, 'fake-engine.mjs');
let dir: string;

beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-engine-'));
});

afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

function engine(env: Record<string, string> = {}): EngineCommand {
  return { file: process.execPath, args: [fake], env: { ...process.env, ...env }, viaUv: false };
}

/** A run as the app reads it: progress line by line, then the result. */
function reading(args: string[], heard: RunProgress[] = []) {
  const at = args.indexOf('--');
  const evalId = args[at + 1] ?? '';
  const agent = args.find((a) => a.startsWith('--agent='))?.slice('--agent='.length) ?? '';
  return new ProgressReader({ evalId, agent }, (p) => heard.push(p));
}

function alive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

async function until(check: () => boolean, ms = 5000): Promise<void> {
  const end = Date.now() + ms;
  while (!check()) {
    if (Date.now() > end) throw new Error('timed out');
    await new Promise((r) => setTimeout(r, 25));
  }
}

describe('callEngine', () => {
  it('reads the JSON document on stdout', async () => {
    const out = await callEngine(engine(), engineArgs.status(), { cwd: dir, parse: parseStatus })
      .done;
    expect(out).toEqual({
      ok: true,
      value: {
        version: '0.1.0',
        clis: {
          claude: {
            found: true,
            version: '2.1.354 (Claude Code)',
            signedIn: true,
            billing: 'plan',
          },
          codex: { found: true, version: 'codex-cli 0.179.0', signedIn: true, billing: 'plan' },
        },
        agentKeyProblem: expect.stringContaining("ANTHROPIC_API_KEY isn't set"),
        agentKeyFrom: null,
        keys: ['openai', 'anthropic', 'google'].map((provider) =>
          expect.objectContaining({ provider, set: false }),
        ),
        local: [],
      },
    });
  });

  it('gives the engine a line on stdin and then ends it, and none where there is no line', async () => {
    const read = "process.stdout.write(JSON.stringify(require('node:fs').readFileSync(0, 'utf8')))";
    const said = async (input?: string) => {
      const command = {
        file: process.execPath,
        args: ['-e', read],
        env: process.env,
        viaUv: false,
      };
      const parse = (doc: unknown) => doc as string;
      const outcome = await callEngine({ ...command, input }, [], { cwd: dir, parse }).done;
      return outcome.ok ? outcome.value : outcome;
    };
    expect(await said('{"OPENAI":{"key":true}}\n')).toBe('{"OPENAI":{"key":true}}\n');
    expect(await said()).toBe('');
  });

  it('is stopped as before while it has not read its line, however long that is', async () => {
    const input = `${'x'.repeat(2_000_000)}\n`;
    const pids = path.join(dir, 'pids');
    const hanging = { ...engine({ FAKE_ENGINE_MODE: 'hang', FAKE_ENGINE_PIDS: pids }), input };
    const call = callEngine(hanging, engineArgs.status(), { cwd: dir, parse: parseStatus });
    await until(() => fs.existsSync(pids) && fs.readFileSync(pids, 'utf8') !== '');
    call.cancel();
    expect(await call.done).toMatchObject({ ok: false, reason: 'cancelled' });
    const [pid = 0] = JSON.parse(fs.readFileSync(pids, 'utf8')) as number[];
    await until(() => !alive(pid));
  });

  it('hears from an engine that ends without reading its line', async () => {
    const input = `${'x'.repeat(2_000_000)}\n`;
    const failing = { ...engine({ FAKE_ENGINE_MODE: 'fail' }), input };
    const outcome = await callEngine(failing, engineArgs.status(), { cwd: dir }).done;
    expect(outcome).toMatchObject({
      ok: false,
      error: expect.stringContaining('line 3 has a tab'),
    });
  });

  it('passes the arguments as they are, with no shell', async () => {
    const argvFile = path.join(dir, 'argv.json');
    const repo = path.join(dir, 'a repo; echo $HOME');
    const args = engineArgs.run(repo, 'simpleqa_verified', 'research', 3);
    const out = await callEngine(engine({ FAKE_ENGINE_ARGV: argvFile }), args, {
      cwd: dir,
      parse: parseRun,
      reader: reading(args),
    }).done;
    expect(JSON.parse(fs.readFileSync(argvFile, 'utf8'))).toEqual(args);
    expect(out.ok && out.value.graded).toBe(3);
    expect(out.ok && out.value.log.startsWith(path.join(repo, '.gg-eval', 'logs'))).toBe(true);
  });

  it('reads past results, and the run it just made among them', async () => {
    const state = path.join(dir, 'state.json');
    const e = engine({ FAKE_ENGINE_STATE: state });
    const args = engineArgs.run('/repo', 'browse_comp', 'support', 2);
    await callEngine(e, args, { cwd: dir, parse: parseRun, reader: reading(args) }).done;
    const out = await callEngine(e, engineArgs.results('/repo'), { cwd: dir, parse: parseResults })
      .done;
    expect(out.ok && out.value[0]?.agent).toBe('support');
    expect(out.ok && out.value[0]?.likely?.length).toBe(2);
    expect(out.ok && out.value.length).toBeGreaterThan(1);
  });

  it('shows the plain-text message when the engine fails', async () => {
    const out = await callEngine(engine({ FAKE_ENGINE_MODE: 'fail' }), engineArgs.catalog(), {
      cwd: dir,
      parse: parseCatalog,
    }).done;
    expect(out).toEqual({
      ok: false,
      reason: 'engine',
      error: "Couldn't read gg-eval.yaml: line 3 has a tab.\nFix it and try again.",
    });
  });

  it('says when the answer is not JSON', async () => {
    const out = await callEngine(engine({ FAKE_ENGINE_MODE: 'garbage' }), engineArgs.catalog(), {
      cwd: dir,
      parse: parseCatalog,
    }).done;
    expect(out).toEqual({
      ok: false,
      reason: 'engine',
      error: expect.stringContaining("isn't JSON"),
    });
  });

  it('says when the answer is empty', async () => {
    const out = await callEngine(engine({ FAKE_ENGINE_MODE: 'empty' }), engineArgs.catalog(), {
      cwd: dir,
      parse: parseCatalog,
    }).done;
    expect(out).toEqual({ ok: false, reason: 'engine', error: 'The engine printed nothing.' });
  });

  it('says where the answer has the wrong shape', async () => {
    const out = await callEngine(
      engine({ FAKE_ENGINE_MODE: 'bad-shape' }),
      engineArgs.find('/repo'),
      {
        cwd: dir,
        parse: parseFind,
      },
    ).done;
    expect(out).toEqual({
      ok: false,
      reason: 'engine',
      error: expect.stringContaining('listed should be a list'),
    });
  });

  it('reads a run where tasks failed, which exits 0 with them in errors', async () => {
    const args = engineArgs.run('/repo', 'browse_comp', 'support', 5);
    const out = await callEngine(engine(), args, {
      cwd: dir,
      parse: parseRun,
      reader: reading(args),
    }).done;
    expect(out.ok && out.warning).toBeUndefined();
    expect(out.ok && out.value).toMatchObject({
      scores: [
        { name: 'correct', count: 3 },
        { name: 'incorrect', count: 1 },
      ],
      graded: 4,
      errors: [expect.stringContaining('support failed')],
      agentTokens: null,
      fullRunTokens: null,
    });
  });

  it('tells how a run goes as each task ends, dropping what is not progress', async () => {
    const args = engineArgs.run('/repo', 'simpleqa_verified', 'research', 4);
    const heard: RunProgress[] = [];
    const out = await callEngine(
      engine({ FAKE_ENGINE_NOISE: '1', FAKE_ENGINE_TASK_MS: '10' }),
      args,
      {
        cwd: dir,
        parse: parseRun,
        reader: reading(args, heard),
      },
    ).done;
    expect(heard[0]).toEqual({ event: 'start', tasks: 4 });
    expect(heard.slice(1).map((p) => p.event === 'task' && p.done)).toEqual([1, 2, 3, 4]);
    const last = heard.at(-1);
    expect(out.ok && last?.event === 'task' && last.correct).toBe(
      out.ok ? out.value.scores[0]?.count : -1,
    );
    expect(out.ok && out.value.graded).toBe(4);
  });

  it('reads a τ² run, which has a customer and no grader', async () => {
    const args = engineArgs.run('/repo', 'tau2_retail', 'support', 3, 'openai/gpt-4.1-2025-04-14');
    const out = await callEngine(engine(), args, {
      cwd: dir,
      parse: parseRun,
      reader: reading(args),
    }).done;
    expect(out.ok && out.value).toMatchObject({
      grader: null,
      graderTokens: null,
      userModel: 'openai/gpt-4.1-2025-04-14',
      publishedUserModel: 'openai/gpt-4.1-2025-04-14',
      userTokens: expect.any(Number),
    });
  });

  it("shows the engine's reason when a τ² run has no customer model", async () => {
    const args = engineArgs.run('/repo', 'tau2_retail', 'support', 3);
    const heard: RunProgress[] = [];
    const out = await callEngine(engine(), args, {
      cwd: dir,
      parse: parseRun,
      reader: reading(args, heard),
    }).done;
    expect(out).toEqual({
      ok: false,
      reason: 'engine',
      error: expect.stringContaining('needs a model to play the customer'),
    });
    expect(heard).toEqual([]);
  });

  it('only needs the exit code for add', async () => {
    const state = path.join(dir, 'state.json');
    const out = await callEngine(
      engine({ FAKE_ENGINE_STATE: state }),
      engineArgs.add('/repo', ['research']),
      {
        cwd: dir,
      },
    ).done;
    expect(out).toEqual({ ok: true, value: null });
    expect((JSON.parse(fs.readFileSync(state, 'utf8')) as { saved: string[] }).saved).toEqual([
      'research',
    ]);
  });

  it('reports a missing uv with the install link', async () => {
    const missing: EngineCommand = {
      file: path.join(dir, 'no-uv-here'),
      args: [],
      env: {},
      viaUv: true,
    };
    const out = await callEngine(missing, engineArgs.status(), { cwd: dir, parse: parseStatus })
      .done;
    expect(out).toEqual({ ok: false, reason: 'uv-missing', error: UV_MISSING });
    expect(UV_MISSING).toContain('https://docs.astral.sh/uv/');
  });

  it('reports another engine that is missing by its path', async () => {
    const missing: EngineCommand = {
      file: path.join(dir, 'nope'),
      args: [],
      env: {},
      viaUv: false,
    };
    const out = await callEngine(missing, engineArgs.status(), { cwd: dir, parse: parseStatus })
      .done;
    expect(out).toEqual({ ok: false, reason: 'engine', error: expect.stringContaining('nope') });
  });

  it.skipIf(process.platform === 'win32')(
    'cancel stops the engine and what it started',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({ FAKE_ENGINE_MODE: 'hang', FAKE_ENGINE_PIDS: pids }),
        engineArgs.catalog(),
        {
          cwd: dir,
          parse: parseCatalog,
        },
      );
      await until(() => fs.existsSync(pids) && fs.readFileSync(pids, 'utf8').length > 0);
      const [engineFile, child] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      c.cancel();
      c.cancel();
      expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: 'Stopped.' });
      await until(() => !alive(engineFile) && !alive(child));
    },
  );

  it.skipIf(process.platform === 'win32')(
    'kills an engine that ignores the request to stop',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({ FAKE_ENGINE_MODE: 'hang', FAKE_ENGINE_PIDS: pids, FAKE_ENGINE_IGNORE_TERM: '1' }),
        engineArgs.catalog(),
        { cwd: dir, parse: parseCatalog, graceMs: 200 },
      );
      await until(() => fs.existsSync(pids) && fs.readFileSync(pids, 'utf8').length > 0);
      const [enginePid] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      const started = Date.now();
      c.cancel();
      expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: 'Stopped.' });
      expect(Date.now() - started).toBeGreaterThanOrEqual(150);
      await until(() => !alive(enginePid));
    },
  );

  it.skipIf(process.platform === 'win32')(
    'kills what the engine started once the engine exits, even if it ignores SIGTERM',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({
          FAKE_ENGINE_MODE: 'hang',
          FAKE_ENGINE_PIDS: pids,
          FAKE_ENGINE_CHILD_IGNORES_TERM: '1',
        }),
        engineArgs.catalog(),
        { cwd: dir, parse: parseCatalog, graceMs: 60_000 },
      );
      await until(() => fs.existsSync(pids) && fs.readFileSync(pids, 'utf8').length > 0);
      const [enginePid, child] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      c.cancel();
      expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: 'Stopped.' });
      // Long before the 60 s grace period would have killed it.
      await until(() => !alive(enginePid) && !alive(child), 3000);
    },
  );

  it.skipIf(process.platform === 'win32')(
    'kill stops the engine and what it started at once',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({
          FAKE_ENGINE_MODE: 'hang',
          FAKE_ENGINE_PIDS: pids,
          FAKE_ENGINE_IGNORE_TERM: '1',
          FAKE_ENGINE_CHILD_IGNORES_TERM: '1',
        }),
        engineArgs.catalog(),
        { cwd: dir, parse: parseCatalog, graceMs: 60_000 },
      );
      await until(() => fs.existsSync(pids) && fs.readFileSync(pids, 'utf8').length > 0);
      const [enginePid, child] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      c.kill();
      expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: 'Stopped.' });
      await until(() => !alive(enginePid) && !alive(child), 3000);
    },
  );

  it.skipIf(process.platform === 'win32')(
    'answers, and stops what the engine started, when that holds the output after the engine exits',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({ FAKE_ENGINE_MODE: 'orphan', FAKE_ENGINE_PIDS: pids }),
        engineArgs.status(),
        {
          cwd: dir,
          parse: parseStatus,
          drainMs: 200,
        },
      );
      const out = await c.done;
      expect(out.ok && out.value.version).toBe('0.1.0');
      const [, child] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      await until(() => !alive(child), 3000);
    },
  );

  it.skipIf(process.platform === 'win32')(
    'cancel still works after the engine exited',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({ FAKE_ENGINE_MODE: 'orphan', FAKE_ENGINE_PIDS: pids }),
        engineArgs.status(),
        {
          cwd: dir,
          parse: parseStatus,
          drainMs: 60_000,
        },
      );
      await until(() => fs.existsSync(pids) && fs.readFileSync(pids, 'utf8').length > 0);
      const [enginePid, child] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      await until(() => !alive(enginePid));
      c.cancel();
      expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: 'Stopped.' });
      await until(() => !alive(child), 3000);
    },
  );

  it.skipIf(process.platform === 'win32')(
    'stops an engine that takes too long, with a plain error',
    async () => {
      const pids = path.join(dir, 'pids.json');
      const c = callEngine(
        engine({ FAKE_ENGINE_MODE: 'hang', FAKE_ENGINE_PIDS: pids }),
        engineArgs.catalog(),
        {
          cwd: dir,
          parse: parseCatalog,
          timeoutMs: 1000,
        },
      );
      expect(await c.done).toEqual({
        ok: false,
        reason: 'engine',
        error: "The engine didn't answer within 1 second, so gg-eval stopped it.",
      });
      const [enginePid, child] = JSON.parse(fs.readFileSync(pids, 'utf8')) as [number, number];
      await until(() => !alive(enginePid) && !alive(child), 3000);
    },
  );

  // On Windows too, where the two below are the only way that a run is stopped short of killing it.
  const container = (env: Record<string, string>, graceMs: number) => {
    const args = engineArgs.run(
      '/repo',
      'terminal_bench_4_1_cpu',
      'claude-code',
      3,
      null,
      null,
      { agentOn: 'api-key', runOn: 'api-key', agentChecked: false },
      true,
    );
    const heard: RunProgress[] = [];
    const c = callEngine(
      engine({ FAKE_ENGINE_TASK_MS: '60000', FAKE_ANTHROPIC_KEY: '1', ...env }),
      args,
      {
        cwd: dir,
        parse: parseRun,
        reader: reading(args, heard),
        stopOnStdin: true,
        graceMs,
      },
    );
    return { c, heard };
  };

  it('asks a run in containers to stop by its stdin, and waits while it removes them', async () => {
    const cleaned = path.join(dir, 'cleaned');
    const { c, heard } = container(
      { FAKE_ENGINE_CLEANED: cleaned, FAKE_ENGINE_TEARDOWN_MS: '1000' },
      60_000,
    );
    await until(() => heard.length > 0);
    const started = Date.now();
    c.cancel();
    c.cancel();
    expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: 'Stopped.' });
    expect(Date.now() - started).toBeGreaterThanOrEqual(900);
    // It ended by itself, with nothing killed before that.
    expect(fs.readFileSync(cleaned, 'utf8')).toBe('asked');
  }, 20_000);

  it('gives what the engine says last of a run that was stopped, and where its folder is', async () => {
    const said = 'Stopped before the end. Its containers may still be there.';
    const { c, heard } = container(
      { FAKE_ENGINE_STOPPED: said, FAKE_ENGINE_TEARDOWN_MS: '300', FAKE_ENGINE_STOPPED_LATE: '1' },
      60_000,
    );
    await until(() => heard.length > 0);
    c.cancel();
    const log = path.join('/repo', '.gg-eval', 'harbor', 'stopped');
    expect(await c.done).toEqual({ ok: false, reason: 'cancelled', error: said, log });
  }, 20_000);

  it('gives the result of a run that had finished when it was asked to stop', async () => {
    const { c, heard } = container(
      { FAKE_ENGINE_FINISHES: '1', FAKE_ENGINE_TASK_MS: '300' },
      60_000,
    );
    await until(() => heard.length > 0);
    c.cancel();
    const out = await c.done;
    expect(out.ok && out.value).toMatchObject({ graded: 3 });
    expect(out).not.toHaveProperty('warning');
  }, 20_000);

  it('kills a run in containers that takes longer than it is given', async () => {
    const cleaned = path.join(dir, 'cleaned');
    const { c, heard } = container(
      { FAKE_ENGINE_CLEANED: cleaned, FAKE_ENGINE_TEARDOWN_MS: '60000' },
      300,
    );
    await until(() => heard.length > 0);
    c.cancel();
    expect(await c.done).toMatchObject({
      reason: 'cancelled',
      error: expect.stringContaining('containers, which may still be there') as string,
    });
    expect(fs.existsSync(cleaned)).toBe(false);
  }, 20_000);

  it('returns the result of a run in containers that was never asked to stop', async () => {
    const { c } = container({ FAKE_ENGINE_TASK_MS: '0' }, 60_000);
    const out = await c.done;
    expect(out.ok && out.value).toMatchObject({ grader: null, graderTokens: null, graded: 3 });
  });

  it('gives a run in containers longer than the engine takes at most', () => {
    const file = path.join(import.meta.dirname, '../../engine/src/gg_eval/containers.py');
    const source = fs.readFileSync(file, 'utf8');
    const seconds = (name: string) =>
      Number(new RegExp(`^${name} = (\\d+)$`, 'm').exec(source)?.[1]);
    // Waiting for Harbor, and then for Docker to remove what it left.
    const most = seconds('STOP_WAIT_S') + seconds('CLEAN_UP_S');
    expect(CONTAINER_GRACE_MS).toBeGreaterThan(most * 1000);
  });

  it('does nothing when cancelled after it finished', async () => {
    const c = callEngine(engine(), engineArgs.status(), { cwd: dir, parse: parseStatus });
    const out = await c.done;
    c.cancel();
    expect(out.ok).toBe(true);
  });
});

describe('interpret', () => {
  const parse = (doc: unknown) => doc;

  it('uses a generic message when stderr is empty', () => {
    expect(interpret(3, null, '', '', parse)).toEqual({
      ok: false,
      reason: 'engine',
      error: 'The engine stopped with exit code 3.',
    });
    expect(interpret(null, 'SIGKILL', '', '  ', undefined)).toEqual({
      ok: false,
      reason: 'engine',
      error: 'The engine was stopped (SIGKILL).',
    });
  });

  it('says that the engine was killed, and not what it said before that', () => {
    const said = 'Downloading the tasks...\n';
    for (const signal of ['SIGKILL', 'SIGTERM'] as const)
      expect(interpret(null, signal, '', said, parse)).toEqual({
        ok: false,
        reason: 'engine',
        error: `The engine was stopped (${signal}).`,
      });
    // A crash can say why.
    expect(interpret(null, 'SIGABRT', '', 'Out of memory', parse)).toMatchObject({
      error: 'Out of memory',
    });
  });

  it('ignores stderr when the engine succeeds', () => {
    expect(interpret(0, null, '{"a":1}', 'Installed 52 packages', parse)).toEqual({
      ok: true,
      value: { a: 1 },
    });
  });
});

describe('the fake engine, refusing as the engine does', () => {
  const run = (
    grader: string | null,
    agent: string,
    clis: string,
    agentOn: string | null = null,
  ) => {
    const args = engineArgs.run('/repo', 'simpleqa_verified', agent, 5, null, grader, { agentOn });
    return callEngine(
      engine({ FAKE_CLIS: clis, FAKE_ENGINE_STATE: path.join(dir, 'state.json') }),
      args,
      { cwd: dir, parse: parseRun, reader: reading(args) },
    ).done;
  };

  it('refuses a grader of a CLI that is not installed, or not signed in', async () => {
    const out = await run('claude-code/claude-sonnet-5-5', 'research', 'codex');
    expect(out.ok).toBe(false);
    expect(out.ok ? '' : out.error).toMatch(/gg-eval can't find Claude Code/);
    const fine = await run('codex/gpt-6.1-terra', 'research', 'codex');
    expect(fine.ok ? '' : fine.error).toBe('');
    const signedOut = await run(null, 'research', 'claude-out');
    expect(signedOut.ok ? '' : signedOut.error).toMatch(/Claude Code isn't signed in/);
  });

  it('refuses an API key for an agent that is not Claude Code, or that is not set', async () => {
    const own = await run(null, 'research', 'both', 'api-key');
    expect(own.ok ? '' : own.error).toMatch(/chooses its model in its own code/);
    const unset = await run(null, 'claude-code', 'both', 'api-key');
    expect(unset.ok ? '' : unset.error).toMatch(/ANTHROPIC_API_KEY isn't set/);
    const signIn = await run(null, 'claude-code', 'both');
    expect(signIn.ok && [signIn.value.agentOn, signIn.value.paidBy.agent]).toEqual([
      'sign-in',
      'plan',
    ]);
  });

  it('runs an eval that could look adversarial only as the person chose', async () => {
    const run = (how: object) => {
      const args = engineArgs.run(
        '/repo',
        'pretend_injections',
        'research',
        5,
        null,
        'openai/x',
        how,
      );
      const env = { FAKE_ADVERSARIAL: '1', FAKE_OPENAI_KEY: '1' };
      return callEngine(engine({ ...env, FAKE_ENGINE_STATE: path.join(dir, 'state.json') }), args, {
        cwd: dir,
        parse: parseRun,
        reader: reading(args),
      }).done;
    };
    const none = await run({});
    expect(none.ok ? '' : none.error).toMatch(/--run-on api-key or --run-on local/);
    const unsaid = await run({ runOn: 'api-key' });
    expect(unsaid.ok ? '' : unsaid.error).toMatch(/--agent-checked/);
    const ran = await run({ runOn: 'api-key', agentChecked: true });
    expect(ran.ok && ran.value.runOn).toBe('api-key');
  });

  it('refuses a Claude Code agent without Claude Code', async () => {
    const out = await run('openai/gpt-4.1-2025-04-14', 'claude-code', 'codex');
    expect(out.ok ? '' : out.error).toMatch(/gg-eval can't find Claude Code/);
  });
});
