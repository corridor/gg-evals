import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import type { AddressInfo } from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  childOf,
  GgLoginSupervisor,
  ggLoginEnv,
  ggLoginPort,
  ggLoginScript,
  OutputLines,
  probe,
  type SupervisorOptions,
} from '../src/main/gg-login';
import { type GgLoginService, MAX_OUTPUT_LINES, parseGgLogin } from '../src/shared/gg-login';

const fake = path.join(import.meta.dirname, 'fake-gg-login.mjs');

/** A port nothing listens on, for now. */
async function freePort(): Promise<number> {
  const server = http.createServer();
  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address() as AddressInfo;
  await new Promise((resolve) => server.close(resolve));
  return port;
}

const servers: http.Server[] = [];
async function serve(port: number, answer: (res: http.ServerResponse) => void) {
  const server = http.createServer((_req, res) => {
    answer(res);
  });
  servers.push(server);
  await new Promise<void>((resolve) => server.listen(port, '127.0.0.1', resolve));
  return server;
}
const asGgLogin = (res: http.ServerResponse) => {
  res.writeHead(200, { 'content-type': 'application/json' });
  res.end(JSON.stringify({ ok: true, name: 'gg-login', version: '0.2.0', allowed: true }));
};

let port: number;
let dir: string;
let launches: number[];
let mode: string;
let supervisor: GgLoginSupervisor | null;

beforeEach(async () => {
  port = await freePort();
  dir = fs.mkdtempSync(path.join(os.tmpdir(), 'gg-eval-gg-login-'));
  launches = [];
  mode = 'ok';
  supervisor = null;
});

afterEach(async () => {
  supervisor?.stop();
  await Promise.all(
    servers.splice(0).map((s) => new Promise((resolve) => s.close(() => resolve(null)))),
  );
  fs.rmSync(dir, { recursive: true, force: true });
});

