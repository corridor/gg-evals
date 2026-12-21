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

/** A shell that prints noise as an rc file would, then runs the command it was given with its own environment. */
function fakeShell(body: string): string {
  const file = path.join(dir, 'sh');
  fs.writeFileSync(file, `#!/bin/sh\n${body}\n`, { mode: 0o755 });
  return file;
}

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

describe.skipIf(process.platform === 'win32')('readLoginEnv', () => {
  it('takes only the wanted variables, past noise, with newlines and = in values', async () => {
    const shell = fakeShell(
      `echo "welcome noise"\nexec /usr/bin/env -i "OPENAI_API_KEY=sk=a\nb" SECRET_THING=no GG_LOGIN_PORT=99 PATH=/usr/bin:/bin:/x/bin /bin/sh -c "$2"`,
    );
    const { result } = run(shell);
    // The fake runs the real command under a clean environment that has only those variables.
    const got = await result;
    expect(got.OPENAI_API_KEY).toBe('sk=a\nb');
    expect(got.GG_LOGIN_PORT).toBe('99');
    expect(got.PATH).toBe('/usr/bin:/bin:/x/bin');
    expect(got.SECRET_THING).toBeUndefined();
  });

  it('gives nothing and logs a line, without the values, when the shell fails', async () => {
    const { result, lines } = run(fakeShell('echo OPENAI_API_KEY=sk-secret >&2; exit 3'));
    expect(await result).toEqual({});
    expect(lines).toHaveLength(1);
    expect(lines.join()).not.toContain('sk-secret');
  });

  it('gives up after the timeout', async () => {
    const { result, lines } = run(fakeShell('sleep 5'), { timeoutMs: 200 });
    expect(await result).toEqual({});
    expect(lines).toHaveLength(1);
  });

  it('does nothing without SHELL, from a terminal, or on Windows', async () => {
    expect(await run(undefined).result).toEqual({});
    expect(await run(fakeShell('exit 0'), { fromTerminal: true }).result).toEqual({});
    expect(await run(fakeShell('exit 0'), { platform: 'win32' }).result).toEqual({});
  });

  it('gives nothing when the shell is not there', async () => {
    expect(await run(path.join(dir, 'nope')).result).toEqual({});
  });
});

describe('parseLoginEnv', () => {
  it('ignores noise around the markers, entries without a name and other variables', () => {
    const out = `banner\nM\0junk\0=x\0ANTHROPIC_API_KEY=k=1\0HOME=/h\0M\ntrailing`.replace(
      /M/g,
      'MARK',
    );
    expect(parseLoginEnv(out, 'MARK')).toEqual({ ANTHROPIC_API_KEY: 'k=1' });
  });

  it('needs both markers', () => {
    expect(parseLoginEnv('MARKOPENAI_API_KEY=x', 'MARK')).toEqual({});
  });
});

describe('addLoginEnv', () => {
  it('never overrides what is set, and adds the missing PATH folders after the app’s own', () => {
    const env = addLoginEnv(
      { OPENAI_API_KEY: 'mine', PATH: '/usr/bin' },
      { OPENAI_API_KEY: 'theirs', ANTHROPIC_API_KEY: 'a', PATH: '/opt/x:/usr/bin' },
      'darwin',
    );
    expect(env).toEqual({
      OPENAI_API_KEY: 'mine',
      ANTHROPIC_API_KEY: 'a',
      PATH: '/usr/bin:/opt/x',
    });
  });
});
