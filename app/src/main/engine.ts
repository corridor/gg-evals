import { type ChildProcess, spawn } from 'node:child_process';
import path from 'node:path';
import { type Outcome, UV_INSTALL_URL } from '../shared/api';
import type { EngineCommand } from './engine-command';
import { ShapeError } from './parse';

export interface EngineCall<T> {
  done: Promise<Outcome<T>>;
  /** Asks the engine to stop, then stops it and everything it started. Safe to call more than once. */
  cancel: () => void;
  /** Stops the engine and everything it started at once, for when the app quits. */
  kill: () => void;
}

/** Reads stdout as it comes, in place of keeping it whole for one JSON document. */
export interface StdoutReader {
  push(chunk: Buffer): void;
  /** Called once stdout has ended, or the engine has been waited on long enough. */
  end(): void;
  /** The JSON document for `parse`, or '' if there was none. */
  answer(): string;
  /** Whether a line was dropped for its length. */
  tooLong: boolean;
  /** What the engine said of a run it was asked to stop, and where what finished is, or null if it didn't say. */
  stopped: { message: string; log: string | null } | null;
}

export interface CallOptions<T> {
  cwd: string;
  /** Checks the JSON document on stdout. Leave out for commands that only exit. */
  parse?: (doc: unknown) => T;
  /** Reads stdout line by line. Without it, stdout is one JSON document. */
  reader?: StdoutReader;
  /** How long to wait after asking the engine to stop before killing it. */
  graceMs?: number;
  /**
   * Ask the engine to stop by its stdin in place of a signal, for a run started with `--stop-on-stdin`. Windows has no
   * signal to ask with, and there `taskkill` would end what has to clean up along with the engine.
   */
  stopOnStdin?: boolean;
  /** How long to keep reading after the engine exits, while something it started holds its output open. */
  drainMs?: number;
  /** Stops the engine if it hasn't answered by then. No limit when left out. */
  timeoutMs?: number;
  /** What the person can do about an engine that was stopped for taking too long, in a sentence. */
  ifTooLong?: string;
}

function duration(ms: number): string {
  if (ms % 60_000 === 0) return ms === 60_000 ? '1 minute' : `${String(ms / 60_000)} minutes`;
  const seconds = Math.round(ms / 1000);
  return seconds === 1 ? '1 second' : `${String(seconds)} seconds`;
}

const GRACE_MS = 5000;

/**
 * For a run in containers, which are removed before the engine ends. The engine gives Harbor three minutes for that,
 * then removes what is left itself, for up to two: STOP_WAIT_S and CLEAN_UP_S in containers.py.
 */
export const CONTAINER_GRACE_MS = 7 * 60_000;

const MAX_STDOUT = 64 * 1024 * 1024;
const MAX_STDERR = 256 * 1024;

const CONTAINERS_LEFT =
  'Stopped, but the engine took too long to remove the containers, which may still be there. ' +
  '`docker container ls --all` lists them.';

export const UV_MISSING =
  `gg-eval runs its engine with uv, which wasn't found on this computer. ` +
  `Install it from ${UV_INSTALL_URL}, then open gg-eval again.`;

/*
 * The engine leads its own process group (see `detached` below), so signalling the group reaches
 * what it started: uv starts Python, which can start the agent's own interpreter. Windows has no
 * groups to signal, so taskkill stops the whole tree at once.
 */
function signalGroup(child: ChildProcess, signal: NodeJS.Signals): void {
  const pid = child.pid;
  if (pid === undefined) return;
  try {
    if (process.platform === 'win32') {
      const taskkill = path.win32.join(
        process.env.SystemRoot ?? 'C:\\Windows',
        'System32',
        'taskkill.exe',
      );
      spawn(taskkill, ['/pid', String(pid), '/T', '/F'], {
        shell: false,
        windowsHide: true,
        stdio: 'ignore',
      });
    } else {
      process.kill(-pid, signal);
    }
  } catch {
    // The group is gone already (ESRCH).
  }
}

