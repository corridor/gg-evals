import path from 'node:path';

export interface EngineCommand {
  file: string;
  args: string[];
  env: NodeJS.ProcessEnv;
  /** What the engine reads first on its stdin, a line that can hold keys. Without it, it gets no stdin. */
  input?: string;
  /** Whether `file` is uv, so a missing file means uv isn't installed. */
  viaUv: boolean;
}

export interface EngineSetup {
  env: NodeJS.ProcessEnv;
  packaged: boolean;
  /** The app's folder in development: `app/` in the repository. */
  appPath: string;
  resourcesPath: string;
  /** Where the app keeps its own data. */
  dataPath: string;
  platform: NodeJS.Platform;
  home: string;
  isExecutable: (file: string) => boolean;
}

/** Splits a command into argv the way a person would read it: on spaces, with quotes grouping. No shell. */
export function splitCommand(command: string): string[] {
  const argv: string[] = [];
  let current = '';
  let started = false;
  let quote: '"' | "'" | null = null;
  for (const ch of command) {
    if (quote) {
      if (ch === quote) quote = null;
      else current += ch;
    } else if (ch === '"' || ch === "'") {
      quote = ch;
      started = true;
    } else if (/\s/.test(ch)) {
      if (started) argv.push(current);
      current = '';
      started = false;
    } else {
      current += ch;
      started = true;
    }
  }
  if (quote) throw new Error(`GG_EVAL_ENGINE has an unclosed ${quote}.`);
  if (started) argv.push(current);
  return argv;
}

/*
 * An app opened from the Finder gets a short PATH that leaves out where uv, Claude Code and Codex
 * usually live, so these are added after whatever PATH the app was given.
 */
function usualBinFolders(platform: NodeJS.Platform, home: string): string[] {
  const p = platform === 'win32' ? path.win32 : path.posix;
  const inHome = [p.join(home, '.local', 'bin'), p.join(home, '.cargo', 'bin')];
  if (platform === 'win32') return inHome;
  return [...inHome, '/opt/homebrew/bin', '/usr/local/bin'];
}

function pathKey(env: NodeJS.ProcessEnv): string {
  return Object.keys(env).find((k) => k.toUpperCase() === 'PATH') ?? 'PATH';
}

export function widenPath(
  env: NodeJS.ProcessEnv,
  platform: NodeJS.Platform,
  home: string,
): NodeJS.ProcessEnv {
  const key = pathKey(env);
  const delimiter = platform === 'win32' ? ';' : ':';
  const folders = (env[key] ?? '').split(delimiter).filter(Boolean);
  for (const folder of usualBinFolders(platform, home)) {
    if (!folders.includes(folder)) folders.push(folder);
  }
  return { ...env, [key]: folders.join(delimiter) };
}

export class UvMissing extends Error {}

/** uv's full path. Only full PATH entries count, so a relative one can't pick a uv from wherever the app runs. */
export function findUv(setup: EngineSetup, env: NodeJS.ProcessEnv): string | null {
  const name = setup.platform === 'win32' ? 'uv.exe' : 'uv';
  const delimiter = setup.platform === 'win32' ? ';' : ':';
  const p = setup.platform === 'win32' ? path.win32 : path.posix;
  for (const folder of (env[pathKey(env)] ?? '').split(delimiter)) {
    if (!p.isAbsolute(folder)) continue;
    const file = p.join(folder, name);
    if (setup.isExecutable(file)) return file;
  }
  return null;
}

export function resolveEngine(setup: EngineSetup): EngineCommand {
  const env = widenPath(setup.env, setup.platform, setup.home);
  // Only in development: in a packaged app it would let an environment variable run any program as the app.
  const override = setup.packaged ? undefined : setup.env.GG_EVAL_ENGINE?.trim();
  if (override) {
    const [file, ...args] = splitCommand(override);
    if (file === undefined) throw new Error('GG_EVAL_ENGINE is empty.');
    return { file, args, env, viaUv: false };
  }

  const uv = findUv(setup, env);
  if (uv === null) throw new UvMissing();
  if (!setup.packaged) {
    const project = path.resolve(setup.appPath, '..', 'engine');
    return { file: uv, args: ['run', '--project', project, 'gg-eval'], env, viaUv: true };
  }
  // Nothing may be written inside the app, which can break its signature: uv keeps the engine's
  // environment in the app's data folder, installs the engine there rather than running it from
  // the app (Python would write bytecode next to it), and never rewrites the lockfile.
  const project = path.join(setup.resourcesPath, 'engine');
  return {
    file: uv,
    args: ['run', '--frozen', '--no-dev', '--no-editable', '--project', project, 'gg-eval'],
    env: { ...env, UV_PROJECT_ENVIRONMENT: path.join(setup.dataPath, 'engine-env') },
    viaUv: true,
  };
}
