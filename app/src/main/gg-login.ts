import http from 'node:http';
import path from 'node:path';
import {
  GG_LOGIN_STARTING,
  type GgLoginService,
  MAX_OUTPUT_LINE,
  MAX_OUTPUT_LINES,
} from '../shared/gg-login';
import { widenPath } from './engine-command';

export const DEFAULT_PORT = 5180;

/** The port the engine looks for gg-login on, so the app starts it there too. */
export function ggLoginPort(env: NodeJS.ProcessEnv): number {
  const port = Number(env.GG_LOGIN_PORT ?? DEFAULT_PORT);
  return Number.isInteger(port) && port >= 1 && port <= 65535 ? port : DEFAULT_PORT;
}

export interface ScriptSetup {
  packaged: boolean;
  env: NodeJS.ProcessEnv;
  appPath: string;
  resourcesPath: string;
}

/** The bundled gg-login. Only in development may GG_EVAL_GG_LOGIN name another script, such as a fake. */
export function ggLoginScript(setup: ScriptSetup): string {
  const override = setup.packaged ? undefined : setup.env.GG_EVAL_GG_LOGIN?.trim();
  if (override) return path.resolve(override);
  return setup.packaged
    ? path.join(setup.resourcesPath, 'gg-login', 'gg-login.mjs')
    : path.join(setup.appPath, 'vendor', 'gg-login', 'gg-login.mjs');
}

// What gg-login and the CLIs it runs need: where home and the temp folder are, the locale, where the CLIs keep
// their sign-in, and how to reach the network from behind a proxy. Nothing else from the app's environment goes
// to it: no API keys, no NODE_OPTIONS, and no GG_LOGIN_ORIGINS, which would let websites use it.
const KEEP = new Set(
  [
    'HOME',
    'USER',
    'LOGNAME',
    'SHELL',
    'LANG',
    'TZ',
    'TMPDIR',
    'GG_LOGIN_HOME',
    'CLAUDE_CONFIG_DIR',
    'CODEX_HOME',
    'XDG_CONFIG_HOME',
    'XDG_DATA_HOME',
    'XDG_STATE_HOME',
    'XDG_CACHE_HOME',
    'XDG_RUNTIME_DIR',
    'HTTP_PROXY',
    'HTTPS_PROXY',
    'ALL_PROXY',
    'NO_PROXY',
    'NODE_EXTRA_CA_CERTS',
    'SSL_CERT_FILE',
    'SSL_CERT_DIR',
    // Windows
    'USERPROFILE',
    'USERNAME',
    'HOMEDRIVE',
    'HOMEPATH',
    'APPDATA',
    'LOCALAPPDATA',
    'PROGRAMDATA',
    'PROGRAMFILES',
    'PROGRAMFILES(X86)',
    'PROGRAMW6432',
    'SYSTEMROOT',
    'SYSTEMDRIVE',
    'WINDIR',
    'COMSPEC',
    'PATHEXT',
    'TEMP',
    'TMP',
  ].map((k) => k.toUpperCase()),
);

/** The environment gg-login starts with: what it needs, and a PATH that finds Claude Code and Codex. */
export function ggLoginEnv(
  env: NodeJS.ProcessEnv,
  platform: NodeJS.Platform,
  home: string,
): NodeJS.ProcessEnv {
  const kept: NodeJS.ProcessEnv = {};
  for (const [key, value] of Object.entries(env)) {
    if (value === undefined) continue;
    const upper = key.toUpperCase();
    if (KEEP.has(upper) || upper === 'PATH' || upper.startsWith('LC_')) kept[key] = value;
  }
  if (platform !== 'win32' && kept.HOME === undefined) kept.HOME = home;
  return widenPath(kept, platform, home);
}

export type Probe = 'gg-login' | 'other' | 'none';

/**
 * Who answers gg-login's /health on the port: gg-login, another program, or nobody. It asks as a program on this
 * computer, which gg-login answers in full without asking the person to approve it.
 */
export function probe(port: number, timeoutMs = 2000): Promise<Probe> {
  return new Promise((resolve) => {
    const req = http.get(
      {
        host: '127.0.0.1',
        port,
        path: '/health',
        // A new connection each time: a kept one could still lead to whatever had the port before.
        agent: false,
        headers: { 'x-gg-login-client': 'gg-eval' },
        timeout: timeoutMs,
      },
      (res) => {
        let body = '';
        res.setEncoding('utf8');
        res.on('data', (chunk: string) => {
          body += chunk;
          if (body.length > 65536) req.destroy();
        });
        res.on('end', () => {
          try {
            const doc: unknown = JSON.parse(body);
            const named = typeof doc === 'object' && doc !== null && 'name' in doc;
            resolve(named && doc.name === 'gg-login' ? 'gg-login' : 'other');
          } catch {
            resolve('other');
          }
        });
        res.on('error', () => {
          resolve('other');
        });
      },
    );
    req.on('timeout', () => {
      req.destroy();
    });
    req.on('error', (err: NodeJS.ErrnoException) => {
      resolve(err.code === 'ECONNREFUSED' ? 'none' : 'other');
    });
  });
}

