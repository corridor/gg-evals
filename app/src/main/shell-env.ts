import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import path from 'node:path';

/*
 * An app opened from the Finder, the Dock or a desktop launcher doesn't get what a person exported in their shell
 * profile, such as API keys. The person's agent runs with their environment, and Inspect builds provider variable
 * names as it goes, so the login shell's whole environment is read once, minus what belongs to the shell's own session.
 * Only the engine is given it.
 */
const NOT_TAKEN = [
  /^ELECTRON_/,
  /^NODE_OPTIONS$/,
  /^(DYLD|LD)_/,
  /^(PWD|OLDPWD|SHLVL|_|TERM|COLORTERM)$/,
  /^TERM_PROGRAM/,
  /^SHELL_SESSION/,
];

const TIMEOUT_MS = 5000;
const MAX_OUTPUT = 4 * 1024 * 1024;

export const isTaken = (name: string): boolean => !NOT_TAKEN.some((re) => re.test(name));

/** The variables from `env -0` output between two copies of a marker. Rc files may print around it. */
export function parseLoginEnv(output: string, marker: string): Record<string, string> {
  const first = output.indexOf(marker);
  const last = output.lastIndexOf(marker);
  if (first < 0 || last <= first) return {};
  const found: Record<string, string> = {};
  for (const entry of output.slice(first + marker.length, last).split('\0')) {
    const eq = entry.indexOf('=');
    if (eq <= 0) continue;
    const name = entry.slice(0, eq);
    if (isTaken(name)) found[name] = entry.slice(eq + 1);
  }
  return found;
}

export interface LoginShellOptions {
  shell: string | undefined;
  platform: NodeJS.Platform;
  /** Whether the app was started from a terminal, which already has the person's environment. */
  fromTerminal: boolean;
  log: (line: string) => void;
  timeoutMs?: number;
}

function killGroup(pid: number | undefined): void {
  if (pid === undefined) return;
  try {
    process.kill(-pid, 'SIGKILL');
  } catch {
    // Already gone.
  }
}

/** Never throws, never waits longer than the timeout, and never logs a value. */
export function readLoginEnv(opts: LoginShellOptions): Promise<Record<string, string>> {
  const { shell, platform, fromTerminal, log } = opts;
  if (platform === 'win32' || fromTerminal) return Promise.resolve({});
  if (!shell) {
    log('Not reading the login shell: SHELL is not set.');
    return Promise.resolve({});
  }
  if (/^t?csh$/.test(path.basename(shell))) {
    log(`Not reading the login shell's environment: ${path.basename(shell)} isn't supported.`);
    return Promise.resolve({});
  }
  const marker = `__GG_EVAL_${randomBytes(12).toString('hex')}__`;
  // The closing marker is printed only if env worked.
  const script = `printf '%s' ${marker}; env -0 && printf '%s' ${marker}`;
  return new Promise((resolve) => {
    let settled = false;
    let pid: number | undefined;
    let timer: NodeJS.Timeout | undefined;
    const finish = (found: Record<string, string>, line: string) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      log(line);
      // Whatever the profile left running goes too.
      killGroup(pid);
      resolve(found);
    };
    try {
      // A group of its own, so that a profile's children can be stopped with it.
      const child = spawn(shell, ['-i', '-l', '-c', script], {
        detached: true,
        stdio: ['ignore', 'pipe', 'ignore'],
      });
      pid = child.pid;
      let out = '';
      child.stdout.setEncoding('utf8');
      child.stdout.on('data', (chunk: string) => {
        out += chunk;
        if (out.length > MAX_OUTPUT)
          finish({}, "The login shell's environment was too large to read.");
      });
      child.on('error', (err) =>
        finish({}, `Couldn't read the login shell's environment: ${err.message}`),
      );
      const done = () => {
        const found = parseLoginEnv(out, marker);
        const count = Object.keys(found).length;
        if (count === 0)
          finish({}, "Couldn't read the login shell's environment: it printed none.");
        else finish(found, `Read ${String(count)} variables from the login shell.`);
      };
      child.on('close', done);
      // A background job from a profile can hold the output open long after the answer is complete.
      child.stdout.on('data', () => {
        if (out.lastIndexOf(marker) > out.indexOf(marker)) done();
      });
      timer = setTimeout(
        () => finish({}, "Gave up reading the login shell's environment: it took too long."),
        opts.timeoutMs ?? TIMEOUT_MS,
      );
    } catch (err) {
      finish(
        {},
        `Couldn't read the login shell's environment: ${err instanceof Error ? err.message : 'failed'}`,
      );
    }
  });
}

const BASES = ['_BASE_URL', '_API_BASE', '_ENDPOINT'];
const KEY = '_API_KEY';

/**
 * What the person's shell has, added to the app's environment without replacing anything the app already has, even
 * a variable set to nothing. A key already set is not paired with another service's address from the shell, nor an
 * address with another key. PATH is joined, once, with the app's folders first.
 */
export function addLoginEnv(
  env: NodeJS.ProcessEnv,
  login: Record<string, string>,
  platform: NodeJS.Platform,
): NodeJS.ProcessEnv {
  const out = { ...env };
  const delimiter = platform === 'win32' ? ';' : ':';
  for (const [name, value] of Object.entries(login)) {
    if (name === 'PATH') {
      const folders = new Set((env.PATH ?? '').split(delimiter).filter(Boolean));
      for (const folder of value.split(delimiter)) if (folder) folders.add(folder);
      out.PATH = [...folders].join(delimiter);
      continue;
    }
    if (env[name] !== undefined) continue;
    if (name.endsWith(KEY)) {
      const service = name.slice(0, -KEY.length);
      if (BASES.some((b) => env[service + b] !== undefined)) continue;
    }
    const base = BASES.find((b) => name.endsWith(b));
    if (base && env[name.slice(0, -base.length) + KEY] !== undefined) continue;
    out[name] = value;
  }
  return out;
}