/** Starts the fake gg-login on `port`, the way the app starts the bundled one, in the given mode. */
function launch(extra: NodeJS.ProcessEnv = {}) {
  return () => {
    launches.push(Date.now());
    const proc = spawn(process.execPath, [fake, '--port', String(port)], {
      env: {
        ...ggLoginEnv(process.env, process.platform, os.homedir()),
        FAKE_GG_LOGIN_MODE: mode,
        ...extra,
      },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    return childOf(proc, (listen) => proc.on('error', listen));
  };
}

function supervise(options: Partial<SupervisorOptions> = {}) {
  const seen: GgLoginService[] = [];
  supervisor = new GgLoginSupervisor({
    port,
    launch: launch(),
    onChange: (s) => seen.push(s),
    pollMs: 20,
    watchMs: 50,
    backoffMs: 40,
    ...options,
  });
  return { supervisor, seen };
}

async function until(check: () => boolean, ms = 5000) {
  const end = Date.now() + ms;
  while (!check()) {
    if (Date.now() > end) throw new Error('timed out');
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
}

describe('probe', () => {
  it('tells gg-login, another program and nobody apart', async () => {
    expect(await probe(port)).toBe('none');
    const other = await serve(port, (res) => res.end('<html>hello</html>'));
    expect(await probe(port)).toBe('other');
    await new Promise((resolve) => other.close(resolve));
    await serve(port, asGgLogin);
    expect(await probe(port)).toBe('gg-login');
  });

  it('asks as a program on this computer, which gg-login answers without approval', async () => {
    let headers: http.IncomingHttpHeaders = {};
    const server = http.createServer((req, res) => {
      headers = req.headers;
      asGgLogin(res);
    });
    servers.push(server);
    await new Promise<void>((resolve) => server.listen(port, '127.0.0.1', resolve));
    await probe(port);
    expect(headers['x-gg-login-client']).toBe('gg-eval');
    expect(headers.origin).toBeUndefined();
    expect(headers.host).toBe(`127.0.0.1:${String(port)}`);
  });

  it('counts a program that takes the connection and never answers as another program', async () => {
    await serve(port, () => undefined);
    expect(await probe(port, 100)).toBe('other');
  });
});

describe('the gg-login the app keeps running', () => {
  it('uses a gg-login already on the port, and leaves it running on quit', async () => {
    await serve(port, asGgLogin);
    const { supervisor, seen } = supervise();
    await supervisor.ensure();
    expect(supervisor.state().state).toBe('theirs');
    expect(seen.map((s) => s.state)).toEqual(['theirs']);
    supervisor.stop();
    expect(launches).toEqual([]);
    expect(await probe(port)).toBe('gg-login');
  });

  it('says so when another program has the port, and starts nothing', async () => {
    await serve(port, (res) => res.end('not gg-login'));
    const { supervisor } = supervise();
    await supervisor.ensure();
    expect(supervisor.state()).toEqual({
      state: 'failed',
      reason: `Another program is using port ${String(port)}, where gg-login listens.`,
      output: [],
    });
    expect(launches).toEqual([]);
  });

  it('starts its own when nothing is on the port, and stops it on quit', async () => {
    const { supervisor, seen } = supervise();
    await supervisor.ensure();
    await until(() => supervisor.state().state === 'ours');
    expect(seen.map((s) => s.state)).toEqual(['starting', 'ours']);
    expect(launches).toHaveLength(1);
    expect(supervisor.ours()).toBe(true);
    supervisor.stop();
    await until(() => !supervisor.ours());
    // Its port is free again once it has gone.
    const end = Date.now() + 3000;
    while ((await probe(port)) !== 'none' && Date.now() < end) await sleep(20);
    expect(await probe(port)).toBe('none');
  });

  it('starts it again with a longer wait each time it stops, and gives up after the limit', async () => {
    mode = 'crash';
    const { supervisor } = supervise({ restarts: 3, backoffMs: 100 });
    await supervisor.ensure();
    await until(() => supervisor.state().state === 'failed', 10_000);
    expect(launches).toHaveLength(4);
    const gaps = launches.slice(1).map((t, i) => t - (launches[i] ?? 0));
    expect(gaps[0]).toBeGreaterThanOrEqual(100);
    expect(gaps[1]).toBeGreaterThanOrEqual(200);
    expect(gaps[2]).toBeGreaterThanOrEqual(400);
    const state = supervisor.state();
    expect(state.reason).toBe('It stopped 4 times in a row.');
    expect(state.output).toContain('fake gg-login: something went wrong');
    // No more starts once it has given up.
    await sleep(500);
    expect(launches).toHaveLength(4);
  }, 15_000);

  it('starts again from nothing when asked to, after giving up', async () => {
    mode = 'crash';
    const { supervisor } = supervise({ restarts: 0 });
    await supervisor.ensure();
    await until(() => supervisor.state().state === 'failed');
    mode = 'ok';
    await supervisor.retry();
    await until(() => supervisor.state().state === 'ours');
    expect(supervisor.state()).toEqual({ state: 'ours', reason: null, output: [] });
  });

  it('starts one in place of a gg-login of theirs that has gone', async () => {
    const theirs = await serve(port, asGgLogin);
    const { supervisor } = supervise();
    await supervisor.ensure();
    expect(supervisor.state().state).toBe('theirs');
    await new Promise((resolve) => theirs.close(resolve));
    await until(() => supervisor.state().state === 'ours');
    expect(launches).toHaveLength(1);
  });

  it("ends one that doesn't answer in time", async () => {
    mode = 'silent';
    const { supervisor } = supervise({ startWaitMs: 300 });
    await supervisor.ensure();
    await until(() => supervisor.state().state === 'failed');
    expect(supervisor.state().reason).toBe("It didn't answer within 1 seconds.");
    expect(supervisor.ours()).toBe(false);
    expect(launches).toHaveLength(1);
  });

  it('fails at once, without restarts, when it cannot be started at all', async () => {
    const { supervisor } = supervise({
      launch: () => {
        throw new Error('gg-login.mjs is missing from the app.');
      },
    });
    await supervisor.ensure();
    expect(supervisor.state()).toMatchObject({
      state: 'failed',
      reason: "It couldn't be started: gg-login.mjs is missing from the app.",
    });
  });

  it('starts gg-login with only what it needs from the environment', async () => {
    const file = path.join(dir, 'env.json');
    const secrets = {
      ANTHROPIC_API_KEY: 'sk-ant-test',
      OPENAI_API_KEY: 'sk-test',
      GITHUB_TOKEN: 'ghp_test',
      AWS_SECRET_ACCESS_KEY: 'aws-test',
      GG_LOGIN_ORIGINS: 'https://evil.example',
      NODE_OPTIONS: '--require /tmp/x.js',
      ELECTRON_RUN_AS_NODE: '1',
    };
    const env = ggLoginEnv(
      { ...secrets, HOME: '/Users/me', PATH: '/usr/bin:/bin', LANG: 'en_US.UTF-8', LC_ALL: 'C' },
      'darwin',
      '/Users/me',
    );
    supervisor = new GgLoginSupervisor({
      port,
      launch: () => {
        const proc = spawn(process.execPath, [fake, '--port', String(port)], {
          env: { ...env, FAKE_GG_LOGIN_ENV: file },
          stdio: ['ignore', 'pipe', 'pipe'],
        });
        return childOf(proc);
      },
      pollMs: 20,
    });
    await supervisor.ensure();
    await until(() => supervisor?.state().state === 'ours');
    const got = JSON.parse(fs.readFileSync(file, 'utf8')) as Record<string, string>;
    for (const key of Object.keys(secrets)) expect(got[key]).toBeUndefined();
    expect(got.HOME).toBe('/Users/me');
    expect(got.LANG).toBe('en_US.UTF-8');
    expect(got.LC_ALL).toBe('C');
  });
});

describe("gg-login's environment", () => {
  it('finds the CLIs where they usually are, for an app opened from the Finder', () => {
    const env = ggLoginEnv({ PATH: '/usr/bin:/bin' }, 'darwin', '/Users/me');
    expect(env.PATH).toBe(
      '/usr/bin:/bin:/Users/me/.local/bin:/Users/me/.cargo/bin:/opt/homebrew/bin:/usr/local/bin',
    );
    expect(env.HOME).toBe('/Users/me');
  });

  it('keeps where the CLIs keep their sign-in, and a proxy to reach them through', () => {
    const env = ggLoginEnv(
      {
        PATH: '/bin',
        CLAUDE_CONFIG_DIR: '/c',
        CODEX_HOME: '/x',
        HTTPS_PROXY: 'http://proxy:8080',
        GG_LOGIN_HOME: '/g',
        TMPDIR: '/t',
      },
      'darwin',
      '/Users/me',
    );
    expect(env).toMatchObject({
      CLAUDE_CONFIG_DIR: '/c',
      CODEX_HOME: '/x',
      HTTPS_PROXY: 'http://proxy:8080',
      GG_LOGIN_HOME: '/g',
      TMPDIR: '/t',
    });
  });

  it("keeps Windows' own variables whatever their case, and its Path", () => {
    const env = ggLoginEnv(
      { Path: 'C:\\Windows', SystemRoot: 'C:\\Windows', APPDATA: 'C:\\a', OPENAI_API_KEY: 'k' },
      'win32',
      'C:\\Users\\me',
    );
    expect(env.Path).toBe('C:\\Windows;C:\\Users\\me\\.local\\bin;C:\\Users\\me\\.cargo\\bin');
    expect(env.SystemRoot).toBe('C:\\Windows');
    expect(env.APPDATA).toBe('C:\\a');
    expect(env.OPENAI_API_KEY).toBeUndefined();
    expect(env.HOME).toBeUndefined();
  });
});

describe('where gg-login comes from', () => {
  const setup = { appPath: '/repo/app', resourcesPath: '/App/Contents/Resources' };

  it('is the bundled copy, in the app or in the repository', () => {
    expect(ggLoginScript({ ...setup, packaged: true, env: {} })).toBe(
      '/App/Contents/Resources/gg-login/gg-login.mjs',
    );
    expect(ggLoginScript({ ...setup, packaged: false, env: {} })).toBe(
      '/repo/app/vendor/gg-login/gg-login.mjs',
    );
  });

  it('may be another script only in development', () => {
    const env = { GG_EVAL_GG_LOGIN: '/tmp/fake.mjs' };
    expect(ggLoginScript({ ...setup, packaged: false, env })).toBe('/tmp/fake.mjs');
    expect(ggLoginScript({ ...setup, packaged: true, env })).toBe(
      '/App/Contents/Resources/gg-login/gg-login.mjs',
    );
  });

  it('listens where the engine looks, GG_LOGIN_PORT or 5180', () => {
    expect(ggLoginPort({})).toBe(5180);
    expect(ggLoginPort({ GG_LOGIN_PORT: '5190' })).toBe(5190);
    expect(ggLoginPort({ GG_LOGIN_PORT: 'x' })).toBe(5180);
    expect(ggLoginPort({ GG_LOGIN_PORT: '70000' })).toBe(5180);
  });
});

describe('what gg-login wrote', () => {
  it('keeps the last lines, each cut to a length, from output that comes in pieces', () => {
    const out = new OutputLines();
    out.push('one\ntw');
    out.push('o\n\nthree');
    expect(out.all()).toEqual(['one', 'two', 'three']);
    for (let i = 0; i < 100; i++) out.push(`line ${String(i)}\n`);
    expect(out.all()).toHaveLength(MAX_OUTPUT_LINES);
    expect(out.all().at(-1)).toBe('line 99');
    out.push(`${'x'.repeat(2000)}\n`);
    expect(out.all().at(-1)).toHaveLength(500);
  });
});

describe('the state the window hears', () => {
  it('is checked', () => {
    const ok = { state: 'failed', reason: 'It stopped.', output: ['a'] };
    expect(parseGgLogin(ok)).toEqual(ok);
    expect(parseGgLogin({ state: 'ours', reason: null, output: [] })).not.toBeNull();
    expect(parseGgLogin({ ...ok, state: 'gone' })).toBeNull();
    expect(parseGgLogin({ ...ok, extra: 1 })).toBeNull();
    expect(parseGgLogin({ state: 'ours', reason: null })).toBeNull();
    expect(parseGgLogin({ ...ok, output: [1] })).toBeNull();
    expect(parseGgLogin({ ...ok, output: Array(41).fill('a') })).toBeNull();
    expect(parseGgLogin('ours')).toBeNull();
  });
});

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
