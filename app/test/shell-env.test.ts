import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { addLoginEnv, parseLoginEnv, readLoginEnv } from '../src/main/shell-env';

let dir: string;
beforeEach(() => {
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-shell-'));
});
afterEach(() => {
  fs.rmSync(dir, { recursive: true, force: true });
});

/** A shell, given as `sh -i -l -c SCRIPT`: so the script is $4. */
function fakeShell(body: string, name = 'sh'): string {
  const file = path.join(dir, name);
  fs.writeFileSync(file, `#!/bin/sh\n${body}\n`, { mode: 0o755 });
  return file;
}

/** Runs the script under a clean environment that has only these variables. */
const withEnv = (vars: string) =>
  `exec /usr/bin/env -i ${vars} PATH=/usr/bin:/bin:/x/bin /bin/sh -c "$4"`;

const run = (shell: string | undefined, extra: object = {}) => {
  const lines: string[] = [];
  const result = readLoginEnv({
    shell,
    platform: 'darwin',
    fromTerminal: false,
    log: (l) => lines.push(l),
    ...extra,
  });
  return { result, lines };
};

const alive = (pid: number) => {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
};

describe.skipIf(process.platform === 'win32')('readLoginEnv', () => {
  it('takes the whole environment but the shell’s own session, past noise, with newlines and =', async () => {
    const shell = fakeShell(
      `echo "welcome noise"\n${withEnv('"OPENAI_API_KEY=sk=a\nb" TAVILY_API_KEY=t GG_LOGIN_PORT=99 TERM=xterm SHLVL=3 ELECTRON_RUN_AS_NODE=1 NODE_OPTIONS=--x DYLD_LIBRARY_PATH=/d TERM_PROGRAM=Apple_Terminal')}`,
    );
    const got = await run(shell).result;
    expect(got.OPENAI_API_KEY).toBe('sk=a\nb');
    expect(got.TAVILY_API_KEY).toBe('t');
    expect(got.GG_LOGIN_PORT).toBe('99');
    expect(got.PATH).toBe('/usr/bin:/bin:/x/bin');
    for (const dropped of [
      'TERM',
      'SHLVL',
      'ELECTRON_RUN_AS_NODE',
      'NODE_OPTIONS',
      'DYLD_LIBRARY_PATH',
      'TERM_PROGRAM',
    ])
      expect(got[dropped]).toBeUndefined();
  });

  it('gives nothing and logs a line, without the values, when the shell fails', async () => {
    const { result, lines } = run(fakeShell('echo OPENAI_API_KEY=sk-secret >&2; exit 3'));
    expect(await result).toEqual({});
    expect(lines).toHaveLength(1);
    expect(lines.join()).not.toContain('sk-secret');
  });

  it('treats a failing env as a failed read', async () => {
    const bin = path.join(dir, 'bin');
    fs.mkdirSync(bin);
    fs.writeFileSync(path.join(bin, 'env'), '#!/bin/sh\nexit 1\n', { mode: 0o755 });
    const shell = fakeShell(`PATH=${bin}:$PATH\nexport PATH\nexec /bin/sh -c "$4"`);
    const { result, lines } = run(shell);
    expect(await result).toEqual({});
    expect(lines.join()).toContain("Couldn't read");
  });

  it('gives up at the deadline from a shell that ignores SIGTERM, and stops what it started', async () => {
    const pidFile = path.join(dir, 'child.pid');
    const shell = fakeShell(
      `trap '' TERM\n(sleep 30 & echo $! > ${pidFile}; wait) &\nwhile :; do sleep 1; done`,
    );
    const started = Date.now();
    const { result, lines } = run(shell, { timeoutMs: 1000 });
    expect(await result).toEqual({});
    expect(Date.now() - started).toBeLessThan(1400);
    expect(lines).toHaveLength(1);
    await new Promise((r) => setTimeout(r, 300));
    const pid = Number(fs.readFileSync(pidFile, 'utf8'));
    expect(alive(pid)).toBe(false);
  });

  it('stops a background child left behind after a good read', async () => {
    const pidFile = path.join(dir, 'bg.pid');
    const shell = fakeShell(`sleep 30 &\necho $! > ${pidFile}\n${withEnv('A_KEY=1')}`);
    expect(Object.keys(await run(shell).result)).toContain('A_KEY');
    await new Promise((r) => setTimeout(r, 300));
    expect(alive(Number(fs.readFileSync(pidFile, 'utf8')))).toBe(false);
  });

  it('does nothing without SHELL, from a terminal, or on Windows, and skips csh and tcsh', async () => {
    expect(await run(undefined).result).toEqual({});
    expect(await run(fakeShell('exit 0'), { fromTerminal: true }).result).toEqual({});
    expect(await run(fakeShell('exit 0'), { platform: 'win32' }).result).toEqual({});
    for (const name of ['csh', 'tcsh']) {
      const { result, lines } = run(fakeShell(withEnv('A_KEY=1'), name));
      expect(await result).toEqual({});
      expect(lines).toHaveLength(1);
    }
  });

  it('gives nothing, without throwing, when the shell is missing or its path is absurd', async () => {
    expect(await run(path.join(dir, 'nope')).result).toEqual({});
    expect(await run(`/${'a'.repeat(100_000)}`).result).toEqual({});
  });
});

describe('parseLoginEnv', () => {
  it('ignores noise around the markers, and entries without a name', () => {
    const out = 'banner\nMARK\0junk\0=x\0ANTHROPIC_API_KEY=k=1\0PWD=/h\0MARK\ntrailing';
    expect(parseLoginEnv(out, 'MARK')).toEqual({ ANTHROPIC_API_KEY: 'k=1' });
  });

  it('needs both markers', () => {
    expect(parseLoginEnv('MARKOPENAI_API_KEY=x', 'MARK')).toEqual({});
  });
});

describe('addLoginEnv', () => {
  it('never overrides what is set, even to nothing, and joins PATH once with the app’s folders first', () => {
    const env = addLoginEnv(
      { OPENAI_API_KEY: 'mine', CLEARED: '', PATH: '/usr/bin' },
      { OPENAI_API_KEY: 'theirs', CLEARED: 'x', TAVILY_API_KEY: 'a', PATH: '/opt/x:/usr/bin' },
      'darwin',
    );
    expect(env).toEqual({
      OPENAI_API_KEY: 'mine',
      CLEARED: '',
      TAVILY_API_KEY: 'a',
      PATH: '/usr/bin:/opt/x',
    });
  });

  it('does not pair a key that was already set with an address from the shell, or the other way', () => {
    expect(
      addLoginEnv(
        { OPENAI_API_KEY: 'k' },
        { OPENAI_BASE_URL: 'https://other', GROQ_API_KEY: 'g' },
        'linux',
      ),
    ).toEqual({ OPENAI_API_KEY: 'k', GROQ_API_KEY: 'g' });
    expect(
      addLoginEnv({ OPENAI_BASE_URL: 'https://mine' }, { OPENAI_API_KEY: 'theirs' }, 'linux'),
    ).toEqual({ OPENAI_BASE_URL: 'https://mine' });
    expect(
      addLoginEnv({}, { OPENAI_API_KEY: 'k', OPENAI_BASE_URL: 'https://theirs' }, 'linux'),
    ).toEqual({ OPENAI_API_KEY: 'k', OPENAI_BASE_URL: 'https://theirs' });
  });

  it('does not touch the environment it was given', () => {
    const env = { PATH: '/a' };
    addLoginEnv(env, { PATH: '/b', X: '1' }, 'linux');
    expect(env).toEqual({ PATH: '/a' });
  });
});