export function callEngine<T>(
  command: EngineCommand,
  args: string[],
  options: CallOptions<T>,
): EngineCall<T> {
  let settle!: (outcome: Outcome<T>) => void;
  const done = new Promise<Outcome<T>>((resolve) => {
    settle = resolve;
  });
  let settled = false;
  const finish = (outcome: Outcome<T>) => {
    if (!settled) {
      settled = true;
      settle(outcome);
    }
  };

  let child: ChildProcess;
  try {
    child = spawn(command.file, [...command.args, ...args], {
      cwd: options.cwd,
      env: command.env,
      shell: false,
      stdio: [
        command.input === undefined && !options.stopOnStdin ? 'ignore' : 'pipe',
        'pipe',
        'pipe',
      ],
      detached: process.platform !== 'win32',
      windowsHide: true,
    });
  } catch (err) {
    finish(startFailure(command, err));
    return { done, cancel: () => undefined, kill: () => undefined };
  }

  // An engine that has just ended can't be asked to stop, which is no error. One that ended before it read it all says
  // why itself.
  child.stdin?.on('error', () => undefined);
  if (command.input !== undefined) child.stdin?.write(command.input);
  // Left open for a run that is asked to stop by it.
  if (!options.stopOnStdin) child.stdin?.end();
  const stdout: Buffer[] = [];
  let stdoutSize = 0;
  let stdoutOverflow = false;
  let stderr = '';
  const reader = options.reader;
  child.stdout?.on('data', (chunk: Buffer) => {
    if (reader) {
      // Nothing reaches the reader once the call has settled, such as output after a cancel.
      if (!settled) reader.push(chunk);
      return;
    }
    stdoutSize += chunk.length;
    if (stdoutSize > MAX_STDOUT) stdoutOverflow = true;
    else stdout.push(chunk);
  });
  child.stderr?.setEncoding('utf8');
  child.stderr?.on('data', (chunk: string) => {
    stderr = (stderr + chunk).slice(-MAX_STDERR);
  });

  let cancelled = false;
  let timedOut = false;
  let killed = false;
  let killTimer: NodeJS.Timeout | undefined;
  let drainTimer: NodeJS.Timeout | undefined;
  let timeoutTimer: NodeJS.Timeout | undefined;
  const stopped = () => {
    clearTimeout(killTimer);
    clearTimeout(drainTimer);
    clearTimeout(timeoutTimer);
    if (timedOut && options.timeoutMs !== undefined) {
      const error = `The engine didn't answer within ${duration(options.timeoutMs)}, so gg-eval stopped it.`;
      const advice = options.ifTooLong ? ` ${options.ifTooLong}` : '';
      finish({ ok: false, reason: 'engine', error: error + advice });
    } else {
      reader?.end();
      // It had finished by the time it was asked to stop.
      const text = reader?.answer() ?? '';
      if (text !== '') {
        finish(interpret(0, null, text, '', options.parse));
        return;
      }
      const said = reader?.stopped;
      const error = said?.message ?? (killed && options.stopOnStdin ? CONTAINERS_LEFT : 'Stopped.');
      const log = said?.log ? { log: said.log } : {};
      finish({ ok: false, reason: 'cancelled', error, ...log });
    }
  };
  const answer = (code: number | null, signal: NodeJS.Signals | null) => {
    clearTimeout(drainTimer);
    clearTimeout(timeoutTimer);
    reader?.end();
    const text = reader ? reader.answer() : Buffer.concat(stdout).toString('utf8');
    if (stdoutOverflow || (reader?.tooLong && text === '' && code === 0)) {
      finish({ ok: false, reason: 'engine', error: "The engine's answer was too long to read." });
      return;
    }
    finish(interpret(code, signal, text, stderr, options.parse));
  };

  child.on('error', (err) => {
    clearTimeout(killTimer);
    clearTimeout(drainTimer);
    clearTimeout(timeoutTimer);
    finish(startFailure(command, err));
  });
  // Something the engine started can outlive it and hold its output open, so 'close' may never come.
  child.on('exit', (code, signal) => {
    if (cancelled) {
      // It may also ignore SIGTERM: the rest of the group goes with the engine.
      signalGroup(child, 'SIGKILL');
      // What it said last may still be on its way.
      drainTimer = setTimeout(stopped, options.drainMs ?? 2000);
      return;
    }
    drainTimer = setTimeout(() => {
      // Whatever still holds the output was started by the engine and has no one left to answer to.
      signalGroup(child, 'SIGKILL');
      child.stdout?.destroy();
      child.stderr?.destroy();
      answer(code, signal);
    }, options.drainMs ?? 2000);
  });
  child.on('close', (code, signal) => {
    if (cancelled) stopped();
    else answer(code, signal);
  });

  const cancel = () => {
    if (cancelled || settled) return;
    cancelled = true;
    if (child.exitCode !== null || child.signalCode !== null) {
      signalGroup(child, 'SIGKILL');
      stopped();
      return;
    }
    // Left open: its end would tell the engine that nobody reads what it says any longer.
    if (options.stopOnStdin) child.stdin?.write('stop\n');
    else signalGroup(child, 'SIGTERM');
    killTimer = setTimeout(() => {
      killed = true;
      signalGroup(child, 'SIGKILL');
    }, options.graceMs ?? GRACE_MS);
  };
  const kill = () => {
    if (settled) return;
    cancelled = true;
    signalGroup(child, 'SIGKILL');
    if (child.exitCode !== null || child.signalCode !== null) stopped();
  };
  if (options.timeoutMs !== undefined) {
    timeoutTimer = setTimeout(() => {
      timedOut = true;
      cancel();
    }, options.timeoutMs);
  }
  return { done, cancel, kill };
}

function startFailure<T>(command: EngineCommand, err: unknown): Outcome<T> {
  const code = (err as NodeJS.ErrnoException | undefined)?.code;
  if (code === 'ENOENT' && command.viaUv)
    return { ok: false, reason: 'uv-missing', error: UV_MISSING };
  const detail = err instanceof Error ? err.message : String(err);
  return {
    ok: false,
    reason: 'engine',
    error: `The engine couldn't start (${command.file}): ${detail}`,
  };
}

export function interpret<T>(
  code: number | null,
  signal: NodeJS.Signals | null,
  stdout: string,
  stderr: string,
  parse?: (doc: unknown) => T,
): Outcome<T> {
  // Neither lets it say why it ended, so what it said before is about something else.
  const message = signal === 'SIGKILL' || signal === 'SIGTERM' ? '' : stderr.trim();
  const stopped =
    code === null
      ? `The engine was stopped (${signal ?? 'unknown signal'}).`
      : `The engine stopped with exit code ${String(code)}.`;

  if (!parse) {
    if (code === 0) return { ok: true, value: null as T };
    return { ok: false, reason: 'engine', error: message || stopped };
  }

  let value: T;
  try {
    value = parse(JSON.parse(stdout) as unknown);
  } catch (err) {
    if (code !== 0) return { ok: false, reason: 'engine', error: message || stopped };
    if (stdout.trim() === '')
      return { ok: false, reason: 'engine', error: 'The engine printed nothing.' };
    const why = err instanceof ShapeError ? err.message : "it isn't JSON";
    return {
      ok: false,
      reason: 'engine',
      error: `The engine's answer wasn't what gg-eval expected: ${why}.`,
    };
  }
  // A full answer with a non-zero exit, such as a run where some tasks failed, is still shown, with the message.
  if (code !== 0) return { ok: true, value, warning: message || stopped };
  return { ok: true, value };
}