/** The last lines a program wrote, each cut to a length. */
export class OutputLines {
  private lines: string[] = [];
  private partial = '';

  push(text: string): void {
    const parts = (this.partial + text).split(/\r?\n/);
    this.partial = (parts.pop() ?? '').slice(0, MAX_OUTPUT_LINE);
    for (const line of parts) if (line.trim()) this.lines.push(line.slice(0, MAX_OUTPUT_LINE));
    if (this.lines.length > MAX_OUTPUT_LINES) this.lines = this.lines.slice(-MAX_OUTPUT_LINES);
  }

  all(): string[] {
    const all = this.partial.trim() ? [...this.lines, this.partial] : this.lines;
    return all.slice(-MAX_OUTPUT_LINES);
  }
}

/** A started gg-login, as the supervisor sees it. */
export interface Child {
  onOutput(listener: (text: string) => void): void;
  /** Called once, when it has ended. */
  onExit(listener: () => void): void;
  kill(): void;
}

/** What child_process and Electron's utilityProcess both give back. */
interface Process {
  stdout: NodeJS.ReadableStream | null;
  stderr: NodeJS.ReadableStream | null;
  once(event: 'exit', listener: () => void): unknown;
  kill(): boolean;
}

export function childOf(proc: Process, onError?: (listen: (err: Error) => void) => void): Child {
  let ended = false;
  const exits: (() => void)[] = [];
  const outputs: ((text: string) => void)[] = [];
  const end = () => {
    if (ended) return;
    ended = true;
    for (const listener of exits) listener();
  };
  for (const stream of [proc.stdout, proc.stderr]) {
    stream?.setEncoding('utf8');
    stream?.on('data', (text: string) => {
      for (const listener of outputs) listener(text);
    });
  }
  proc.once('exit', end);
  // A program that couldn't be started at all has no exit, only an error.
  onError?.((err) => {
    for (const listener of outputs) listener(`${err.message}\n`);
    end();
  });
  return {
    onOutput: (listener) => {
      outputs.push(listener);
    },
    onExit: (listener) => {
      if (ended) listener();
      else exits.push(listener);
    },
    kill: () => {
      if (!ended) proc.kill();
    },
  };
}

export interface SupervisorOptions {
  port: number;
  /** Starts gg-login on `port`. Throws if it can't. */
  launch: () => Child;
  probe?: (port: number) => Promise<Probe>;
  onChange?: (service: GgLoginService) => void;
  /** Starts again after it stops on its own, at most this many times in a row. */
  restarts?: number;
  /** The wait before the first restart, doubling for each one after. */
  backoffMs?: number;
  /** After running this long, a stop counts as the first in a row again. */
  steadyMs?: number;
  /** How long a started gg-login has to answer. */
  startWaitMs?: number;
  /** How often to look whether a started gg-login answers. */
  pollMs?: number;
  /** How often to look whether a gg-login, or another program, that isn't ours is still on the port. */
  watchMs?: number;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/**
 * Keeps gg-login running for the app: uses the one already on the port, or starts the bundled one, starts it again
 * when it stops on its own, and stops it on quit only if the app started it.
 */
export class GgLoginSupervisor {
  private service: GgLoginService = GG_LOGIN_STARTING;
  private child: Child | null = null;
  private startedAt = 0;
  private attempts = 0;
  private timer: ReturnType<typeof setTimeout> | undefined;
  // Bumped by a retry or a stop, so that what an earlier start was doing gives way.
  private generation = 0;
  private looking: Promise<void> | null = null;
  private stopped = false;
  // What to do once a child the supervisor ended itself has gone, rather than restarting it.
  private ending = new Map<Child, () => void>();
  private output = new OutputLines();
  private readonly options: Required<Omit<SupervisorOptions, 'onChange'>> &
    Pick<SupervisorOptions, 'onChange'>;

  constructor(options: SupervisorOptions) {
    this.options = {
      probe,
      restarts: 5,
      backoffMs: 1000,
      steadyMs: 60_000,
      // gg-login asks each CLI for its version, for up to ten seconds each, before it listens.
      startWaitMs: 30_000,
      pollMs: 250,
      watchMs: 5000,
      ...options,
    };
  }

  state(): GgLoginService {
    return this.service;
  }

  /** Whether the app started the gg-login that is running now. */
  ours(): boolean {
    return this.child !== null;
  }

