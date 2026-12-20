import path from 'node:path';
import { MAX_TASKS, type TaskCount } from '../shared/api';

export class InvalidArgument extends Error {}

const MAX_NAME = 200;
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u001f\u007f]/;

/** An eval id or agent name: plain text that the engine can't read as an option. */
export function plainName(value: unknown, what: string): string {
  if (typeof value !== 'string' || value.trim() === '') {
    throw new InvalidArgument(`The ${what} is missing.`);
  }
  if (value.length > MAX_NAME || CONTROL.test(value) || value !== value.trim()) {
    throw new InvalidArgument(`The ${what} isn't a plain name.`);
  }
  if (value.startsWith('-')) {
    throw new InvalidArgument(`The ${what} can't start with "-".`);
  }
  return value;
}

export function plainNames(value: unknown, what: string): string[] {
  if (!Array.isArray(value) || value.length === 0 || value.length > 100) {
    throw new InvalidArgument(`Choose at least one ${what}.`);
  }
  return value.map((v) => plainName(v, what));
}

export function absolutePath(value: unknown): string {
  if (typeof value !== 'string' || !path.isAbsolute(value) || CONTROL.test(value)) {
    throw new InvalidArgument('The repository folder is not a full path.');
  }
  return value;
}

export function taskCount(value: unknown): TaskCount {
  if (value === 'all') return 'all';
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 1 || value > MAX_TASKS) {
    throw new InvalidArgument('The number of tasks must be a whole number of 1 or more.');
  }
  return value;
}

export function flag(value: unknown): boolean {
  if (typeof value !== 'boolean') throw new InvalidArgument('Expected true or false.');
  return value;
}

export function httpsUrl(value: unknown): string {
  if (typeof value !== 'string') throw new InvalidArgument('Not a link.');
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new InvalidArgument('Not a link.');
  }
  if (url.protocol !== 'https:') throw new InvalidArgument('Only https links open.');
  return url.href;
}

/*
 * The engine's arguments. Values go in `--option=value` form and names after `--`, so nothing a
 * name or path holds is read as an option even if it got past validation.
 */
export const engineArgs = {
  status: (): string[] => ['status', '--json'],
  catalog: (): string[] => ['catalog', '--json'],
  find: (repo: string): string[] => ['find', `--repo=${absolutePath(repo)}`, '--json'],
  results: (repo: string): string[] => ['results', `--repo=${absolutePath(repo)}`, '--json'],
  add: (repo: string, names: unknown): string[] => [
    'add',
    `--repo=${absolutePath(repo)}`,
    '--',
    ...plainNames(names, 'agent'),
  ],
  suggest: (repo: string, agent: unknown, again: unknown): string[] => [
    'suggest',
    `--repo=${absolutePath(repo)}`,
    '--json',
    ...(flag(again) ? ['--again'] : []),
    '--',
    plainName(agent, 'agent'),
  ],
  run: (repo: string, evalId: unknown, agent: unknown, tasks: unknown): string[] => {
    const count = taskCount(tasks);
    return [
      'run',
      `--agent=${plainName(agent, 'agent')}`,
      `--repo=${absolutePath(repo)}`,
      count === 'all' ? '--full' : `--limit=${String(count)}`,
      '--json',
      '--',
      plainName(evalId, 'eval'),
    ];
  },
};
