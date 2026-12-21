import { execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';

/*
 * An app opened from the Finder, the Dock or a desktop launcher doesn't get what a person exported in their shell
 * profile, such as API keys. The login shell is asked once, and only these variables are taken from it.
 */
const WANTED = new Set([
  'ANTHROPIC_API_KEY',
  'ANTHROPIC_BASE_URL',
  'OPENAI_API_KEY',
  'OPENAI_BASE_URL',
  'OPENAI_ORG_ID',
  'GOOGLE_API_KEY',
  'GEMINI_API_KEY',
  'MISTRAL_API_KEY',
  'GROQ_API_KEY',
  'TOGETHER_API_KEY',
  'OPENROUTER_API_KEY',
  'XAI_API_KEY',
  'DEEPSEEK_API_KEY',
  'AZURE_API_KEY',
  'AZUREAI_OPENAI_API_KEY',
  'AZUREAI_OPENAI_BASE_URL',
  'PATH',
]);
const WANTED_PREFIXES = ['GG_EVAL_', 'GG_LOGIN_'];

const TIMEOUT_MS = 5000;

export const isWanted = (name: string): boolean =>
  WANTED.has(name) || WANTED_PREFIXES.some((p) => name.startsWith(p));

/** The wanted variables from `env -0` output that sits between two copies of a marker. Rc files may print around it. */
export function parseLoginEnv(output: string, marker: string): Record<string, string> {
  const first = output.indexOf(marker);
  const last = output.lastIndexOf(marker);
  if (first < 0 || last <= first) return {};
  const found: Record<string, string> = {};
  for (const entry of output.slice(first + marker.length, last).split('\0')) {
    const eq = entry.indexOf('=');
    if (eq <= 0) continue;
    const name = entry.slice(0, eq);
    if (isWanted(name)) found[name] = entry.slice(eq + 1);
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

/** Never throws, and never logs a value. */
export async function readLoginEnv(opts: LoginShellOptions): Promise<Record<string, string>> {
  const { shell, platform, fromTerminal, log } = opts;
  if (platform === 'win32' || fromTerminal) return {};
  if (!shell) {
    log('Not reading the login shell: SHELL is not set.');
    return {};
  }
  const marker = `__GG_EVAL_${randomBytes(12).toString('hex')}__`;
  const script = `printf '%s' ${marker}; env -0; printf '%s' ${marker}`;
  return new Promise((resolve) => {
    const child = execFile(
      shell,
      ['-ilc', script],
      { timeout: opts.timeoutMs ?? TIMEOUT_MS, encoding: 'utf8', maxBuffer: 4 * 1024 * 1024 },
      (err, stdout) => {
        if (err) {
          log(`Couldn't read the login shell's environment: ${err.message.split('\n')[0]}`);
          return resolve({});
        }
        const found = parseLoginEnv(stdout, marker);
        log(`Read ${String(Object.keys(found).length)} variables from the login shell.`);
        resolve(found);
      },
    );
    child.stdin?.end();
  });
}

/** What the person's shell has, added to the app's environment without replacing anything the app already has. */
export function addLoginEnv(
  env: NodeJS.ProcessEnv,
  login: Record<string, string>,
  platform: NodeJS.Platform,
): NodeJS.ProcessEnv {
  const out = { ...env };
  const delimiter = platform === 'win32' ? ';' : ':';
  for (const [name, value] of Object.entries(login)) {
    if (name === 'PATH') {
      const have = (out.PATH ?? '').split(delimiter).filter(Boolean);
      for (const folder of value.split(delimiter))
        if (folder && !have.includes(folder)) have.push(folder);
      out.PATH = have.join(delimiter);
    } else if (out[name] === undefined || out[name] === '') {
      out[name] = value;
    }
  }
  return out;
}
