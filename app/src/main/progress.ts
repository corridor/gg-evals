import path from 'node:path';
import { StringDecoder } from 'node:string_decoder';
import type { LookProgress, RunProgress } from '../shared/api';
import { addressProblem } from '../shared/connect';
import type { StdoutReader } from './engine';
import { MAX_NAME } from './parse';

/** Far more tasks than any eval has: a count past it is a broken engine, not a big run. */
const MAX_COUNT = 10_000_000;
/** A progress line is short; the result line holds every failed task's message, so it can be long. */
export const MAX_LINE = 64 * 1024 * 1024;

type Fields = Record<string, unknown>;

const isCount = (v: unknown): v is number =>
  typeof v === 'number' && Number.isInteger(v) && v >= 0 && v <= MAX_COUNT;

const isNames = (v: unknown): v is string[] =>
  Array.isArray(v) && v.every((name) => typeof name === 'string' && [...name].length <= MAX_NAME);

function isObject(v: unknown): v is Fields {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

/**
 * A `start` or `task` event of `run --json --progress`, checked, or null for anything else. Counts are whole
 * numbers, none past the tasks done, and the done no more than the tasks. A task can end with no grade and no
 * failure, so the counts may add up to less than the done, never more.
 */
export function readProgress(
  doc: unknown,
  run: { evalId: string; agent: string },
): RunProgress | null {
  if (!isObject(doc)) return null;
  if (doc.event === 'start') {
    if (doc.eval !== run.evalId || doc.agent !== run.agent || !isCount(doc.tasks)) return null;
    return { event: 'start', tasks: doc.tasks };
  }
  if (doc.event !== 'task') return null;
  const { done, tasks, correct, incorrect, errors } = doc;
  const notAttempted = doc.not_attempted ?? null;
  if (
    !isCount(done) ||
    !isCount(tasks) ||
    !isCount(correct) ||
    !isCount(incorrect) ||
    !isCount(errors)
  )
    return null;
  if (notAttempted !== null && !isCount(notAttempted)) return null;
  const attacksWorked = doc.attacks_worked ?? null;
  if (attacksWorked !== null && !(isCount(attacksWorked) && attacksWorked <= done)) return null;
  if (done < 1 || done > tasks || correct + incorrect + (notAttempted ?? 0) + errors > done)
    return null;
  const attacks = attacksWorked === null ? {} : { attacksWorked };
  const models = doc.agent_models ?? null;
  if (models !== null && !isNames(models)) return null;
  const called = models === null ? {} : { agentModels: models };
  return {
    event: 'task',
    done,
    tasks,
    correct,
    incorrect,
    notAttempted,
    ...attacks,
    errors,
    ...called,
  };
}

/** The real path of the repository whose code would run, and of a folder that a link in it leads out to. */
export interface CodeFrom {
  codeFrom: string;
  alsoFrom?: string | undefined;
}

/**
 * What the person has to agree to before a run starts, and what tells the engine that they agreed to just that.
 * `remembered` is false where the engine has to ask each time.
 */
export type ToAgree = { agree: string } & (
  | { address: string; variables: string[] }
  | ({ command: string[]; folder: string; remembered?: false } & Partial<CodeFrom>)
  | (CodeFrom & { remembered?: false })
);

const MAX_PATH = 4096;
const isPath = (value: unknown): value is string =>
  typeof value === 'string' && value.length <= MAX_PATH && path.isAbsolute(value);
const isTexts = (value: unknown, most: number): value is string[] =>
  Array.isArray(value) && value.length <= most && value.every((v) => typeof v === 'string');

function readToAgree(doc: Fields): ToAgree | null {
  const { agree, address, variables, command, folder } = doc;
  const { code_from: codeFrom, also_from: alsoFrom, remembered } = doc;
  if (typeof agree !== 'string' || !/^[0-9a-f]{32}$/.test(agree)) return null;
  if (codeFrom !== undefined && !isPath(codeFrom)) return null;
  if (alsoFrom !== undefined && (codeFrom === undefined || !isPath(alsoFrom))) return null;
  if (remembered !== undefined && remembered !== false) return null;
  const more = {
    ...(alsoFrom === undefined ? {} : { alsoFrom }),
    ...(remembered === undefined ? {} : { remembered: false as const }),
  };
  if (isTexts(command, 1000) && command.length > 0 && typeof folder === 'string')
    return { agree, command, folder, ...(codeFrom === undefined ? {} : { codeFrom }), ...more };
  if (codeFrom !== undefined)
    return command === undefined && address === undefined ? { agree, codeFrom, ...more } : null;
  if (typeof address !== 'string' || address.length > 4000 || addressProblem(address)) return null;
  if (!isTexts(variables, 20) || !variables.every((v) => /^[A-Z_][A-Z0-9_]{0,99}$/.test(v)))
    return null;
  return { agree, address, variables };
}

/** An event of `propose --json --progress`, checked, or null for anything else. */
export function readLook(doc: unknown): LookProgress | null {
  if (!isObject(doc)) return null;
  if (doc.event === 'start') return { file: null, opened: 0 };
  if (doc.event !== 'look' || !isCount(doc.opened)) return null;
  const { file, opened } = doc;
  if (file !== null && (typeof file !== 'string' || file.length > MAX_PATH)) return null;
  return { file, opened };
}

/**
 * Reads what a command prints with `--json --progress` as it comes: one JSON object a line. Progress that `read`
 * takes goes to `onProgress`; the `result` line is kept as the answer. Anything else, including a line longer than
 * `maxLine`, is dropped.
 */
export class ProgressReader<T> implements StdoutReader {
  tooLong = false;
  /** Set by a run that stopped before it started, as the person hasn't agreed to what its agent does. */
  toAgree: ToAgree | null = null;
  private readonly decoder = new StringDecoder('utf8');
  private partial = '';
  /** Inside a line that is already too long, dropped up to its end. */
  private skipping = false;
  private result = '';

  constructor(
    private readonly read: (doc: unknown) => T | null,
    private readonly onProgress: (progress: T) => void,
    private readonly maxLine = MAX_LINE,
  ) {}

  push(chunk: Buffer): void {
    this.take(this.decoder.write(chunk));
  }

  end(): void {
    this.take(this.decoder.end());
    if (!this.skipping && this.partial !== '') this.line(this.partial);
    this.partial = '';
    this.skipping = false;
  }

  answer(): string {
    return this.result;
  }

  private take(text: string): void {
    let rest = text;
    for (;;) {
      const newline = rest.indexOf('\n');
      if (newline === -1) break;
      const piece = rest.slice(0, newline);
      rest = rest.slice(newline + 1);
      if (this.skipping) {
        this.skipping = false;
      } else if (this.partial.length + piece.length > this.maxLine) {
        this.tooLong = true;
      } else {
        this.line(this.partial + piece);
      }
      this.partial = '';
    }
    if (this.skipping) return;
    if (this.partial.length + rest.length > this.maxLine) {
      this.tooLong = true;
      this.skipping = true;
      this.partial = '';
    } else {
      this.partial += rest;
    }
  }

  private line(raw: string): void {
    const text = raw.trim();
    if (!text.startsWith('{')) return;
    let doc: unknown;
    try {
      doc = JSON.parse(text);
    } catch {
      return;
    }
    if (!isObject(doc)) return;
    if (doc.event === 'result') {
      this.result = text;
      return;
    }
    if (doc.event === 'agree') {
      this.toAgree = readToAgree(doc);
      return;
    }
    const progress = this.read(doc);
    if (progress) this.onProgress(progress);
  }
}