  /** Uses the gg-login on the port, or starts one. Does nothing while one of ours runs. */
  ensure(): Promise<void> {
    if (this.stopped || this.child) return Promise.resolve();
    this.looking ??= this.look().finally(() => {
      this.looking = null;
    });
    return this.looking;
  }

  /** Starts again from nothing: ends ours if it runs, then looks at the port again. */
  async retry(): Promise<GgLoginService> {
    if (this.stopped) return this.service;
    this.generation += 1;
    clearTimeout(this.timer);
    this.attempts = 0;
    this.output = new OutputLines();
    const child = this.child;
    if (child) await this.end(child);
    this.set(GG_LOGIN_STARTING);
    await this.ensure();
    return this.service;
  }

  /** On quit: stops gg-login if the app started it, and leaves any other alone. */
  stop(): void {
    this.stopped = true;
    this.generation += 1;
    clearTimeout(this.timer);
    const child = this.child;
    if (child) {
      this.ending.set(child, () => undefined);
      child.kill();
    }
  }

  private set(service: GgLoginService): void {
    this.service = service;
    this.options.onChange?.(service);
  }

  private fail(reason: string): void {
    this.set({ state: 'failed', reason, output: this.output.all() });
  }

  private async look(): Promise<void> {
    const generation = this.generation;
    clearTimeout(this.timer);
    const found = await this.options.probe(this.options.port);
    if (generation !== this.generation || this.stopped || this.child) return;
    if (found === 'none') this.start();
    else this.notOurs(found);
  }

  private notOurs(found: 'gg-login' | 'other'): void {
    if (found === 'gg-login') this.set({ state: 'theirs', reason: null, output: [] });
    else
      this.set({
        state: 'failed',
        reason: `Another program is using port ${String(this.options.port)}, where gg-login listens.`,
        output: [],
      });
    this.watch();
  }

  /** While the port isn't ours, looks now and then whether that changed, and starts ours once it is free. */
  private watch(): void {
    const generation = this.generation;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      void this.options.probe(this.options.port).then((found) => {
        if (generation !== this.generation || this.stopped || this.child) return;
        if (found === 'none') void this.ensure();
        else if (found !== (this.service.state === 'theirs' ? 'gg-login' : 'other'))
          this.notOurs(found);
        else this.watch();
      });
    }, this.options.watchMs);
  }

  private start(): void {
    this.set(GG_LOGIN_STARTING);
    let child: Child;
    try {
      child = this.options.launch();
    } catch (err) {
      this.fail(`It couldn't be started: ${err instanceof Error ? err.message : String(err)}`);
      return;
    }
    this.child = child;
    this.startedAt = Date.now();
    child.onOutput((text) => {
      this.output.push(text);
    });
    child.onExit(() => {
      this.exited(child);
    });
    void this.answers(child);
  }

  /** Waits for a started gg-login to answer, and ends it if it doesn't in time. */
  private async answers(child: Child): Promise<void> {
    const deadline = Date.now() + this.options.startWaitMs;
    while (this.child === child) {
      const found = await this.options.probe(this.options.port);
      if (this.child !== child) return;
      if (found === 'gg-login') {
        this.set({ state: 'ours', reason: null, output: [] });
        return;
      }
      if (Date.now() >= deadline) {
        const seconds = String(Math.ceil(this.options.startWaitMs / 1000));
        await this.end(child, () => {
          this.fail(`It didn't answer within ${seconds} seconds.`);
        });
        return;
      }
      await sleep(this.options.pollMs);
    }
  }

  /** Ends a child of ours and waits until it has gone; `then` runs in place of a restart. */
  private end(child: Child, then: () => void = () => undefined): Promise<void> {
    return new Promise((resolve) => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        clearTimeout(late);
        if (this.child === child) this.child = null;
        then();
        resolve();
      };
      // One that doesn't end when told is left behind rather than holding everything up.
      const late = setTimeout(finish, 5000);
      this.ending.set(child, finish);
      child.kill();
    });
  }

  private exited(child: Child): void {
    if (this.child === child) this.child = null;
    const then = this.ending.get(child);
    if (then) {
      this.ending.delete(child);
      then();
      return;
    }
    if (this.stopped) return;
    if (Date.now() - this.startedAt >= this.options.steadyMs) this.attempts = 0;
    this.attempts += 1;
    if (this.attempts > this.options.restarts) {
      this.fail(`It stopped ${String(this.attempts)} times in a row.`);
      return;
    }
    this.set(GG_LOGIN_STARTING);
    const generation = this.generation;
    clearTimeout(this.timer);
    this.timer = setTimeout(
      () => {
        if (generation === this.generation) void this.ensure();
      },
      this.options.backoffMs * 2 ** (this.attempts - 1),
    );
  }
}
